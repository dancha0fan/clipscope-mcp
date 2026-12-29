"""Stateless, byte-bounded pages of native MCP image and audio content."""

import argparse
import base64
import hmac
import io
import json
import math
import os
import secrets
import sys
import time
import wave
from fractions import Fraction
from pathlib import Path

import local_media as media
from local_media import BLOCK_SAMPLES, SAMPLE_RATE, MediaError, PageTimeout, source_path

NAME = "clipscope-mcp"
VERSION = "0.3.0"
PAGE_BYTES = 640 * 1024
PAGE_SECONDS = 10
MAX_PAGE_BYTES = 8 * 1024 * 1024
MAX_PAGE_SECONDS = 120
MAX_WIDTH = 960
DENSE_MIN_RATE = Fraction(1, 2)
DENSE_MIN_TARGETS = 3
_CURSOR_KEY = secrets.token_bytes(32)


def compact(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def text(value):
    return {"type": "text", "text": compact(value)}


def b64(data):
    return base64.b64encode(data).decode("ascii")


def probe(root, source):
    path = source_path(root, source)
    return path, media.inspect(path).metadata()


def _number(value, name):
    if type(value) not in (int, float) or not -sys.float_info.max <= value <= sys.float_info.max:
        raise ValueError(f"{name} must be a finite number")
    return Fraction(str(value))


def _identity(path):
    stat = path.stat()
    return (str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _cursor(binding, index, sample):
    # Only the two positions travel with the MAC. Paths and file metadata stay local.
    body = compact([index, sample]).encode()
    mac = hmac.digest(_CURSOR_KEY, binding + body, "sha256")
    return base64.urlsafe_b64encode(mac + body).decode().rstrip("=")


def _resume(binding, token):
    message = "Invalid cursor. Check the original query, source and server session."
    if not isinstance(token, str) or not token.isascii() or not 1 <= len(token) <= 1024:
        raise ValueError(message)
    try:
        data = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        mac, body = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.digest(_CURSOR_KEY, binding + body, "sha256")):
            raise ValueError(message)
        index, sample = json.loads(body)
        if _cursor(binding, index, sample) != token:
            raise ValueError(message)
        return index, sample
    except ValueError:
        raise ValueError(message) from None


def _frame(src, start, end, rate, index, count, width, deadline):
    """Group the half-open range of target indices mapping to one source frame."""
    target = start + index / rate
    video = src.video
    if (video.start is not None and target < video.start
            and not (src.origin < 0 and video.start <= -src.origin)):
        stop = min(count, math.ceil((video.start - start) * rate))
        reason = "before_video_start"
    elif video.end is not None and target >= video.end:
        stop, reason = count, "video_ended"
    else:
        decoded = media.frame_at(src, target, width, deadline)
        stop, reason = count, "no_later_frame"
        if decoded:
            pts, jpeg = decoded
            actual = pts * video.time_base - src.origin
            if actual < end:
                stop = min(count, math.floor((actual - start) * rate) + 1)
                record = {
                    "sample_index": index, "sample_end_index": stop,
                    "requested_seconds": float(target), "timestamp_seconds": float(actual),
                    "pts": pts, "time_base": str(video.time_base), "bytes": len(jpeg),
                }
                return record, jpeg
            reason = "outside_window"
    return {"sample_index": index, "sample_end_index": stop,
            "target_seconds": float(target), "reason": reason}, None


def _audio_window(src, start, end):
    def sample(t):
        return math.ceil((src.origin + t) * SAMPLE_RATE)

    track = src.audio
    if not track:
        return 0, 0, "no_track"
    left = max(start, track.start) if track.start is not None else start
    right = min(end, track.end) if track.end is not None else end
    first = sample(left)
    if src.origin < 0 and first < 0:
        first = 0
    stop = sample(right)
    if first >= stop:
        return 0, 0, "outside_stream" if left >= right else "no_samples"
    status = "complete"
    if right < end:
        status = "stream_end"
    elif left > start:
        status = "late_start"
    return first, stop, status


def _wav(pcm):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        wav.writeframes(pcm)
    return output.getvalue()


_SPACE_SLACK = 64


def _block_cost(blocks):
    # Each additional block has one comma after the leading summary.
    return sum(1 + len(compact(block)) for block in blocks)


def _record_cost(record, has_items):
    # Double-encoded JSON byte delta for appending one record to frames/missing_frames.
    return len(compact(compact(record))) - 2 + (1 if has_items else 0)


class Page:
    def __init__(self, src, start, end, rate, width, modes, binding, progress,
                 limit, beginning, deadline):
        self.src, self.start, self.end, self.rate, self.width = src, start, end, rate, width
        self.binding, self.limit = binding, limit
        self.beginning, self.deadline = beginning, deadline
        self.count = math.ceil((end - start) * rate) if "frames" in modes else 0
        self.audio_base, self.audio_stop, self.audio_end_status = (
            _audio_window(src, start, end) if "audio" in modes else (0, 0, "not_requested"))
        self.index, self.pos = progress or (0, self.audio_base)
        self.first_index, self.first_sample = self.index, self.pos
        self.frames, self.missing, self.blocks = [], [], []
        self.block_bytes = 0
        self._record_bytes = 0
        self.pcm = bytearray()
        self.irregular = False
        self._base_bytes = len(compact({"content": [text(self._summary("byte_budget"))], "isError": False}))

    def _summary(self, reason, audio=None):
        frames_done = self.index == self.count
        audio_done = self.pos == self.audio_stop
        done = frames_done and audio_done
        return {
            "window": [float(self.start), float(self.end)], "fps": float(self.rate),
            "status": "complete" if done else "partial",
            "stop_reason": "end" if done else reason,
            "next_cursor": None if done else _cursor(self.binding, self.index, self.pos),
            "sample_count": self.count, "next_sample_index": self.index,
            "frames": self.frames, "missing_frames": self.missing, "frames_done": frames_done,
            "has_source_audio": self.src.audio is not None, "audio": audio,
            "audio_status": (self.audio_end_status if audio_done else
                             "partial" if self.pcm else "pending"),
            "audio_done": audio_done,
            "elapsed_ms": round((time.monotonic() - self.beginning) * 1000, 1),
            "note": "Indices and sample ranges exclude the end. Clients may transmit media blocks.",
        }

    def _space(self, audio=None):
        # Leave room for the final stop reason, timing and a possible decoder error.
        summary = text(self._summary("byte_budget", audio))
        size = len(compact({"content": [summary], "isError": False}))
        return self.limit - size - self.block_bytes - 192

    def _commit_frame(self, record, jpeg):
        records, blocks = self.missing, []
        if jpeg is not None:
            records = self.frames
            label = {"frame": len(records) + 1, "sample_index": self.index,
                     "timestamp_seconds": record["timestamp_seconds"]}
            blocks = [text(label), {"type": "image", "data": b64(jpeg), "mimeType": "image/jpeg"}]
        record_delta = _record_cost(record, bool(records))
        old_index, self.index = self.index, record["sample_end_index"]
        records.append(record)
        cost = _block_cost(blocks)
        est_space = self.limit - (self._base_bytes + self._record_bytes + record_delta) - self.block_bytes - 192
        if est_space <= cost + _SPACE_SLACK and cost > self._space():
            records.pop()
            self.index = old_index
            return False
        self._record_bytes += record_delta
        self.block_bytes += cost
        self.blocks.extend(blocks)
        return True

    def _add_frame(self):
        record, jpeg = _frame(self.src, self.start, self.end, self.rate, self.index,
                              self.count, self.width, self.deadline)
        return self._commit_frame(record, jpeg)

    def _should_stream(self):
        if self.rate < DENSE_MIN_RATE or self.count - self.index < DENSE_MIN_TARGETS:
            return False
        target = self.start + self.index / self.rate
        video = self.src.video
        if (video.start is not None and target < video.start
                and not (self.src.origin < 0 and video.start <= -self.src.origin)):
            return False
        if video.end is not None:
            if target >= video.end:
                return False
            in_stream_stop = min(self.count, math.ceil((video.end - self.start) * self.rate))
            if in_stream_stop - self.index < DENSE_MIN_TARGETS:
                return False
        return True

    def _add_frames_stream(self):
        video = self.src.video
        base = video.time_base
        with media.stream_frames(self.src, self.start, self.end, self.rate,
                                 self.index, self.count, self.width, self.deadline) as stream:
            for pts, jpeg in stream:
                target = self.start + self.index / self.rate
                tick = math.ceil((self.src.origin + target) / base)
                if pts < tick:
                    continue
                actual = pts * base - self.src.origin
                if actual < self.end:
                    stop = min(self.count, math.floor((actual - self.start) * self.rate) + 1)
                    record = {
                        "sample_index": self.index, "sample_end_index": stop,
                        "requested_seconds": float(target), "timestamp_seconds": float(actual),
                        "pts": pts, "time_base": str(base), "bytes": len(jpeg),
                    }
                    if not self._commit_frame(record, jpeg):
                        return False
                else:
                    record = {
                        "sample_index": self.index, "sample_end_index": self.count,
                        "target_seconds": float(target), "reason": "outside_window",
                    }
                    return self._commit_frame(record, None)
                if self.index >= self.count:
                    return True
                next_target = self.start + self.index / self.rate
                if video.end is not None and next_target >= video.end:
                    return True
        if self.index < self.count:
            target = self.start + self.index / self.rate
            if video.end is not None and target >= video.end:
                return True
            record = {
                "sample_index": self.index, "sample_end_index": self.count,
                "target_seconds": float(target), "reason": "no_later_frame",
            }
            return self._commit_frame(record, None)
        return True

    def _audio_info(self, n):
        zero = math.ceil(self.src.origin * SAMPLE_RATE)
        left = self.first_sample
        return {
            "requested_start_seconds": float(self.start), "requested_end_seconds": float(self.end),
            "start_seconds": float(Fraction(left, SAMPLE_RATE) - self.src.origin),
            "end_seconds": float(Fraction(left + n, SAMPLE_RATE) - self.src.origin),
            "start_sample": left - zero, "end_sample": left + n - zero,
            "sample_rate": SAMPLE_RATE, "sample_count": n, "pts_irregular": self.irregular,
            "mime": "audio/wav", "bytes": 44 + 2 * n,
        }

    def _audio_blocks(self, info, data):
        return [text({"audio": info}), {"type": "audio", "data": data, "mimeType": "audio/wav"}]

    def _add_audio(self):
        info = self._audio_info(self.audio_stop - self.pos)
        space = self._space(info) - _block_cost(self._audio_blocks(info, ""))
        capacity = (space // 4 * 3 - 44) // 2
        target = min(self.audio_stop, self.pos + capacity)
        while self.pos < target:
            # Decode the same blocks for every page size. A cut inside a block
            # resumes by slicing its PCM, never by restarting the resampler at the cut.
            offset = (self.pos - self.audio_base) % BLOCK_SAMPLES
            left = self.pos - offset
            right = min(left + BLOCK_SAMPLES, self.audio_stop)
            raw, deviations = media.audio_block(self.src, left, right, self.deadline)
            available = left + len(raw) // 2
            if available < right:
                self.audio_stop = available
                self.audio_end_status = "stream_end"
            next_pos = min(available, target)
            if next_pos < self.pos:
                raise MediaError("Audio ended before the continuation point")
            self.pcm.extend(raw[2 * offset:2 * (next_pos - left)])
            self.irregular |= any(start < next_pos and end > self.pos for start, end in deviations)
            self.pos = next_pos
            if self.pos == self.audio_stop:
                break

    def read(self):
        reason, error = "byte_budget", None
        try:
            while self.index < self.count:
                if self._should_stream():
                    if not self._add_frames_stream():
                        break
                elif not self._add_frame():
                    break
            if self.index == self.count and self.pos < self.audio_stop:
                self._add_audio()
        except PageTimeout as exc:
            reason, error = "time_budget", exc
        except MediaError as exc:
            reason, error = "error", exc
        audio = None
        if self.pcm:
            audio = self._audio_info(len(self.pcm) // 2)
            self.blocks.extend(self._audio_blocks(audio, b64(_wav(self.pcm))))
        summary = self._summary(reason, audio)
        if self.index == self.first_index and self.pos == self.first_sample:
            if error:
                raise error
            if summary["next_cursor"]:
                raise MediaError("Page cannot fit the next item. Increase page_bytes or reduce width.")
        if reason == "error":
            summary["error"] = str(error)
        content = [text(summary), *self.blocks]
        if len(compact({"content": content, "isError": False})) > self.limit:
            raise MediaError("Page cannot fit its metadata. Increase page_bytes.")
        return content


def read_segment(root, source, start_seconds, end_seconds, fps=1.0, width=480,
                 modalities=None, cursor=None, page_bytes=PAGE_BYTES, page_seconds=PAGE_SECONDS):
    beginning = time.monotonic()
    start = _number(start_seconds, "start_seconds")
    end = _number(end_seconds, "end_seconds")
    rate = _number(fps, "fps")
    if rate <= 0:
        raise ValueError("fps must be positive")
    if type(width) is not int or not 64 <= width <= MAX_WIDTH:
        raise ValueError(f"width must be an integer in [64,{MAX_WIDTH}]")
    if type(page_bytes) is not int or not 0 < page_bytes <= MAX_PAGE_BYTES:
        raise ValueError(f"page_bytes must be an integer in [1,{MAX_PAGE_BYTES}]")
    seconds = _number(page_seconds, "page_seconds")
    if not 0 < seconds <= MAX_PAGE_SECONDS:
        raise ValueError(f"page_seconds must be in (0,{MAX_PAGE_SECONDS}]")
    if modalities is None:
        modalities = ["frames", "audio"]
    if (not isinstance(modalities, list) or not modalities or
            any(x not in ("frames", "audio") for x in modalities) or
            len(set(modalities)) != len(modalities)):
        raise ValueError("modalities must contain frames or audio, without duplicates")
    path = source_path(root, source)
    identity = _identity(path)
    binding = compact([identity, str(start), str(end), str(rate), width, modalities]).encode()
    progress = _resume(binding, cursor) if cursor is not None else None
    deadline = beginning + float(seconds)
    src = media.inspect(path, deadline)
    if start < 0 or end <= start or end > src.duration:
        raise ValueError("Invalid time window. Use metadata to choose bounds.")
    result = Page(src, start, end, rate, width, modalities, binding, progress,
                  page_bytes, beginning, deadline).read()
    if _identity(path) != identity:
        raise MediaError("Source changed during extraction. Restart the query.")
    return result


SOURCE = {"type": "string", "description": "Local video path under the configured media root"}
TOOLS = [
    {
        "name": "get_metadata",
        "description": "Inspect a local video, including stream starts and durations in seconds.",
        "inputSchema": {"type": "object", "properties": {"source": SOURCE},
                        "required": ["source"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "read_segment",
        "description": (
            "Read [start_seconds, end_seconds) locally. Images use the first source PTS at or "
            "after each target. Multiple targets can map to one image. For more, repeat the "
            "query with next_cursor as cursor. Check errors and audio_status. Clients may "
            "forward media to remote models and may not support audio."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": SOURCE,
                "start_seconds": {"type": "number", "minimum": 0},
                "end_seconds": {"type": "number", "exclusiveMinimum": 0},
                "fps": {"type": "number", "exclusiveMinimum": 0, "default": 1},
                "width": {"type": "integer", "minimum": 64, "maximum": MAX_WIDTH, "default": 480},
                "modalities": {"type": "array", "items": {"enum": ["frames", "audio"]},
                               "uniqueItems": True, "minItems": 1, "default": ["frames", "audio"]},
                "cursor": {"type": "string", "description": "Opaque next_cursor from this server"},
                "page_bytes": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_BYTES,
                               "default": PAGE_BYTES, "description": "Serialized MCP result bytes"},
                "page_seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": MAX_PAGE_SECONDS,
                                 "default": PAGE_SECONDS, "description": "Wall time for media work"},
            },
            "required": ["source", "start_seconds", "end_seconds"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
]


def handle(root, req):
    method = req.get("method")
    params = req.get("params", {})
    if method == "initialize":
        allowed = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-07-28"}
        version = params.get("protocolVersion")
        return {"protocolVersion": version if version in allowed else "2025-11-25",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": NAME, "version": VERSION}}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "ping":
        return {}
    if method == "tools/call":
        try:
            name, args = params["name"], params.get("arguments", {})
            if name == "get_metadata":
                content = [text(probe(root, **args)[1])]
            elif name == "read_segment":
                content = read_segment(root, **args)
            else:
                raise ValueError("Unknown tool")
            return {"content": content, "isError": False}
        except (TypeError, KeyError, OverflowError):
            error = "Invalid tool arguments"
        except OSError:
            error = "Media root or file is unavailable"
        except ValueError as exc:
            error = str(exc)
        return {"content": [text({"error": error})], "isError": True}
    raise NotImplementedError(method)


def serve(root):
    for line in sys.stdin.buffer:
        try:
            req = json.loads(line)
        except (UnicodeDecodeError, ValueError):
            print(compact({"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32700, "message": "Parse error"}}), flush=True)
            continue
        if not isinstance(req, dict) or not isinstance(req.get("method"), str):
            print(compact({"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32600, "message": "Invalid request"}}), flush=True)
            continue
        if "id" not in req:
            continue
        resp = {"jsonrpc": "2.0", "id": req["id"]}
        try:
            if not isinstance(req.get("params", {}), dict):
                resp["error"] = {"code": -32602, "message": "Invalid params"}
            else:
                resp["result"] = handle(root, req)
        except NotImplementedError:
            resp["error"] = {"code": -32601, "message": "Method not found"}
        except Exception:
            resp["error"] = {"code": -32603, "message": "Internal error"}
        print(compact(resp), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.environ.get("LOCAL_VIDEO_ROOT"),
                        help="Explicit media directory (default: LOCAL_VIDEO_ROOT)")
    configured = parser.parse_args().root
    serve(Path(configured) if configured and configured.strip() else None)
