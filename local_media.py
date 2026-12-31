"""Read-only FFmpeg operations. All query times are relative to the container start."""

import json
import math
import queue
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
INPUT_OPTIONS = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,avi"]
TIMEOUT = 30
SAMPLE_RATE = 16000
BLOCK_SAMPLES = 8 * SAMPLE_RATE

_SHOWINFO_CONFIG_RE = re.compile(
    rb"^(\[Parsed_showinfo_\d+ @ [^\r\n\]]+\])[ \t]+\[info\][ \t]+config in time_base:[ \t]*(\d+/\d+)\b"
)
_SHOWINFO_FRAME_RE = re.compile(
    rb"^(\[Parsed_showinfo_\d+ @ [^\r\n\]]+\])[ \t]+\[info\][ \t]+n:[ \t]*(\d+)[ \t]+pts:[ \t]*(-?\d+)[ \t]"
)
_EMPTY_OUTPUT_RE = re.compile(
    rb"^(?:\[[^\r\n\]]+\][ \t]+)?\[(?:info|warning)\][ \t]+(?:frame=[ \t]*0\b|Output file is empty)"
)
_ERROR_LINE_RE = re.compile(
    rb"^(?:\[[^\r\n\]]+\][ \t]+)?\[(?:error|fatal)\][ \t]+"
)


class MediaError(ValueError):
    """An error safe to send without FFmpeg logs or host paths."""


class PageTimeout(MediaError):
    """The caller's time budget was exhausted before the next item finished."""


def run(args, deadline=None):
    remaining = TIMEOUT if deadline is None else deadline - time.monotonic()
    if remaining <= 0:
        raise PageTimeout("Page time budget exhausted. Increase page_seconds.")
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=min(TIMEOUT, remaining), check=False)
    except subprocess.TimeoutExpired as exc:
        if remaining < TIMEOUT:
            raise PageTimeout("Page time budget exhausted. Increase page_seconds.") from exc
        raise MediaError(f"{args[0]} timed out after {TIMEOUT} seconds") from exc
    except OSError as exc:
        raise MediaError(f"Cannot run {args[0]}. Check installation and PATH.") from exc
    if result.returncode:
        raise MediaError(f"{args[0]} failed (exit {result.returncode})")
    return result


def source_path(root, source):
    if root is None or not str(root).strip():
        raise ValueError("Missing media root. Configure --root or LOCAL_VIDEO_ROOT.")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Provide a local video path")
    for value in (str(root), source):
        if "://" in value or value.replace("\\", "/").startswith("//"):
            raise ValueError("Only a local media root and local files are supported")
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Media root must be a directory")
    path = Path(source)
    if path.suffix.lower() not in EXTENSIONS or (path.drive and not path.is_absolute()):
        raise ValueError("Unsupported media path")
    path = (root / path).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError("File is outside the media root or has an unsupported format")
    return path


def _fraction(value):
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError):
        return None


@dataclass(frozen=True)
class Track:
    index: int
    time_base: Fraction
    start: Fraction | None
    duration: Fraction | None

    @property
    def end(self):
        if self.start is not None and self.duration is not None:
            return self.start + self.duration
        return None


def _track(stream, origin):
    base = _fraction(stream.get("time_base"))
    if not base or base < 0:
        raise MediaError("Missing stream time base")
    start = _fraction(stream.get("start_pts"))
    start = start * base if start is not None else _fraction(stream.get("start_time"))
    duration = _fraction(stream.get("duration_ts"))
    duration = duration * base if duration else _fraction(stream.get("duration"))
    return Track(stream["index"], base, None if start is None else start - origin,
                 duration if duration and duration > 0 else None)


@dataclass(frozen=True)
class Source:
    path: Path
    origin: Fraction
    duration: Fraction
    video: Track
    audio: Track | None
    width: int
    height: int
    fps: float

    def metadata(self):
        result = {
            "duration_seconds": float(self.duration), "source_start_seconds": float(self.origin),
            "width": self.width, "height": self.height, "fps": self.fps,
            "has_audio": self.audio is not None,
        }
        for name, track in (("video", self.video), ("audio", self.audio)):
            result[name + "_stream_index"] = track.index if track else None
            result[name + "_time_base"] = str(track.time_base) if track else None
            for attr in ("start", "duration", "end"):
                value = getattr(track, attr, None)
                result[f"{name}_{attr}_seconds"] = None if value is None else float(value)
        return result


