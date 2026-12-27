"""Read-only FFmpeg operations. All query times are relative to the container start."""

import json
import math
import re
import subprocess
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
INPUT_OPTIONS = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,avi"]
TIMEOUT = 30
SAMPLE_RATE = 16000
BLOCK_SAMPLES = 8 * SAMPLE_RATE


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


def audio_block(src, first, stop, deadline):
    """Decode [first, stop) on the absolute 16 kHz grid, with seek preroll."""
    seek = max(0, math.floor(Fraction(first, SAMPLE_RATE) - src.origin) - 1)
    af = (f"aresample={SAMPLE_RATE}:ochl=mono:osf=s16,"
          f"atrim=start_pts={first}:end_pts={stop},ashowinfo")
    p = run([*_input(src, src.audio, seek), "-vn", "-af", af,
             "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"], deadline)
    stamps = [(int(pts), int(size)) for pts, size in re.findall(
        rb"^\[Parsed_ashowinfo_\d+ @ [^\r\n\]]+\][ \t]+\[info\][ \t]+n:[ \t]*\d+[ \t]+"
        rb"pts:[ \t]*(-?\d+)[ \t][^\r\n]*?nb_samples:[ \t]*(\d+)\b",
        p.stderr, re.MULTILINE)]
    if not stamps and not p.stdout:
        return b"", []
    if not stamps or (stamps[0][0] != first and not (first <= 0 and first < stamps[0][0] < stop)):
        raise MediaError("Audio does not start on the requested sample boundary")
    if len(p.stdout) != 2 * sum(size for _, size in stamps):
        raise MediaError("Inconsistent decoded audio sample count")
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
                out.extend(p.stdout[raw_offset + 2 * overlap:raw_offset + 2 * size])
                cursor = pts + size
            raw_offset += 2 * size
            prev_pts = pts
            continue
        out.extend(p.stdout[raw_offset:raw_offset + 2 * size])
        raw_offset += 2 * size
        cursor += size
        prev_pts = pts
    return bytes(out), discontinuities