def _parse_angle(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        angle = float(value)
    except (TypeError, ValueError):
        return None
    return angle if math.isfinite(angle) else None


def _rotation(stream):
    side_data = stream.get("side_data_list")
    if isinstance(side_data, list):
        for entry in side_data:
            if isinstance(entry, dict) and "rotation" in entry:
                angle = _parse_angle(entry["rotation"])
                if angle is not None:
                    return angle
    tags = stream.get("tags")
    if isinstance(tags, dict):
        return _parse_angle(tags.get("rotate"))
    return None


def _swaps_dimensions(angle):
    if angle is None:
        return False
    nearest = round(angle)
    return abs(angle - nearest) < 1e-6 and nearest % 180 == 90


def inspect(path, deadline=None):
    fields = ("format=duration,start_time:"
              "stream=index,codec_type,width,height,avg_frame_rate,time_base,"
              "start_time,start_pts,duration,duration_ts:stream_disposition=attached_pic:"
              "stream_side_data=rotation:stream_tags=rotate")
    p = run(["ffprobe", "-v", "error", *INPUT_OPTIONS, "-show_entries", fields,
             "-of", "json", str(path)], deadline)
    info = json.loads(p.stdout)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video:
        raise MediaError("No video stream")
    fmt = info.get("format", {})
    duration = _fraction(fmt.get("duration"))
    if not duration or duration <= 0:
        raise MediaError("Unknown video duration")
    origin = _fraction(fmt.get("start_time")) or Fraction(0)
    width, height = video["width"], video["height"]
    if _swaps_dimensions(_rotation(video)):
        width, height = height, width
    return Source(path, origin, duration, _track(video, origin),
                  _track(audio, origin) if audio else None,
                  width, height, float(_fraction(video.get("avg_frame_rate")) or 0))


def _input(src, track, seek):
    args = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-v", "level+info", "-xerror", "-copyts"]
    if seek > 0:
        # Input -ss is relative to format.start_time. Keep source PTS through the filters.
        args += ["-ss", f"{math.floor(seek * 1_000_000)}us"]
        if track is src.video:
            args += ["-noaccurate_seek"]
    return [*args, *INPUT_OPTIONS, "-i", str(src.path), "-map", f"0:{track.index}"]


def frame_at(src, target, width, deadline):
    """Seek to the preceding keyframe, then select the first PTS at or after target."""
    base = src.video.time_base
    tick = math.ceil((src.origin + target) / base)
    vf = (f"trim=start_pts={tick},showinfo=checksum=0,"
          f"scale={width}:-2,format=yuvj420p")
    p = run([*_input(src, src.video, target), "-an", "-frames:v", "1", "-vf", vf,
             "-fps_mode", "passthrough", "-threads:v", "1", "-c:v", "mjpeg",
             "-q:v", "3", "-f", "image2pipe", "pipe:1"], deadline)
    stamp = re.search(
        rb"^(\[Parsed_showinfo_\d+ @ [^\r\n\]]+\])[ \t]+\[info\][ \t]+n:[ \t]*0[ \t]+pts:[ \t]*(-?\d+)[ \t]",
        p.stderr, re.MULTILINE)
    if (not stamp and not p.stdout and
            re.search(rb"^(?:\[[^\r\n\]]+\][ \t]+)?\[(?:info|warning)\][ \t]+"
                      rb"(?:frame=[ \t]*0\b|Output file is empty)", p.stderr, re.MULTILINE)):
        return None
    unit = (re.search(rb"^" + re.escape(stamp[1]) + rb"[ \t]+\[info\][ \t]+config in time_base:[ \t]*(\d+/\d+)\b",
                      p.stderr, re.MULTILINE)
            if stamp else None)
    if not stamp or not unit or Fraction(unit[1].decode()) != base or not p.stdout:
        raise MediaError("Cannot verify decoded frame and source PTS")
    pts = int(stamp[2])
    if pts < tick:
        raise MediaError("Decoded frame precedes the requested timestamp")
    return pts, p.stdout


class _JpegStreamParser:
    """Incremental JPEG boundary parser for FFmpeg image2pipe MJPEG output."""

    def __init__(self):
        self._buf = bytearray()
        self._pos = 0
        self._started = False
        self._in_scan = False

    def feed(self, chunk):
        if chunk:
            self._buf.extend(chunk)
        frames = []
        buf = self._buf
        while True:
            if not self._started:
                if len(buf) < 2:
                    break
                if buf[0] != 0xFF or buf[1] != 0xD8:
                    raise MediaError("Cannot verify decoded frame and source PTS")
                self._started = True
                self._pos = 2
                self._in_scan = False

            if self._in_scan:
                pos = self._pos
                n = len(buf)
                while True:
                    idx = buf.find(b"\xff", pos)
                    if idx == -1:
                        self._pos = n
                        return frames
                    if idx + 1 >= n:
                        self._pos = idx
                        return frames
                    nxt = buf[idx + 1]
                    if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                        pos = idx + 2
                    elif nxt == 0xFF:
                        pos = idx + 1
                    else:
                        self._in_scan = False
                        self._pos = idx + 1
                        break

            pos = self._pos
            n = len(buf)
            while pos < n and buf[pos] == 0xFF:
                pos += 1
            if pos >= n:
                self._pos = pos
                break
            marker = buf[pos]
            pos += 1
            if marker == 0xD9:
                frames.append(bytes(buf[:pos]))
                del buf[:pos]
                self._pos = 0
                self._started = False
                self._in_scan = False
                continue
            if marker == 0x00 or marker == 0xD8:
                raise MediaError("Cannot verify decoded frame and source PTS")
            if marker == 0x01 or 0xD0 <= marker <= 0xD7:
                self._pos = pos
                continue
            if pos + 2 > n:
                self._pos = pos - 1
                break
            seg_len = (buf[pos] << 8) | buf[pos + 1]
            if seg_len < 2:
                raise MediaError("Cannot verify decoded frame and source PTS")
            if pos + seg_len > n:
                self._pos = pos - 1
                break
            pos += seg_len
            self._pos = pos
            if marker == 0xDA:
                self._in_scan = True
        return frames

    def finish(self):
        if self._buf:
            raise MediaError("Cannot verify decoded frame and source PTS")


def _select_expr(src, start, end, rate, first_index, count, first_tick):
    """Conservative FFmpeg select expression that preserves source PTS and never drops a target."""
    remaining = count - first_index
    if rate > 15 or remaining > 100_000:
        return None
    base = src.video.time_base
    scale_fac = float(base * rate)
    offset = float((first_tick * base - src.origin - start) * rate - first_index)
    if not (math.isfinite(scale_fac) and math.isfinite(offset) and scale_fac > 0):
        return None
    x = f"((pts-({first_tick}))*{scale_fac:.17g}+{offset:.17g})"
    return (
        f"select='if(isnan(prev_selected_pts),"
        f"st(0,floor({x}-1e-6))*0+1,"
        f"if(gt(floor({x}+1e-6),ld(0)),"
        f"st(0,floor({x}-1e-6))*0+1,0))'"
    )


def _put_with_stop(q, item, stop_event):
    while not stop_event.is_set():
        try:
            q.put(item, timeout=0.05)
            return
        except queue.Full:
            continue


def _drain_queue(q):
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return


def _terminate_proc(proc):
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass


@contextmanager
def stream_frames(src, start, end, rate, first_index, count, width, deadline):
    """Stream decoded (pts, jpeg) frames from a single FFmpeg process for dense intervals."""
    now = time.monotonic()
    proc_deadline = now + TIMEOUT
    effective_deadline = proc_deadline if deadline is None else min(proc_deadline, deadline)
    if effective_deadline - now <= 0:
        if deadline is not None and deadline <= proc_deadline:
            raise PageTimeout("Page time budget exhausted. Increase page_seconds.")
        raise MediaError(f"ffmpeg timed out after {TIMEOUT} seconds")

    base = src.video.time_base
    first_target = start + first_index / rate
    first_tick = math.ceil((src.origin + first_target) / base)
    select = _select_expr(src, start, end, rate, first_index, count, first_tick)
    filters = [f"trim=start_pts={first_tick}"]
    if select is not None:
        filters.append(select)
    filters.extend(["showinfo=checksum=0", f"scale={width}:-2", "format=yuvj420p"])
    vf = ",".join(filters)
    args = [
        *_input(src, src.video, first_target), "-an", "-vf", vf,
        "-fps_mode", "passthrough", "-threads:v", "1", "-c:v", "mjpeg",
        "-q:v", "3", "-f", "image2pipe", "pipe:1",
    ]
    try:
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise MediaError(f"Cannot run {args[0]}. Check installation and PATH.") from exc

    stop_event = threading.Event()
    stdout_q = queue.Queue(maxsize=8)
    stderr_q = queue.Queue()

    def _read_stdout():
        parser = _JpegStreamParser()
        try:
            while not stop_event.is_set():
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                for frame in parser.feed(chunk):
                    _put_with_stop(stdout_q, ("jpeg", frame), stop_event)
                    if stop_event.is_set():
                        return
            if not stop_event.is_set():
                parser.finish()
                _put_with_stop(stdout_q, ("eof", None), stop_event)
        except MediaError as exc:
            _put_with_stop(stdout_q, ("error", exc), stop_event)
        except OSError:
            if not stop_event.is_set():
                _put_with_stop(stdout_q, ("eof", None), stop_event)

    def _read_stderr():
        time_bases = {}
        active_instance = None
        expected_n = 0
        saw_empty = False
        saw_error = False
        try:
            for raw_line in proc.stderr:
                if stop_event.is_set():
                    return
                cfg = _SHOWINFO_CONFIG_RE.match(raw_line)
                if cfg:
                    tb = _fraction(cfg[2].decode("ascii"))
                    if tb is not None:
                        time_bases[cfg[1]] = tb
                    continue
                frame_m = _SHOWINFO_FRAME_RE.match(raw_line)
                if frame_m:
                    inst = frame_m[1]
                    n_val = int(frame_m[2])
                    pts = int(frame_m[3])
                    if active_instance is None:
                        active_instance = inst
                    if (inst != active_instance or time_bases.get(inst) != base
                            or n_val != expected_n):
                        stderr_q.put(("error", MediaError("Cannot verify decoded frame and source PTS")))
                        return
                    expected_n += 1
                    stderr_q.put(("pts", pts))
                    continue
                if _EMPTY_OUTPUT_RE.match(raw_line):
                    saw_empty = True
                elif _ERROR_LINE_RE.match(raw_line):
                    saw_error = True
            stderr_q.put(("eof", (saw_empty, saw_error)))
        except OSError:
            if not stop_event.is_set():
                stderr_q.put(("eof", (saw_empty, saw_error)))

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    def _remaining():
        rem = effective_deadline - time.monotonic()
        if rem <= 0:
            if deadline is not None and deadline <= proc_deadline:
                raise PageTimeout("Page time budget exhausted. Increase page_seconds.")
            raise MediaError(f"ffmpeg timed out after {TIMEOUT} seconds")
        return rem

    def _qget(q):
        try:
            return q.get(timeout=_remaining())
        except queue.Empty:
            if deadline is not None and deadline <= proc_deadline:
                raise PageTimeout("Page time budget exhausted. Increase page_seconds.") from None
            raise MediaError(f"ffmpeg timed out after {TIMEOUT} seconds") from None

    def _wait_proc():
        try:
            return proc.wait(timeout=_remaining())
        except subprocess.TimeoutExpired as exc:
            if deadline is not None and deadline <= proc_deadline:
                raise PageTimeout("Page time budget exhausted. Increase page_seconds.") from exc
            raise MediaError(f"ffmpeg timed out after {TIMEOUT} seconds") from exc

    def _generator():
        yielded = 0
        while True:
            kind, payload = _qget(stdout_q)
            if kind == "jpeg":
                ekind, epayload = _qget(stderr_q)
                if ekind == "error":
                    raise epayload
                if ekind == "eof":
                    rc = _wait_proc()
                    if rc:
                        raise MediaError(f"ffmpeg failed (exit {rc})")
                    raise MediaError("Cannot verify decoded frame and source PTS")
                pts = epayload
                if pts < first_tick:
                    raise MediaError("Decoded frame precedes the requested timestamp")
                yielded += 1
                yield pts, payload
            elif kind == "error":
                rc = _wait_proc()
                if rc:
                    raise MediaError(f"ffmpeg failed (exit {rc})")
                raise payload
            else:
                # Normal EOF on stdout
                rc = _wait_proc()
                if rc:
                    raise MediaError(f"ffmpeg failed (exit {rc})")
                ekind, epayload = _qget(stderr_q)
                if ekind == "error":
                    raise epayload
                if ekind == "pts":
                    raise MediaError("Cannot verify decoded frame and source PTS")
                saw_empty, saw_error = epayload
                if saw_error:
                    raise MediaError("ffmpeg failed (exit 1)")
                if yielded == 0 and not saw_empty:
                    raise MediaError("Cannot verify decoded frame and source PTS")
                return

    gen = _generator()
    try:
        yield gen
    finally:
        stop_event.set()
        gen.close()
        _terminate_proc(proc)
        _drain_queue(stdout_q)
        _drain_queue(stderr_q)
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)


def audio_block(src, first, stop, deadline):
    """Decode [first, stop) on the absolute 16 kHz grid, with seek preroll."""
    def decode(seek, left, right=None):
        trim = f"atrim=start_pts={left}"
        if right is not None:
            trim += f":end_pts={right}"
        af = f"aresample={SAMPLE_RATE}:ochl=mono:osf=s16,{trim},ashowinfo"
        limit = ["-frames:a", "1"] if right is None else []
        p = run([*_input(src, src.audio, seek), "-vn", "-af", af, *limit,
                 "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"], deadline)
        stamps = [(int(pts), int(size)) for pts, size in re.findall(
            rb"^\[Parsed_ashowinfo_\d+ @ [^\r\n\]]+\][ \t]+\[info\][ \t]+n:[ \t]*\d+[ \t]+"
            rb"pts:[ \t]*(-?\d+)[ \t][^\r\n]*?nb_samples:[ \t]*(\d+)\b",
            p.stderr, re.MULTILINE)]
        if bool(stamps) != bool(p.stdout) or any(size <= 0 for _, size in stamps):
            raise MediaError("Inconsistent decoded audio sample count")
        if stamps and stamps[0][0] < left:
            raise MediaError("Audio does not start on the requested sample boundary")
        # The filter can log more frames than the one sent to the probe output.
        expected = sum(size for _, size in stamps) if right is not None else (
            stamps[0][1] if stamps else 0)
        if len(p.stdout) != 2 * expected:
            raise MediaError("Inconsistent decoded audio sample count")
        return p.stdout, stamps

    seek = max(0, math.floor(Fraction(first, SAMPLE_RATE) - src.origin) - 1)
    raw, stamps = decode(seek, first, stop)
    if seek and (not stamps or stamps[0][0] != first or sum(stamps[-1]) < stop):
        # A seek can skip audio. Confirm missing boundaries from the beginning.
        raw, stamps = decode(0, first, stop)
    overlap_limit = (int(src.audio.time_base * SAMPLE_RATE)
                     if src.audio.time_base > Fraction(1, SAMPLE_RATE) else 0)
    cursor = first
    raw_offset = 0
    prev_pts = None
    out = bytearray()
    discontinuities = []
    for pts, size in stamps:
        if pts >= stop or pts + size > stop:
            raise MediaError("Inconsistent decoded audio sample count")
        if pts > cursor:
            discontinuities.append((cursor, pts))
            out.extend(b"\x00\x00" * (pts - cursor))
            cursor = pts
        elif pts < cursor:
            overlap = cursor - pts
            if prev_pts is None or pts < prev_pts or overlap > overlap_limit:
                raise MediaError("Inconsistent decoded audio sample count")
            discontinuities.append((pts, cursor))
            if size > overlap:
                out.extend(raw[raw_offset + 2 * overlap:raw_offset + 2 * size])
                cursor = pts + size
            raw_offset += 2 * size
            prev_pts = pts
            continue
        out.extend(raw[raw_offset:raw_offset + 2 * size])
        raw_offset += 2 * size
        cursor += size
        prev_pts = pts
    # Pad a short or empty block only when a later frame proves an internal gap.
    if cursor < stop and decode(0, stop)[1]:
        discontinuities.append((cursor, stop))
        out.extend(b"\x00\x00" * (stop - cursor))
    return bytes(out), discontinuities
