"""Offline regression suite. Fixtures live only for the duration of the tests."""

import base64
import contextlib
import hashlib
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest import mock

import local_media as media
import video_mcp as m

ROOT = Path(__file__).resolve().parent
SERVER = [sys.executable, "-B", str(ROOT / "video_mcp.py")]
FFMPEG = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error"]
VIDEO = ["-c:v", "libx264", "-threads:v", "1", "-pix_fmt", "yuv420p"]


def command(args):
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, check=True,
                          timeout=45).stdout


def generate(path, inputs, options=()):
    args = FFMPEG.copy()
    for source in inputs:
        args.extend(["-f", "lavfi", "-i", source])
    command([*args, *options, *VIDEO, str(path)])


def make_fixtures(root):
    colors = [f"color=c={color}:s=320x180:r=24:d=3" for color in ("red", "lime", "blue")]
    sounds = ["sine=frequency=440:sample_rate=48000:duration=3", "anullsrc=r=48000:cl=mono:d=3",
              "sine=frequency=880:sample_rate=48000:duration=3"]
    generate(root / "fixture.mp4", colors + sounds, [
        "-filter_complex", "[0:v][3:a][1:v][4:a][2:v][5:a]concat=n=3:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]", "-c:a", "aac"])
    generate(root / "sparse.mp4", ["color=green:s=96x64:r=1:d=76"], ["-g", "5"])
    generate(root / "vfr.mp4", ["color=orange:s=96x64:r=10:d=2"], [
        "-vf", "select='eq(n,0)+eq(n,1)+eq(n,4)+eq(n,9)+eq(n,14)+eq(n,18)'",
        "-fps_mode", "vfr", "-bf", "0", "-g", "4"])
    generate(root / "tail.mov", ["color=red:s=96x64:r=4:d=2.25",
                                 "sine=frequency=733:sample_rate=44100:duration=34"], [
        "-vf", "setpts=PTS+0.5/TB", "-fps_mode", "passthrough", "-c:a", "pcm_s16le"])
    generate(root / "offset.mov", ["testsrc2=s=96x64:r=4:d=4",
                                   "sine=frequency=500:sample_rate=48000:duration=1.5"], [
        "-vf", "setpts=PTS+5/TB", "-af", "asetpts=PTS+5.5/TB",
        "-fps_mode", "passthrough", "-c:a", "pcm_s16le"])
    damaged = root / "damaged.mp4"
    generate(damaged, ["testsrc2=s=96x64:r=10:d=6"], ["-g", "1"])
    packets = json.loads(command(["ffprobe", "-v", "error", "-show_entries", "packet=pos,size",
                                  "-of", "json", str(damaged)]))["packets"]
    with damaged.open("r+b") as stream:
        stream.seek(int(packets[50]["pos"]))
        stream.write(b"\xff" * int(packets[50]["size"]))
    command([*FFMPEG, "-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=5",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5",
             "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8",
             "-c:a", "libopus", str(root / "webm_vp9_opus.webm")])
    command([*FFMPEG, "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=24:d=5",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5",
             "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8",
             "-c:a", "libvorbis", str(root / "webm_vp8_vorbis.webm")])
    generate(root / "mkv_h264_opus.mkv", ["color=c=green:s=160x120:r=24:d=5",
                                          "sine=frequency=440:sample_rate=48000:duration=5"], [
        "-c:a", "libopus"])
    generate(root / "mkv_h264_aac.mkv", ["color=c=yellow:s=160x120:r=24:d=5",
                                         "sine=frequency=440:sample_rate=48000:duration=5"], [
        "-c:a", "aac"])
    generate(root / "mkv_h264_vorbis.mkv", ["color=c=cyan:s=160x120:r=24:d=5",
                                            "sine=frequency=440:sample_rate=48000:duration=5"], [
        "-c:a", "libvorbis"])
    command([*FFMPEG, "-f", "lavfi", "-i", "color=c=purple:s=96x64:r=1:d=30",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=30",
             "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8",
             "-c:a", "libopus", str(root / "overview.webm")])
    generate(root / "no_editlist.mp4", ["color=c=red:s=160x120:r=24:d=4",
                                        "sine=frequency=440:sample_rate=48000:duration=4"], [
        "-c:a", "aac", "-use_editlist", "0"])


def summary(content):
    return json.loads(content[0]["text"])


def images(content):
    return [base64.b64decode(x["data"], validate=True) for x in content if x["type"] == "image"]


def jpeg_dimensions(data):
    if not data.startswith(b"\xff\xd8"):
        raise AssertionError("Not a JPEG image")
    i = 2
    while i < len(data):
        while i < len(data) and data[i] == 0xFF:
            i += 1
        if i >= len(data):
            break
        marker = data[i]
        i += 1
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            _, _, height, width = struct.unpack(">HBHH", data[i:i + 7])
            return width, height
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        length = struct.unpack(">H", data[i:i + 2])[0]
        i += length
    raise AssertionError("JPEG SOF marker not found")


def pcm(content):
    block = next((x for x in content if x["type"] == "audio"), None)
    if block is None:
        return b""
    with wave.open(io.BytesIO(base64.b64decode(block["data"], validate=True))) as wav:
        return wav.readframes(wav.getnframes())


def request(name, args, ident=1):
    return {"jsonrpc": "2.0", "id": ident, "method": "tools/call",
            "params": {"name": name, "arguments": args}}


def exchange(messages, *options, root=None, server=SERVER, cwd=None):
    env = os.environ.copy()
    env.pop("LOCAL_VIDEO_ROOT", None)
    if root is not None:
        env["LOCAL_VIDEO_ROOT"] = str(root)
    lines = [row if isinstance(row, str) else json.dumps(row) for row in messages]
    p = subprocess.run([*server, *options], cwd=cwd, input="\n".join(lines) + "\n", capture_output=True,
                       encoding="utf-8", timeout=45, check=True, env=env)
    return [json.loads(x) for x in p.stdout.splitlines()]


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="local-video-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "media"
        cls.root.mkdir()
        make_fixtures(cls.root)
        cls.fixture = cls.root / "fixture.mp4"
        cls.sha = hashlib.sha256(cls.fixture.read_bytes()).hexdigest()

    def pages(self, *args, page_bytes, **kwargs):
        cursor = None
        seen = set()
        while True:
            result = m.read_segment(self.root, *args, **kwargs, cursor=cursor, page_bytes=page_bytes)
            wire = json.dumps({"content": result, "isError": False}, separators=(",", ":")).encode()
            self.assertLessEqual(len(wire), page_bytes)
            s = summary(result)
            self.assertNotIn("error", s)
            cursor = s["next_cursor"]
            self.assertEqual(s["status"], "partial" if cursor else "complete")
            yield result
            if cursor is None:
                self.assertTrue(s["frames_done"] and s["audio_done"])
                self.assertEqual(s["next_sample_index"], s["sample_count"])
                return
            self.assertNotIn(cursor, seen)
            seen.add(cursor)
            self.assertLess(len(seen), 200, "pagination did not finish")

    def test_metadata(self):
        _, r = m.probe(self.root, "fixture.mp4")
        self.assertAlmostEqual(r["duration_seconds"], 9, places=2)
        self.assertEqual((r["width"], r["height"], r["fps"], r["has_audio"]), (320, 180, 24, True))
        self.assertEqual((r["video_duration_seconds"], r["audio_duration_seconds"]), (9, 9))

    def test_frames_and_audio(self):
        result = m.read_segment(self.root, "fixture.mp4", 1, 8, 0.5, 320, ["frames", "audio"])
        s = summary(result)
        self.assertEqual(len(s["frames"]), 4)
        self.assertFalse(s["missing_frames"])
        for frame in s["frames"]:
            self.assertAlmostEqual(frame["requested_seconds"], frame["timestamp_seconds"], places=2)
        self.assertEqual(len(images(result)), 4)
        for image in images(result):
            self.assertTrue(image.startswith(b"\xff\xd8"))
        audio = next(x for x in result if x["type"] == "audio")
        with wave.open(io.BytesIO(base64.b64decode(audio["data"]))) as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth()), (1, 16000, 2))
            self.assertEqual(wav.getnframes(), 7 * 16000)
            self.assertEqual(len(wav.readframes(7 * 16000)), 7 * 16000 * 2)

    def test_non_grid_timestamp(self):
        result = m.read_segment(self.root, "fixture.mp4", 3.123, 4, 1, 320, ["frames"])
        frame = summary(result)["frames"][0]
        self.assertGreaterEqual(frame["timestamp_seconds"], 3.123)
        self.assertLess(frame["timestamp_seconds"], 3.17)
        self.assertEqual(frame["timestamp_seconds"], 3.125)

    def test_scope_and_invalid(self):
        outside = self.root.parent / "outside.mp4"
        outside.write_bytes(self.fixture.read_bytes())
        for bad in ("../video_mcp.py", "../outside.mp4", str(outside), "https://example.com/a.mp4",
                    "//host/share/movie.mp4", r"\\host\share\clip.mp4", "file:///tmp/example.mp4", ""):
            with self.subTest(bad=bad), self.assertRaises((ValueError, OSError)):
                m.probe(self.root, bad)
        for root in ("", self.fixture, r"\\host\share"):
            with self.assertRaises(ValueError):
                m.probe(root, str(self.fixture))
        with self.assertRaises(ValueError):
            m.read_segment(self.root, "fixture.mp4", 8, 10)
        self.assertEqual(m.probe(self.root, str(self.fixture))[0], self.fixture.resolve())
        disguised = self.root / "playlist.mp4"
        disguised.write_text("ffconcat version 1.0\nfile 'fixture.mp4'\n", encoding="utf-8")
        with self.assertRaisesRegex(media.MediaError, "ffprobe failed"):
            m.probe(self.root, disguised.name)

    def test_original_108_targets_are_paged(self):
        pages = list(self.pages("fixture.mp4", 0, 9, 12, 320, ["frames"], page_bytes=12000))
        self.assertGreater(len(pages), 1)
        frames = [f for page in pages for f in summary(page)["frames"]]
        self.assertEqual([f["sample_index"] for f in frames], list(range(108)))
        self.assertEqual([f["sample_end_index"] for f in frames], list(range(1, 109)))
        self.assertEqual([f["pts"] * Fraction(f["time_base"]) for f in frames],
                         [Fraction(i, 12) for i in range(108)])
        self.assertEqual(sum(len(images(p)) for p in pages), 108)
        self.assertFalse(any(summary(p)["missing_frames"] for p in pages))

    def test_no_mutation(self):
        m.read_segment(self.root, "fixture.mp4", 0, 1)
        self.assertEqual(hashlib.sha256(self.fixture.read_bytes()).hexdigest(), self.sha)

    def test_stdio_roundtrip(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            request("read_segment", {"source": "fixture.mp4", "start_seconds": 0, "end_seconds": 1,
                                     "modalities": ["frames", "audio"]}, 3)]
        rows = exchange(messages, "--root", str(self.root))
        self.assertEqual([x["id"] for x in rows], [1, 2, 3])
        self.assertEqual(rows[0]["result"]["protocolVersion"], "2025-11-25")
        tools = rows[1]["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["get_metadata", "read_segment"])
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
        self.assertTrue({"cursor", "page_bytes", "page_seconds"} <=
                        tools[1]["inputSchema"]["properties"].keys())
        self.assertFalse(rows[2]["result"]["isError"])
        self.assertEqual({x["type"] for x in rows[2]["result"]["content"]}, {"text", "image", "audio"})

    def test_vfr_page_seams_match_source_pts(self):
        args = ("vfr.mp4", 0, 1.9, 20, 128, ["frames"])
        whole = m.read_segment(self.root, *args)
        pages = list(self.pages(*args, page_bytes=2400))
        self.assertGreater(len(pages), 1)
        frames = [f for page in pages for f in summary(page)["frames"]]
        missing = [f for page in pages for f in summary(page)["missing_frames"]]
        self.assertEqual(frames, summary(whole)["frames"])
        self.assertEqual(missing, summary(whole)["missing_frames"])
        self.assertEqual([im for p in pages for im in images(p)], images(whole))
        self.assertEqual(len(set(images(whole))), 1, "the source should have identical pictures")
        pts = json.loads(command(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                  "-show_entries", "frame=pts", "-of", "json",
                                  str(self.root / "vfr.mp4")]))["frames"]
        ticks = [x["pts"] for x in pts]
        self.assertEqual([f["pts"] for f in frames], ticks)
        base = Fraction(m.probe(self.root, args[0])[1]["video_time_base"])
        actual = [(i, f.get("pts")) for f in frames + missing
                  for i in range(f["sample_index"], f["sample_end_index"])]
        expected = [(i, next((t for t in ticks if t * base >= Fraction(i, 20)), None))
                    for i in range(38)]
        self.assertEqual(actual, expected)

    def test_sparse_and_no_audio(self):
        result = m.read_segment(self.root, "sparse.mp4", 0, 76, 0.04)
        s = summary(result)
        self.assertEqual([f["timestamp_seconds"] for f in s["frames"]], [0, 25, 50, 75])
        self.assertFalse(s["has_source_audio"])
        self.assertEqual(s["audio_status"], "no_track")
        self.assertIsNone(s["audio"])
        self.assertFalse(pcm(result))
        only = summary(m.read_segment(self.root, "sparse.mp4", 0, 76, modalities=["audio"]))
        self.assertEqual((only["audio_status"], only["next_cursor"]), ("no_track", None))

    def test_extreme_finite_rates_and_exact_end(self):
        tiny = m.read_segment(self.root, "fixture.mp4", 0, 1, 5e-324, 128, ["frames"])
        self.assertEqual(len(images(tiny)), 1)
        huge = summary(m.read_segment(self.root, "fixture.mp4", 0, 0.1, 1e308, 128, ["frames"]))
        self.assertEqual(len(huge["frames"]), 3)
        self.assertEqual(huge["next_sample_index"], 10 ** 307)
        self.assertEqual(huge["missing_frames"][-1]["sample_end_index"], 10 ** 307)
        edges = summary(m.read_segment(self.root, "fixture.mp4", 0.1, 0.4, 10, 128, ["frames"]))
        self.assertEqual([f["requested_seconds"] for f in edges["frames"]], [0.1, 0.2, 0.3])
        after = summary(m.read_segment(self.root, "fixture.mp4", 0.12500001, 0.2, 1, 128, ["frames"]))
        self.assertEqual(after["frames"][0]["timestamp_seconds"], 1 / 6)

    def test_distinct_stream_ends_and_empty_tail(self):
        meta = m.probe(self.root, "tail.mov")[1]
        self.assertEqual((meta["duration_seconds"], meta["video_start_seconds"],
                          meta["video_duration_seconds"], meta["video_end_seconds"]), (34, 0.5, 2.25, 2.75))
        content = m.read_segment(self.root, "tail.mov", 1.625, 6.625)
        s = summary(content)
        self.assertEqual([f["timestamp_seconds"] for f in s["frames"]], [1.75])
        tail = s["missing_frames"][0]
        self.assertEqual((tail["sample_index"], tail["sample_end_index"]), (1, 5))
        self.assertEqual(tail["reason"], "no_later_frame")
        self.assertEqual((s["audio_status"], len(pcm(content))), ("complete", 5 * 32000))
        with mock.patch.object(media, "frame_at", side_effect=AssertionError("outside stream")):
            before = summary(m.read_segment(self.root, "tail.mov", 0, 0.5, 4, 128, ["frames"]))
            self.assertEqual(before["missing_frames"][0]["reason"], "before_video_start")
            after = summary(m.read_segment(self.root, "tail.mov", 2.75, 34, 40, 128, ["frames"]))
            self.assertEqual(after["missing_frames"][0]["reason"], "video_ended")
            self.assertEqual(after["missing_frames"][0]["sample_end_index"], 1250)

    def test_nonzero_origin_and_shorter_audio(self):
        meta = m.probe(self.root, "offset.mov")[1]
        self.assertEqual((meta["source_start_seconds"], meta["video_start_seconds"],
                          meta["audio_start_seconds"], meta["audio_end_seconds"]), (5, 0, 0.5, 2))
        result = m.read_segment(self.root, "offset.mov", 0, 3.5)
        s = summary(result)
        self.assertEqual([f["timestamp_seconds"] for f in s["frames"]], [0, 1, 2, 3])
        self.assertEqual([f["pts"] * Fraction(f["time_base"]) for f in s["frames"]], [5, 6, 7, 8])
        self.assertEqual(s["audio_status"], "stream_end")
        self.assertEqual((s["audio"]["start_sample"], s["audio"]["end_sample"]), (8000, 32000))
        self.assertEqual(len(pcm(result)), 24000 * 2)
        empty = summary(m.read_segment(self.root, "offset.mov", 2.5, 3, modalities=["audio"]))
        self.assertEqual((empty["audio_status"], empty["audio"]), ("outside_stream", None))

    def test_audio_pages_equal_continuous_pcm(self):
        for name, start, end in (("tail.mov", 0.12345, 33.0312), ("fixture.mp4", 0.11111, 8.991)):
            with self.subTest(name=name):
                args = (name, start, end, 1, 128, ["audio"])
                whole = m.read_segment(self.root, *args, page_bytes=2 * 1024 * 1024)
                pages = list(self.pages(*args, page_bytes=121003))
                self.assertGreater(len(pages), 1)
                pos = math.ceil(Fraction(str(start)) * 16000)
                last = math.ceil(Fraction(str(end)) * 16000)
                sequential = command([*FFMPEG, "-i", str(self.root / name), "-map", "0:a:0",
                                      "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"])
                reference = sequential[2 * pos:2 * last]
                for i, page in enumerate(pages):
                    s = summary(page)
                    self.assertEqual(s["audio_status"], "complete" if i == len(pages)-1 else "partial")
                    audio = s["audio"]
                    self.assertEqual(audio["start_sample"], pos)
                    self.assertEqual(audio["sample_count"], len(pcm(page)) // 2)
                    pos += audio["sample_count"]
                    self.assertEqual(audio["end_sample"], pos)
                self.assertEqual(pos, last)
                joined = b"".join(pcm(p) for p in pages)
                self.assertEqual(len(joined), len(reference))
                self.assertTrue(joined == pcm(whole), "PCM changed at a page boundary")
                self.assertTrue(joined == reference, "PCM differs from continuous FFmpeg output")

    def test_mixed_page_budget_and_progress(self):
        args = ("fixture.mp4", 0, 1.25, 9, 320, ["frames", "audio"])
        whole = m.read_segment(self.root, *args)
        pages = list(self.pages(*args, page_bytes=8192))
        self.assertEqual(summary(pages[0])["audio_status"], "pending")
        self.assertTrue(any(summary(p)["audio_status"] == "partial" for p in pages))
        self.assertEqual([f for p in pages for f in summary(p)["frames"]], summary(whole)["frames"])
        self.assertEqual([im for p in pages for im in images(p)], images(whole))
        self.assertTrue(b"".join(pcm(p) for p in pages) == pcm(whole))
        with self.assertRaisesRegex(media.MediaError, "page_bytes"):
            m.read_segment(self.root, *args, page_bytes=512)
        with self.assertRaisesRegex(media.MediaError, "page_bytes"):
            m.read_segment(self.root, "fixture.mp4", 0, 1, modalities=["audio"], page_bytes=512)

    def test_cursor_binding_and_tampering(self):
        sample = self.root / "change.mp4"
        sample.write_bytes(self.fixture.read_bytes())
        args = dict(source=sample.name, start_seconds=0, end_seconds=3, fps=4, width=320,
                    modalities=["frames"], page_bytes=4096)
        first = summary(m.read_segment(self.root, **args))
        cursor = first["next_cursor"]
        self.assertTrue(cursor)
        for token in ("", "!", " " + cursor, cursor + "=", cursor[:-1],
                      ("A" if cursor[0] != "A" else "B") + cursor[1:]):
            with self.subTest(token=token[:2]), self.assertRaisesRegex(ValueError, "cursor"):
                m.read_segment(self.root, **args, cursor=token)
        for key, value in (("source", "fixture.mp4"), ("start_seconds", 0.1), ("end_seconds", 4),
                           ("fps", 5), ("width", 400), ("modalities", ["frames", "audio"])):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "cursor"):
                m.read_segment(self.root, **(args | {key: value}), cursor=cursor)
        more = summary(m.read_segment(self.root, **(args | {"page_bytes": 9000}), cursor=cursor))
        self.assertEqual(more["frames"][0]["sample_index"], first["next_sample_index"])
        stat = sample.stat()
        os.utime(sample, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        with mock.patch.object(media, "inspect", side_effect=AssertionError("replaced source")):
            with self.assertRaisesRegex(ValueError, "cursor"):
                m.read_segment(self.root, **args, cursor=cursor)

    def test_source_change_during_read(self):
        path = self.root / "during.mp4"
        path.write_bytes(self.fixture.read_bytes())
        original = media.frame_at

        def change(*args):
            value = original(*args)
            stat = path.stat()
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
            return value

        with mock.patch.object(media, "frame_at", change), self.assertRaisesRegex(ValueError, "changed"):
            m.read_segment(self.root, path.name, 0, 1, modalities=["frames"])

    def test_invalid_arguments(self):
        args = dict(source="fixture.mp4", start_seconds=0, end_seconds=1)
        for key, values in {
            "start_seconds": [-1, 1, True, "0", float("nan")],
            "end_seconds": [0, -1, float("inf"), 10**400],
            "fps": [0, -1, float("nan"), float("inf"), -float("inf"), False, "1", None],
            "width": [True, 1, 961, 480.0],
            "modalities": ["audio", [], ["text"], ["frames", "frames"]],
            "page_bytes": [False, 0, -2, 2.5, m.MAX_PAGE_BYTES + 1],
            "page_seconds": [True, 0, float("inf"), m.MAX_PAGE_SECONDS + 1],
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    m.read_segment(self.root, **(args | {key: value}))

    def test_real_corruption_preserves_completed_frames(self):
        invalid = self.root / "invalid.mp4"
        invalid.write_bytes(b"invalid media")
        with self.assertRaisesRegex(media.MediaError, "ffprobe failed"):
            m.probe(self.root, invalid.name)
        result = m.read_segment(self.root, "damaged.mp4", 0, 6, width=128)
        s = summary(result)
        self.assertEqual((s["status"], s["stop_reason"]), ("partial", "error"))
        self.assertIn("ffmpeg failed (exit", s["error"])
        self.assertTrue(images(result))
        self.assertEqual(len(images(result)), s["next_sample_index"])
        self.assertFalse(s["missing_frames"])
        with self.assertRaisesRegex(media.MediaError, "ffmpeg failed"):
            m.read_segment(self.root, "damaged.mp4", 0, 6, width=128, cursor=s["next_cursor"])

    def test_nonzero_exit_is_never_eof(self):
        for code in (-22, 4294967274, 1):
            failed = subprocess.CompletedProcess([], code, b"", b"frame= 0\nOutput file is empty")
            with mock.patch.object(subprocess, "run", return_value=failed):
                with self.assertRaisesRegex(media.MediaError, f"exit {code}"):
                    media.run(["ffmpeg"])

    def test_command_timeout_and_zero_progress(self):
        with mock.patch.object(media, "TIMEOUT", 0.05), self.assertRaisesRegex(media.MediaError, "timed out"):
            media.run([sys.executable, "-B", "-c", "import time; time.sleep(5)"])
        with self.assertRaisesRegex(media.PageTimeout, "page_seconds"):
            m.read_segment(self.root, "fixture.mp4", 0, 1, page_seconds=1e-12)

    def test_time_budget_resumes_before_unread_target(self):
        frame_at = media.frame_at

        def expired(src, target, width, deadline):
            return frame_at(src, target, width, deadline if not target else time.monotonic() - 1)

        with mock.patch.object(media, "frame_at", expired):
            first = summary(m.read_segment(self.root, "fixture.mp4", 0, 2, modalities=["frames"]))
        self.assertEqual((first["next_sample_index"], first["stop_reason"]), (1, "time_budget"))
        rest = m.read_segment(self.root, "fixture.mp4", 0, 2, modalities=["frames"],
                              cursor=first["next_cursor"])
        self.assertEqual(summary(rest)["frames"][0]["sample_index"], 1)
        self.assertIsNone(summary(rest)["next_cursor"])

    def test_time_budget_keeps_completed_audio_block(self):
        decode = media.audio_block

        def expired(src, first, stop, deadline):
            return decode(src, first, stop, deadline if first == 0 else time.monotonic() - 1)

        args = (self.root, "fixture.mp4", 0, 9)
        with mock.patch.object(media, "audio_block", expired):
            first = m.read_segment(*args, modalities=["audio"])
        s = summary(first)
        self.assertEqual((s["stop_reason"], s["audio_status"]), ("time_budget", "partial"))
        self.assertEqual(s["audio"]["end_sample"], media.BLOCK_SAMPLES)
        rest = m.read_segment(*args, modalities=["audio"], cursor=s["next_cursor"])
        self.assertEqual(summary(rest)["audio"]["start_sample"], media.BLOCK_SAMPLES)
        self.assertEqual(summary(rest)["audio_status"], "complete")
        self.assertTrue(pcm(first) + pcm(rest) == pcm(m.read_segment(*args, modalities=["audio"])))

    def test_stdio_missing_root_and_protocol_errors(self):
        args = {"source": "fixture.mp4"}
        query = request("get_metadata", args)
        rows = exchange([query, "{", [], {"id": 2, "method": "unknown"},
                         {"id": 3, "method": "tools/call", "params": []}, {"id": 4, "method": "ping"}])
        self.assertTrue(rows[0]["result"]["isError"])
        self.assertIn("LOCAL_VIDEO_ROOT", rows[0]["result"]["content"][0]["text"])
        self.assertEqual([row["error"]["code"] for row in rows[1:5]], [-32700, -32600, -32601, -32602])
        self.assertEqual(rows[-1]["result"], {})
        rows = exchange([query, request("get_metadata", {"source": "missing.mp4"}, 2),
                         request("get_metadata", args | {"root": ".."}, 3)], root=self.root)
        self.assertFalse(rows[0]["result"]["isError"])
        self.assertTrue(rows[1]["result"]["isError"])
        self.assertTrue(rows[2]["result"]["isError"])
        self.assertNotIn(str(self.root), str(rows))

    def test_plugin_manifests(self):
        portable = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        overlay = json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
        schemas = "https://agent-plugins.org/schemas/1.0.0/"
        self.assertEqual(portable.pop("$schema"), schemas + "plugin.schema.json")
        self.assertEqual(overlay.pop("skills"), "./skills/")
        self.assertEqual(overlay.pop("mcpServers"), "./.mcp.json")
        self.assertEqual(overlay, portable)
        self.assertEqual((portable["name"], portable["version"]), (m.NAME, m.VERSION))
        self.assertEqual(portable["license"], "MIT")
        market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["name"], "clipscope")
        self.assertEqual(len(market["plugins"]), 1)
        entry = market["plugins"][0]
        self.assertEqual(entry["name"], m.NAME)
        self.assertEqual(entry["source"], {"source": "local", "path": "./"})
        skill = (ROOT / "skills/local-video/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: local-video\n", skill)
        self.assertIn("get_metadata", skill)
        self.assertIn("read_segment", skill)
        servers = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(servers.pop("$schema"), schemas + "mcp.schema.json")
        self.assertEqual(servers["mcpServers"]["local_video"].pop("type"), "stdio")
        self.assertEqual(servers, json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8")))
        self.assertEqual(servers, {"mcpServers": {"local_video": {
            "command": "python", "args": ["-B", "${PLUGIN_ROOT}/video_mcp.py"], "cwd": "${PLUGIN_ROOT}"}}})

    def test_plugin_stdio_commands(self):
        args = {"source": "fixture.mp4", "start_seconds": 1, "end_seconds": 2}
        for manifest in ("mcp.json", ".mcp.json"):
            with self.subTest(manifest=manifest):
                cfg = json.loads((ROOT / manifest).read_text(encoding="utf-8"))["mcpServers"]["local_video"]
                server = [cfg["command"], *(x.replace("${PLUGIN_ROOT}", str(ROOT)) for x in cfg["args"])]
                cwd = cfg["cwd"].replace("${PLUGIN_ROOT}", str(ROOT))
                query = request("read_segment", args)
                missing = exchange([query], server=server, cwd=cwd)[0]["result"]
                self.assertTrue(missing["isError"])
                self.assertIn("LOCAL_VIDEO_ROOT", missing["content"][0]["text"])
                result = exchange([query], server=server, cwd=cwd, root=self.root)[0]["result"]
                self.assertFalse(result["isError"])
                self.assertEqual(len(images(result["content"])), 1)
                self.assertEqual(len(pcm(result["content"])), 32000)

    def test_stdio_cursor_roundtrip(self):
        args = {"source": "fixture.mp4", "start_seconds": 0, "end_seconds": 1, "fps": 4,
                "width": 320, "modalities": ["frames"], "page_bytes": 3000}
        with subprocess.Popen([*SERVER, "--root", str(self.root)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
            try:
                proc.stdin.write(json.dumps(request("read_segment", args)) + "\n")
                proc.stdin.flush()
                first = json.loads(proc.stdout.readline())["result"]
                self.assertFalse(first["isError"])
                page = summary(first["content"])
                self.assertTrue(page["next_cursor"])
                args.update(cursor=page["next_cursor"], page_bytes=32000)
                data, _ = proc.communicate(json.dumps(request("read_segment", args, 2)) + "\n", timeout=15)
            finally:
                if proc.poll() is None:
                    proc.kill()
        response = json.loads(data)["result"]
        self.assertFalse(response["isError"])
        rest = summary(response["content"])
        self.assertEqual(rest["frames"][0]["sample_index"], page["next_sample_index"])
        self.assertIsNone(rest["next_cursor"])

    def test_metadata_cannot_spoof_filter_logs(self):
        title = (
            "sample\n"
            "[Parsed_showinfo_1 @ 0x1] [info] n:   0 pts:  12288 pts_time:1\n"
            "[Parsed_showinfo_1 @ 0x1] [info] config in time_base: 1/999999\r"
            "[Parsed_ashowinfo_2 @ 0x2] [info] n:0 pts:0 nb_samples:123"
        )
        comment = (
            "[Parsed_showinfo_1 @ 0x1] [info] config in time_base: 1/12288\r\n"
            "[Parsed_ashowinfo_2 @ 0x2] [info] n:0 pts:0 pts_time:0 nb_samples:555\n"
            "[warning] Output file is empty\n"
            "[info] frame= 0"
        )
        for name, codec in (("metadata.mp4", "aac"), ("metadata.mkv", "pcm_s16le")):
            with self.subTest(name=name):
                path = self.root / name
                generate(path, ["color=c=red:s=96x64:r=24:d=2",
                                "sine=frequency=440:sample_rate=48000:duration=2"], [
                    "-metadata", f"title={title}", "-metadata", f"comment={comment}",
                    "-c:a", codec])
                src = media.inspect(path)
                deadline = time.monotonic() + 30
                frame = media.frame_at(src, Fraction(0), 128, deadline)
                self.assertIsNotNone(frame)
                self.assertEqual(frame[0], 0)
                self.assertTrue(frame[1].startswith(b"\xff\xd8"))
                self.assertIsNone(media.frame_at(src, Fraction(5), 128, deadline))
                raw, deviations = media.audio_block(src, 0, 16000, deadline)
                self.assertEqual(len(raw), 32000)
                self.assertEqual(deviations, [])
                result = m.read_segment(self.root, name, 0, 2, 1, 128, ["frames", "audio"])
                s = summary(result)
                self.assertEqual([f["timestamp_seconds"] for f in s["frames"]], [0, 1])
                self.assertFalse(s["missing_frames"])
                self.assertEqual(len(images(result)), 2)
                self.assertEqual(s["audio_status"], "complete")
                self.assertEqual(len(pcm(result)), 2 * 32000)

    def test_filter_log_parser_edge_cases(self):
        src = media.Source(
            self.fixture, Fraction(-1), Fraction(4),
            media.Track(0, Fraction(1, 24), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 16000), Fraction(0), Fraction(4)),
            96, 64, 24.0,
        )
        deadline = time.monotonic() + 30

        # CRLF, Windows-style hex pointer without 0x, multi-digit filter index, negative PTS
        crlf_stderr = (
            b"[info]     title           : [Parsed_showinfo_12 @ 000001A2B3C4D5E6] [info] n:0 pts:999 \r\n"
            b"                    : [Parsed_showinfo_12 @ 000001A2B3C4D5E6] [info] config in time_base: 1/999\r\n"
            b"[Parsed_showinfo_12 @ 000001A2B3C4D5E6] [info] config in time_base: 1/24, frame_rate: 24/1\r\n"
            b"[Parsed_showinfo_12 @ 000001A2B3C4D5E6] [info] n:   0 pts:    -24 pts_time:-1 fmt:yuv420p\r\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\xff\xd8", crlf_stderr)):
            self.assertEqual(media.frame_at(src, Fraction(0), 96, deadline), (-24, b"\xff\xd8"))

        # Mismatched showinfo instance between config in time_base and n:0 must be rejected
        mismatched = (
            b"[Parsed_showinfo_1 @ 0x1] [info] config in time_base: 1/24, frame_rate: 24/1\n"
            b"[Parsed_showinfo_1 @ 0x2] [info] n:   0 pts:    -24 pts_time:-1 fmt:yuv420p\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\xff\xd8", mismatched)):
            with self.assertRaisesRegex(media.MediaError, "Cannot verify decoded frame"):
                media.frame_at(src, Fraction(0), 96, deadline)

        # Empty-output log variations under level+info (FFmpeg 5 and 6+, CRLF and LF)
        for empty_stderr in (
            b"[out#0/image2pipe @ 0x1] [warning] Output file is empty, nothing was encoded\r\n",
            b"[warning] Output file is empty, nothing was encoded\n",
            b"[info] frame=    0 fps=0.0 q=0.0 Lsize=0kB\n",
        ):
            with self.subTest(empty_stderr=empty_stderr):
                with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"", empty_stderr)):
                    self.assertIsNone(media.frame_at(src, Fraction(0), 96, deadline))

        # Indented metadata cannot spoof empty-output detection
        spoofed_empty = (
            b"[info]     title           : Output file is empty\n"
            b"                    : [info] frame= 0\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"", spoofed_empty)):
            with self.assertRaisesRegex(media.MediaError, "Cannot verify decoded frame"):
                media.frame_at(src, Fraction(0), 96, deadline)

        # ashowinfo: CRLF, Windows pointer, negative PTS, indented/cross-line lookalikes ignored
        audio_stderr = (
            b"[info]     title           : [Parsed_ashowinfo_2 @ 0x1] [info] n:0 pts:-160 nb_samples:999\r\n"
            b"                    : [Parsed_ashowinfo_2 @ 0x1] [info] n:1 pts:0 nb_samples:999\r\n"
            b"[Parsed_ashowinfo_12 @ 000001A2B3C4D5E6] [info] n:0 pts:-160 fmt:s16\r\n"
            b"nb_samples:999\r\n"
            b"[Parsed_ashowinfo_12 @ 000001A2B3C4D5E6] [info] n:0 pts:-160 pts_time:-0.01 fmt:s16 nb_samples:160\r\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 320, audio_stderr)):
            self.assertEqual(media.audio_block(src, -160, 0, deadline), (b"\x00" * 320, []))

    def test_webm_mkv_start_and_mid_audio_with_pagination(self):
        cases = (
            "webm_vp9_opus.webm",
            "webm_vp8_vorbis.webm",
            "mkv_h264_opus.mkv",
            "mkv_h264_aac.mkv",
            "mkv_h264_vorbis.mkv",
        )
        for name in cases:
            for start, end in ((0, 2), (2.5, 4.5)):
                with self.subTest(name=name, window=(start, end)):
                    args = (name, start, end, 1, 128, ["audio"])
                    whole = m.read_segment(self.root, *args)
                    sw = summary(whole)
                    self.assertEqual(sw["status"], "complete")
                    self.assertEqual(sw["audio_status"], "complete")
                    audio = sw["audio"]
                    self.assertEqual(audio["sample_rate"], 16000)
                    self.assertIsInstance(audio["pts_irregular"], bool)
                    if start > 0:
                        self.assertFalse(audio["pts_irregular"])
                        self.assertEqual(audio["sample_count"], 32000)
                    else:
                        self.assertGreater(audio["sample_count"], 31000)
                        self.assertLessEqual(audio["sample_count"], 32000)
                    self.assertEqual(len(pcm(whole)), audio["sample_count"] * 2)
                    self.assertGreaterEqual(audio["start_sample"], 0)
                    self.assertEqual(audio["end_sample"] - audio["start_sample"], audio["sample_count"])

                    pages = list(self.pages(*args, page_bytes=16000))
                    self.assertGreater(len(pages), 1)
                    pos = audio["start_sample"]
                    for i, page in enumerate(pages):
                        sp = summary(page)
                        self.assertEqual(sp["audio_status"], "complete" if i == len(pages) - 1 else "partial")
                        pa = sp["audio"]
                        self.assertEqual(pa["start_sample"], pos)
                        self.assertEqual(pa["sample_count"], len(pcm(page)) // 2)
                        pos += pa["sample_count"]
                        self.assertEqual(pa["end_sample"], pos)
                    self.assertEqual(pos, audio["end_sample"])
                    self.assertEqual(b"".join(pcm(p) for p in pages), pcm(whole))
                    self.assertEqual(any(summary(p)["audio"]["pts_irregular"] for p in pages),
                                     audio["pts_irregular"])

    def test_webm_overview_zero_second_first_frame(self):
        meta = m.probe(self.root, "overview.webm")[1]
        self.assertLessEqual(meta["source_start_seconds"], 0)
        self.assertGreaterEqual(meta["video_start_seconds"], 0)
        result = m.read_segment(self.root, "overview.webm", 0, 30, fps=0.04, width=128, modalities=["frames"])
        s = summary(result)
        self.assertEqual(s["status"], "complete")
        self.assertFalse(s["missing_frames"])
        self.assertEqual([f["sample_index"] for f in s["frames"]], [0, 1])
        self.assertEqual(s["frames"][0]["pts"], 0)
        self.assertAlmostEqual(s["frames"][0]["timestamp_seconds"], meta["video_start_seconds"], places=4)
        self.assertAlmostEqual(s["frames"][1]["timestamp_seconds"], 25 + meta["video_start_seconds"], places=2)
        self.assertEqual(len(images(result)), 2)

        # Truly delayed video stream with negative origin must still report before_video_start
        delayed = media.Source(
            self.root / "overview.webm", Fraction(-7, 1000), Fraction(30),
            media.Track(0, Fraction(1, 1000), Fraction(507, 1000), Fraction(29)),
            None, 96, 64, 1.0,
        )
        with mock.patch.object(media, "inspect", return_value=delayed), \
                mock.patch.object(media, "frame_at", side_effect=AssertionError("outside stream")):
            before = summary(m.read_segment(self.root, "overview.webm", 0, 0.5, 4, 128, ["frames"]))
            self.assertEqual(before["missing_frames"][0]["reason"], "before_video_start")

    def test_mp4_no_editlist_pts_gap_and_cross_page_irregularity(self):
        args = ("no_editlist.mp4", 0, 3, 1, 128, ["audio"])
        whole = m.read_segment(self.root, *args)
        sw = summary(whole)
        self.assertEqual((sw["status"], sw["audio_status"]), ("complete", "complete"))
        self.assertEqual(sw["audio"]["sample_count"], 48000)
        self.assertEqual((sw["audio"]["start_sample"], sw["audio"]["end_sample"]), (0, 48000))
        self.assertTrue(sw["audio"]["pts_irregular"])
        self.assertEqual(len(pcm(whole)), 96000)

        # Full 3s pagination with moderate page_bytes matches single-page PCM byte-for-byte
        pages = list(self.pages(*args, page_bytes=24000))
        self.assertGreater(len(pages), 1)
        pos = 0
        for i, page in enumerate(pages):
            sp = summary(page)
            self.assertEqual(sp["audio_status"], "complete" if i == len(pages) - 1 else "partial")
            pa = sp["audio"]
            self.assertEqual(pa["start_sample"], pos)
            self.assertEqual(pa["sample_count"], len(pcm(page)) // 2)
            pos += pa["sample_count"]
            self.assertEqual(pa["end_sample"], pos)
        self.assertEqual(pos, 48000)
        self.assertEqual(b"".join(pcm(p) for p in pages), pcm(whole))

        # Fine pagination across the first-frame PTS gap propagates pts_irregular to every intersecting page
        short_args = ("no_editlist.mp4", 0, 0.2, 1, 128, ["audio"])
        short_whole = m.read_segment(self.root, *short_args)
        short_pages = list(self.pages(*short_args, page_bytes=2000))
        self.assertGreater(len(short_pages), 5)
        self.assertEqual(b"".join(pcm(p) for p in short_pages), pcm(short_whole))
        irregular_pages = [summary(p)["audio"]["pts_irregular"] for p in short_pages]
        self.assertGreater(sum(irregular_pages), 1, "gap should span multiple small pages")
        self.assertFalse(irregular_pages[0], "page entirely before the gap should not be irregular")
        self.assertFalse(irregular_pages[-1], "page entirely after the gap should not be irregular")

        # Mid-file window without gap remains regular
        mid = summary(m.read_segment(self.root, "no_editlist.mp4", 1, 3, modalities=["audio"]))
        self.assertEqual(mid["audio"]["sample_count"], 32000)
        self.assertFalse(mid["audio"]["pts_irregular"])

    def test_audio_internal_gaps_and_stream_end(self):
        inputs = ["color=s=64x64:r=1:d=28", "sine=frequency=1000:sample_rate=16000:duration=28"]
        # aselect drops whole 1024-sample frames according to their start PTS.
        cases = [
            ("continuous", "anull", None),
            ("short", "aselect='not(between(t,6,10))'", (94 * 1024, 157 * 1024)),
            ("long", "aselect='not(between(t,4,20))'", (63 * 1024, 313 * 1024)),
            ("eof", "atrim=end=6", None),
        ]
        reference = command([*FFMPEG, "-f", "lavfi", "-i", inputs[1], "-f", "s16le", "pipe:1"])
        for name, af, gap in cases:
            path = self.root / f"{name}.mkv"
            generate(path, inputs, ["-af", af, "-c:a", "pcm_s16le"])
            expected = bytearray(reference)
            if gap:
                left, right = gap
                expected[2 * left:2 * right] = bytes(2 * (right - left))
            if name == "eof":
                del expected[2 * 96000:]
            for start, end in [(0, 28), (7, 14), (8, 16), (0, 7)]:
                for budget in (8 * 1024 * 1024, 200000):
                    with self.subTest(name=name, start=start, end=end, budget=budget):
                        pages = list(self.pages(path.name, start, end, modalities=["audio"],
                                                page_bytes=budget))
                        data = b"".join(map(pcm, pages))
                        self.assertTrue(data == expected[start * 32000:end * 32000])
                        status = "stream_end" if name == "eof" else "complete"
                        self.assertEqual(summary(pages[-1])["audio_status"], status)
                        for page in pages:
                            audio = summary(page)["audio"]
                            if audio:
                                intersects = bool(gap and audio["start_sample"] < right
                                                  and audio["end_sample"] > left)
                                self.assertEqual(audio["pts_irregular"], intersects)

    def test_audio_block_eof_and_negative_validation(self):
        deadline = time.monotonic() + 30
        fine_src = media.Source(
            self.fixture, Fraction(0), Fraction(4),
            media.Track(0, Fraction(1, 24), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 48000), Fraction(0), Fraction(4)),
            96, 64, 24.0,
        )
        coarse_src = media.Source(
            self.fixture, Fraction(0), Fraction(4),
            media.Track(0, Fraction(1, 1000), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 1000), Fraction(0), Fraction(4)),
            96, 64, 24.0,
        )

        # Empty output -> (b"", []) and read_segment reports stream_end with audio=None
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")):
            self.assertEqual(media.audio_block(fine_src, 0, 16000, deadline), (b"", []))
        with mock.patch.object(media, "audio_block", return_value=(b"", [])):
            eof = summary(m.read_segment(self.root, "fixture.mp4", 0, 1, modalities=["audio"]))
            self.assertEqual((eof["audio_status"], eof["audio"]), ("stream_end", None))

        # Early stream end does NOT pad past last decoded frame
        early_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:100\n"
        empty = subprocess.CompletedProcess([], 0, b"", b"")
        early = subprocess.CompletedProcess([], 0, b"\x01\x02" * 100, early_stderr)
        with mock.patch.object(media, "run", side_effect=[early, empty]):
            raw, gaps = media.audio_block(fine_src, 0, 1000, deadline)
            self.assertEqual((len(raw), gaps), (200, []))

        # Negative PTS jump on fine timebase (pts < cursor) must raise MediaError
        neg_jump = (
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:100\n"
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:1 pts:98 nb_samples:100\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 400, neg_jump)):
            with self.assertRaisesRegex(media.MediaError, "Inconsistent decoded audio sample count"):
                media.audio_block(fine_src, 0, 1000, deadline)

        # Backward PTS jump (pts < prev_pts) must raise MediaError even on coarse timebase
        backward_pts = (
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:100 nb_samples:100\n"
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:1 pts:95 nb_samples:100\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 400, backward_pts)):
            with self.assertRaisesRegex(media.MediaError, "Inconsistent decoded audio sample count"):
                media.audio_block(coarse_src, 100, 1000, deadline)

        # Overlap exceeding 1 coarse timebase tick (>16 samples for 1/1000s) must raise MediaError
        large_overlap = (
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:100\n"
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:1 pts:80 nb_samples:100\n"
        )
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 400, large_overlap)):
            with self.assertRaisesRegex(media.MediaError, "Inconsistent decoded audio sample count"):
                media.audio_block(coarse_src, 0, 1000, deadline)

        # Decoded stdout byte length mismatch vs ashowinfo sample count must raise MediaError
        mismatch_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:100\n"
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 198, mismatch_stderr)):
            with self.assertRaisesRegex(media.MediaError, "Inconsistent decoded audio sample count"):
                media.audio_block(fine_src, 0, 1000, deadline)

        # Frame extending past stop must raise MediaError
        overshoot_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:1001\n"
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 2002, overshoot_stderr)):
            with self.assertRaisesRegex(media.MediaError, "Inconsistent decoded audio sample count"):
                media.audio_block(fine_src, 0, 1000, deadline)

        # A late seek result alone cannot prove a gap.
        late = subprocess.CompletedProcess([], 0, b"\x01\x02" * 100,
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:48050 nb_samples:100\n")
        full = subprocess.CompletedProcess([], 0, b"\x01\x02" * 150,
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:48000 nb_samples:150\n")
        for retry, gaps in [(late, [(48000, 48050)]), (full, [])]:
            with mock.patch.object(media, "run", side_effect=[late, retry]) as run:
                raw, actual = media.audio_block(fine_src, 48000, 48150, deadline)
                self.assertEqual((raw, actual), (retry.stdout.rjust(300, b"\0"), gaps))
                self.assertIn("-ss", run.call_args_list[0].args[0])
                self.assertNotIn("-ss", run.call_args_list[1].args[0])

        # Positive container origin: pad a leading gap and reject pre-first stamps.
        pos_origin_src = media.Source(
            self.fixture, Fraction(9997, 1000), Fraction(4),
            media.Track(0, Fraction(1, 1000), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 1000), Fraction(0), Fraction(4)),
            96, 64, 24.0,
        )
        pos_gap_pcm = b"\x05\x00" * 176
        pos_gap_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:160000 nb_samples:176\n"
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, pos_gap_pcm, pos_gap_stderr)):
            raw, gaps = media.audio_block(pos_origin_src, 159952, 160176, deadline)
            self.assertEqual(gaps, [(159952, 160000)])
            self.assertEqual(raw, b"\x00\x00" * 48 + pos_gap_pcm)
        pos_before_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:159900 nb_samples:100\n"
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, b"\x00" * 200, pos_before_stderr)):
            with self.assertRaisesRegex(media.MediaError, "Audio does not start on the requested sample boundary"):
                media.audio_block(pos_origin_src, 159952, 160176, deadline)

        # Late-start audio track: leading gap at track_start is padded
        late_audio_src = media.Source(
            self.fixture, Fraction(0), Fraction(4),
            media.Track(0, Fraction(1, 1000), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 1000), Fraction(1497, 1000), Fraction(2503, 1000)),
            96, 64, 24.0,
        )
        late_gap_pcm = b"\x06\x00" * 176
        late_gap_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:24000 nb_samples:176\n"
        with mock.patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, late_gap_pcm, late_gap_stderr)):
            raw, gaps = media.audio_block(late_audio_src, 23952, 24176, deadline)
            self.assertEqual(gaps, [(23952, 24000)])
            self.assertEqual(raw, b"\x00\x00" * 48 + late_gap_pcm)

        # FFmpeg failure raises MediaError
        failed = subprocess.CompletedProcess([], 1, b"", b"error")
        with mock.patch.object(subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(media.MediaError, "ffmpeg failed"):
                media.audio_block(fine_src, 0, 1000, deadline)

    def test_ffmpeg6_quirks_and_edge_cases_deterministic(self):
        deadline = time.monotonic() + 30

        # 1. Negative container origin (-7ms, video.start=+7ms):
        #    - _frame exempts target=0 and calls frame_at instead of returning before_video_start
        #    - _audio_window clamps negative first sample (-112) to 0 while preserving no_samples
        neg_origin_src = media.Source(
            self.fixture, Fraction(-7, 1000), Fraction(30),
            media.Track(0, Fraction(1, 1000), Fraction(7, 1000), Fraction(30)),
            media.Track(1, Fraction(1, 1000), Fraction(0), Fraction(30)),
            96, 64, 1.0,
        )
        self.assertEqual(m._audio_window(neg_origin_src, Fraction(0), Fraction(2)), (0, 31888, "complete"))
        self.assertEqual(m._audio_window(neg_origin_src, Fraction(0), Fraction(5, 1000)), (0, 0, "no_samples"))
        fake_frames = [(0, b"\xff\xd8\xff\xd9"), (25000, b"\xff\xd8\xff\xd9")]
        with mock.patch.object(media, "inspect", return_value=neg_origin_src), \
                mock.patch.object(media, "frame_at", side_effect=fake_frames) as mock_frame_at:
            res = m.read_segment(self.root, "fixture.mp4", 0, 30, fps=0.04, width=128, modalities=["frames"])
            s = summary(res)
            self.assertEqual(s["status"], "complete")
            self.assertFalse(s["missing_frames"])
            self.assertEqual([f["sample_index"] for f in s["frames"]], [0, 1])
            self.assertEqual(s["frames"][0]["pts"], 0)
            self.assertAlmostEqual(s["frames"][0]["timestamp_seconds"], 0.007, places=4)
            self.assertAlmostEqual(s["frames"][1]["timestamp_seconds"], 25.007, places=4)
            self.assertEqual(mock_frame_at.call_args_list[0].args[1], Fraction(0))
        with mock.patch.object(media, "inspect", return_value=neg_origin_src), \
                mock.patch.object(media, "audio_block", return_value=(b"\x01\x00" * 31888, [])) as mock_ab:
            res = m.read_segment(self.root, "fixture.mp4", 0, 2, modalities=["audio"])
            sa = summary(res)["audio"]
            self.assertEqual(mock_ab.call_args.args[1:3], (0, 31888))
            self.assertEqual((sa["start_sample"], sa["end_sample"], sa["sample_count"]), (112, 32000, 31888))
            self.assertFalse(sa["pts_irregular"])

        # 2. Truly delayed video streams (origin=0, video.start=0.5 and origin<0, video.start>-origin):
        #    must return before_video_start without calling frame_at
        for origin, vstart in ((Fraction(0), Fraction(1, 2)), (Fraction(-7, 1000), Fraction(507, 1000)),
                               (Fraction(-7, 1000), Fraction(8, 1000))):
            with self.subTest(origin=origin, video_start=vstart):
                delayed = media.Source(
                    self.fixture, origin, Fraction(10),
                    media.Track(0, Fraction(1, 1000), vstart, Fraction(9)),
                    None, 96, 64, 1.0,
                )
                with mock.patch.object(media, "inspect", return_value=delayed), \
                        mock.patch.object(media, "frame_at", side_effect=AssertionError("must not decode")):
                    before = summary(m.read_segment(self.root, "fixture.mp4", 0, float(vstart), 4, 128, ["frames"]))
                    self.assertEqual(before["missing_frames"][0]["reason"], "before_video_start")
                    self.assertFalse(before["frames"])

        # 3. Leading start-of-file pre-roll gap (first=0, first decoded frame pts=48):
        #    pads 48 leading silence samples, records (0, 48), and sets pts_irregular=True
        fine_src = media.Source(
            self.fixture, Fraction(0), Fraction(4),
            media.Track(0, Fraction(1, 24), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 48000), Fraction(0), Fraction(4)),
            96, 64, 24.0,
        )
        preroll_pcm = b"\x01\x02" * 152
        preroll_stderr = b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:48 nb_samples:152\n"
        with mock.patch.object(media, "run",
                               return_value=subprocess.CompletedProcess([], 0, preroll_pcm, preroll_stderr)):
            raw, gaps = media.audio_block(fine_src, 0, 200, deadline)
            self.assertEqual(gaps, [(0, 48)])
            self.assertEqual(raw, b"\x00\x00" * 48 + preroll_pcm)
        with mock.patch.object(media, "inspect", return_value=fine_src), \
                mock.patch.object(media, "run",
                                  return_value=subprocess.CompletedProcess([], 0, preroll_pcm, preroll_stderr)):
            res = m.read_segment(self.root, "fixture.mp4", 0, 200 / 16000, modalities=["audio"])
            sa = summary(res)["audio"]
            self.assertTrue(sa["pts_irregular"])
            self.assertEqual(sa["sample_count"], 200)
            self.assertEqual(pcm(res), b"\x00\x00" * 48 + preroll_pcm)

        # 4. Positive PTS gap with cross-page pts_irregular propagation:
        #    pages overlapping (600, 1600) report True; non-overlapping pages report False
        gap_pcm = b"\x03\x00" * 600 + b"\x04\x00" * 1600
        gap_stderr = (
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:600\n"
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:1 pts:1600 nb_samples:1600\n"
        )
        expected_gap_pcm = b"\x03\x00" * 600 + b"\x00\x00" * 1000 + b"\x04\x00" * 1600
        with mock.patch.object(media, "inspect", return_value=fine_src), \
                mock.patch.object(media, "run",
                                  return_value=subprocess.CompletedProcess([], 0, gap_pcm, gap_stderr)):
            raw, gaps = media.audio_block(fine_src, 0, 3200, deadline)
            self.assertEqual(gaps, [(600, 1600)])
            self.assertEqual(raw, expected_gap_pcm)
            whole = m.read_segment(self.root, "fixture.mp4", 0, 0.2, modalities=["audio"])
            self.assertTrue(summary(whole)["audio"]["pts_irregular"])
            self.assertEqual(pcm(whole), expected_gap_pcm)
            pages = list(self.pages("fixture.mp4", 0, 0.2, 1, 128, ["audio"], page_bytes=2000))
            self.assertGreater(len(pages), 5)
            self.assertEqual(b"".join(pcm(p) for p in pages), expected_gap_pcm)
            irregular_flags = []
            for p in pages:
                pa = summary(p)["audio"]
                overlaps = 600 < pa["end_sample"] and 1600 > pa["start_sample"]
                self.assertEqual(pa["pts_irregular"], overlaps)
                irregular_flags.append(pa["pts_irregular"])
            self.assertGreater(sum(irregular_flags), 1)
            self.assertFalse(irregular_flags[0])
            self.assertFalse(irregular_flags[-1])

        # 5. Coarse container timebase (1/1000) quantization micro-overlap (3-sample overlap):
        #    trims overlapping prefix samples, records (327, 330), and sets pts_irregular=True
        coarse_src = media.Source(
            self.fixture, Fraction(0), Fraction(4),
            media.Track(0, Fraction(1, 1000), Fraction(0), Fraction(4)),
            media.Track(1, Fraction(1, 1000), Fraction(0), Fraction(4)),
            96, 64, 24.0,
        )
        overlap_pcm = b"\x01\x00" * 330 + b"\xff\x7f" * 3 + b"\x02\x00" * 339
        overlap_stderr = (
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 nb_samples:330\n"
            b"[Parsed_ashowinfo_1 @ 0x1] [info] n:1 pts:327 nb_samples:342\n"
        )
        expected_overlap_pcm = b"\x01\x00" * 330 + b"\x02\x00" * 339
        with mock.patch.object(media, "run",
                               return_value=subprocess.CompletedProcess([], 0, overlap_pcm, overlap_stderr)):
            raw, gaps = media.audio_block(coarse_src, 0, 669, deadline)
            self.assertEqual(gaps, [(327, 330)])
            self.assertEqual(raw, expected_overlap_pcm)
        with mock.patch.object(media, "inspect", return_value=coarse_src), \
                mock.patch.object(media, "run",
                                  return_value=subprocess.CompletedProcess([], 0, overlap_pcm, overlap_stderr)):
            res = m.read_segment(self.root, "fixture.mp4", 0, 669 / 16000, modalities=["audio"])
            sa = summary(res)["audio"]
            self.assertTrue(sa["pts_irregular"])
            self.assertEqual(sa["sample_count"], 669)
            self.assertEqual(pcm(res), expected_overlap_pcm)

        # 6. Positive container origin (including audio.start=None) and late-start audio track
        #    leading pre-roll gaps: pads silence, records discontinuities, and sets pts_irregular=True
        for label, origin, audio_start, start_s, end_s, first_pts, expected_status in (
            ("pos_origin", Fraction(9997, 1000), Fraction(0), 0, 224 / 16000, 160000, "complete"),
            ("pos_origin_no_audio_start", Fraction(9997, 1000), None, 0, 224 / 16000, 160000, "complete"),
            ("late_audio_start", Fraction(0), Fraction(1497, 1000), 0, 1.511, 24000, "late_start"),
        ):
            with self.subTest(case=label):
                src_case = media.Source(
                    self.fixture, origin, Fraction(4),
                    media.Track(0, Fraction(1, 1000), Fraction(0), Fraction(4)),
                    media.Track(1, Fraction(1, 1000), audio_start, Fraction(4)),
                    96, 64, 24.0,
                )
                payload = b"\x07\x00" * 176
                stderr = f"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:{first_pts} nb_samples:176\n".encode()
                with mock.patch.object(media, "inspect", return_value=src_case), \
                        mock.patch.object(media, "run",
                                          return_value=subprocess.CompletedProcess([], 0, payload, stderr)):
                    res = m.read_segment(self.root, "fixture.mp4", start_s, end_s, modalities=["audio"])
                    s = summary(res)
                    self.assertEqual(s["status"], "complete")
                    self.assertEqual(s["audio_status"], expected_status)
                    sa = s["audio"]
                    self.assertTrue(sa["pts_irregular"])
                    self.assertEqual(sa["sample_count"], 224)
                    self.assertEqual(pcm(res), b"\x00\x00" * 48 + payload)

    def test_rotated_video_metadata_and_frames(self):
        base = self.root / "rotate_base.mp4"
        generate(base, ["color=c=red:s=640x360:r=24:d=2"])
        expected_keys = set(m.probe(self.root, "fixture.mp4")[1].keys())

        cases = (
            ("non_rotated.mp4", None, 640, 360, False),
            ("rot_90.mp4", "90", 360, 640, True),
            ("rot_270.mp4", "270", 360, 640, True),
            ("rot_neg90.mp4", "-90", 360, 640, True),
            ("rot_180.mp4", "180", 640, 360, False),
        )
        for name, angle, exp_w, exp_h, portrait in cases:
            with self.subTest(name=name, angle=angle):
                sample = self.root / name
                if angle is None:
                    sample.write_bytes(base.read_bytes())
                else:
                    command([*FFMPEG, "-display_rotation:v:0", angle, "-i", str(base),
                             "-c", "copy", str(sample)])
                _, meta = m.probe(self.root, name)
                self.assertEqual(set(meta.keys()), expected_keys)
                self.assertEqual((meta["width"], meta["height"]), (exp_w, exp_h))
                if portrait:
                    self.assertGreater(meta["height"], meta["width"])
                else:
                    self.assertGreater(meta["width"], meta["height"])

                seg = m.read_segment(self.root, name, 0, 1, fps=1, width=320, modalities=["frames"])
                imgs = images(seg)
                self.assertEqual(len(imgs), 1)
                jw, jh = jpeg_dimensions(imgs[0])
                self.assertEqual(jw, 320)
                if portrait:
                    self.assertGreater(jh, jw)
                else:
                    self.assertGreater(jw, jh)
                self.assertAlmostEqual(jw / jh, meta["width"] / meta["height"], delta=0.02)

    def test_rotation_metadata_parsing_edge_cases(self):
        def probe_with(stream_extra):
            payload = {
                "format": {"duration": "2.0", "start_time": "0.0"},
                "streams": [{
                    "index": 0, "codec_type": "video", "width": 640, "height": 360,
                    "avg_frame_rate": "24/1", "time_base": "1/12288",
                    "start_time": "0.0", "start_pts": 0, "duration": "2.0", "duration_ts": 24576,
                    **stream_extra,
                }],
            }
            proc = subprocess.CompletedProcess([], 0, json.dumps(payload).encode(), b"")
            with mock.patch.object(media, "run", return_value=proc):
                return media.inspect(self.fixture)

        # Legacy tags.rotate fallback when side_data_list is absent or has no rotation
        for extra, expected in (
            ({"tags": {"rotate": "90"}}, (360, 640)),
            ({"tags": {"rotate": "270"}}, (360, 640)),
            ({"tags": {"rotate": "-90"}}, (360, 640)),
            ({"tags": {"rotate": "-270"}}, (360, 640)),
            ({"tags": {"rotate": "180"}}, (640, 360)),
            ({"tags": {"rotate": "-180"}}, (640, 360)),
            ({"tags": {"rotate": "0"}}, (640, 360)),
            ({"side_data_list": [{"side_data_type": "Mastering display metadata"}],
              "tags": {"rotate": "90"}}, (360, 640)),
            # side_data_list takes precedence over tags.rotate
            ({"side_data_list": [{"rotation": 0}], "tags": {"rotate": "90"}}, (640, 360)),
            ({"side_data_list": [{"rotation": -90}], "tags": {"rotate": "180"}}, (360, 640)),
            # Numeric and string representations in side_data_list
            ({"side_data_list": [{"rotation": 90}]}, (360, 640)),
            ({"side_data_list": [{"rotation": -270.0}]}, (360, 640)),
            ({"side_data_list": [{"rotation": "90"}]}, (360, 640)),
            ({"side_data_list": [{"rotation": "-90.0"}]}, (360, 640)),
            ({"side_data_list": [{"rotation": 180}]}, (640, 360)),
            ({"side_data_list": [{"rotation": -180}]}, (640, 360)),
            # Missing, invalid, non-numeric, or non-90-multiple values safely fall back to raw dimensions
            ({}, (640, 360)),
            ({"side_data_list": []}, (640, 360)),
            ({"side_data_list": [{"rotation": "not-a-number"}]}, (640, 360)),
            ({"side_data_list": [{"rotation": ""}]}, (640, 360)),
            ({"side_data_list": [{"rotation": None}]}, (640, 360)),
            ({"side_data_list": [{"rotation": True}]}, (640, 360)),
            ({"side_data_list": [{"rotation": "NaN"}]}, (640, 360)),
            ({"side_data_list": [{"rotation": "inf"}]}, (640, 360)),
            ({"side_data_list": [{"rotation": 45}]}, (640, 360)),
            ({"side_data_list": [{"rotation": 90.5}]}, (640, 360)),
            ({"tags": {"rotate": "invalid"}}, (640, 360)),
            ({"tags": {"rotate": "45"}}, (640, 360)),
        ):
            with self.subTest(extra=extra):
                src = probe_with(extra)
                self.assertEqual((src.width, src.height), expected)

    @staticmethod
    def _jpeg_dimensions(data):
        assert data.startswith(b"\xff\xd8")
        pos = 2
        while pos < len(data):
            while pos < len(data) and data[pos] == 0xFF:
                pos += 1
            marker = data[pos]
            pos += 1
            if marker in (0xD9, 0xDA):
                break
            if marker == 0x01 or 0xD0 <= marker <= 0xD7:
                continue
            seg_len = (data[pos] << 8) | data[pos + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                height = (data[pos + 3] << 8) | data[pos + 4]
                width = (data[pos + 5] << 8) | data[pos + 6]
                return width, height
            pos += seg_len
        raise AssertionError("No SOF marker found in JPEG")

    def test_streaming_vfr_dense_parity_with_frame_at(self):
        vfr_offset = self.root / "vfr_offset.mov"
        generate(vfr_offset, ["color=orange:s=160x120:r=10:d=2.5"], [
            "-vf", "select='eq(n,0)+eq(n,1)+eq(n,4)+eq(n,9)+eq(n,14)+eq(n,18)+eq(n,22)',setpts=PTS+3.5/TB",
            "-fps_mode", "passthrough", "-bf", "0", "-g", "4"])

        for name, start, end, fps in (
            ("vfr.mp4", 0, 1.9, 4),
            ("vfr.mp4", 0, 1.9, 20),
            ("vfr_offset.mov", 0, 2.2, 3),
            ("vfr_offset.mov", 0, 2.2, 10),
        ):
            with self.subTest(name=name, fps=fps):
                with mock.patch.object(media, "frame_at", side_effect=AssertionError("expected streaming")):
                    stream_res = m.read_segment(self.root, name, start, end, fps=fps, width=128,
                                                modalities=["frames"])
                with mock.patch.object(m, "DENSE_MIN_TARGETS", 10**9), \
                        mock.patch.object(media, "stream_frames", side_effect=AssertionError("expected frame_at")):
                    single_res = m.read_segment(self.root, name, start, end, fps=fps, width=128,
                                                modalities=["frames"])

                s_stream = summary(stream_res)
                s_single = summary(single_res)
                self.assertEqual(s_stream["missing_frames"], s_single["missing_frames"])
                self.assertEqual(len(s_stream["frames"]), len(s_single["frames"]))
                for f_st, f_si in zip(s_stream["frames"], s_single["frames"]):
                    for key in ("sample_index", "sample_end_index", "pts", "timestamp_seconds",
                                "requested_seconds", "time_base"):
                        self.assertEqual(f_st[key], f_si[key])
                imgs_stream = images(stream_res)
                imgs_single = images(single_res)
                self.assertEqual(len(imgs_stream), len(imgs_single))
                self.assertEqual([self._jpeg_dimensions(im) for im in imgs_stream],
                                 [self._jpeg_dimensions(im) for im in imgs_single])

    def test_streaming_small_page_bytes_pagination_consistency(self):
        clip = self.root / "dense_gop.mp4"
        generate(clip, ["testsrc2=s=640x360:r=24:d=8"], ["-g", "120", "-bf", "3"])
        args = (clip.name, 1, 7, 2, 480, ["frames"])
        whole = m.read_segment(self.root, *args, page_bytes=2 * 1024 * 1024)
        s_whole = summary(whole)
        self.assertEqual(len(s_whole["frames"]), 12)
        self.assertFalse(s_whole["missing_frames"])

        for budget in (64 * 1024, 128 * 1024):
            with self.subTest(page_bytes=budget):
                pages = list(self.pages(*args, page_bytes=budget))
                self.assertGreater(len(pages), 1)
                stitched_frames = [f for p in pages for f in summary(p)["frames"]]
                stitched_missing = [f for p in pages for f in summary(p)["missing_frames"]]
                stitched_images = [im for p in pages for im in images(p)]
                self.assertEqual(stitched_frames, s_whole["frames"])
                self.assertEqual(stitched_missing, s_whole["missing_frames"])
                self.assertEqual(stitched_images, images(whole))

    def test_adaptive_routing_dense_vs_sparse_and_boundaries(self):
        # Sparse sampling -> frame_at only
        with mock.patch.object(media, "stream_frames", side_effect=AssertionError("must not stream sparse")):
            sparse = summary(m.read_segment(self.root, "sparse.mp4", 0, 76, 0.04, 128, ["frames"]))
            self.assertEqual([f["timestamp_seconds"] for f in sparse["frames"]], [0, 25, 50, 75])

        # Dense sampling -> stream_frames only
        with mock.patch.object(media, "frame_at", side_effect=AssertionError("must stream dense")):
            dense = summary(m.read_segment(self.root, "fixture.mp4", 0, 3, 2, 128, ["frames"]))
            self.assertEqual(len(dense["frames"]), 6)

        # Single remaining target -> frame_at only
        with mock.patch.object(media, "stream_frames", side_effect=AssertionError("single target uses frame_at")):
            single = summary(m.read_segment(self.root, "fixture.mp4", 0, 1, 1, 128, ["frames"]))
            self.assertEqual(len(single["frames"]), 1)

        # Boundary fast-paths -> neither frame_at nor stream_frames
        with mock.patch.object(media, "frame_at", side_effect=AssertionError("outside stream")), \
                mock.patch.object(media, "stream_frames", side_effect=AssertionError("outside stream")):
            before = summary(m.read_segment(self.root, "tail.mov", 0, 0.5, 4, 128, ["frames"]))
            self.assertEqual(before["missing_frames"][0]["reason"], "before_video_start")
            after = summary(m.read_segment(self.root, "tail.mov", 2.75, 34, 40, 128, ["frames"]))
            self.assertEqual(after["missing_frames"][0]["reason"], "video_ended")

    def test_streaming_budget_timeout_cleanup_and_sanitized_errors(self):
        clip = self.root / "cleanup_clip.mp4"
        generate(clip, ["testsrc2=s=640x360:r=24:d=6"], ["-g", "120", "-bf", "3"])

        # 1. byte_budget early stop immediately terminates and reaps ffmpeg
        spawned = []
        real_popen = subprocess.Popen

        def tracking_popen(args, *rest, **kwargs):
            proc = real_popen(args, *rest, **kwargs)
            if args and args[0] == "ffmpeg":
                spawned.append(proc)
            return proc

        with mock.patch.object(subprocess, "Popen", side_effect=tracking_popen):
            first = summary(m.read_segment(self.root, clip.name, 0, 6, 2, 480, ["frames"], page_bytes=64 * 1024))
        self.assertEqual(first["stop_reason"], "byte_budget")
        self.assertGreater(len(first["frames"]), 0)
        self.assertLess(first["next_sample_index"], first["sample_count"])
        self.assertEqual(len(spawned), 1)
        self.assertIsNotNone(spawned[0].poll(), "ffmpeg process must be terminated and reaped on byte_budget stop")

        # 2. PageTimeout mid-stream terminates and reaps the child process promptly
        slow_procs = []

        def slow_popen(args, *rest, **kwargs):
            if not args or args[0] != "ffmpeg":
                return real_popen(args, *rest, **kwargs)
            proc = real_popen(
                [sys.executable, "-B", "-c", "import time; time.sleep(30)"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            slow_procs.append(proc)
            return proc

        with mock.patch.object(subprocess, "Popen", side_effect=slow_popen):
            t0 = time.monotonic()
            with self.assertRaisesRegex(media.PageTimeout, "page_seconds") as ctx:
                m.read_segment(self.root, clip.name, 0, 6, 2, 480, ["frames"], page_seconds=0.3)
            elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 3.0)
        self.assertEqual(len(slow_procs), 1)
        self.assertIsNotNone(slow_procs[0].poll(), "child process must be terminated and reaped on PageTimeout")
        self.assertNotIn(str(self.root), str(ctx.exception))

        # 3. Sanitized error handling: FFmpeg stderr and host paths must never leak
        secret_stderr = f"SECRET_FFMPEG_STDERR {self.root}/cleanup_clip.mp4\n".encode()

        def failing_popen(args, *rest, **kwargs):
            if not args or args[0] != "ffmpeg":
                return real_popen(args, *rest, **kwargs)
            return real_popen(
                [sys.executable, "-B", "-c",
                 f"import sys; sys.stderr.buffer.write({secret_stderr!r}); sys.exit(42)"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )

        with mock.patch.object(subprocess, "Popen", side_effect=failing_popen):
            with self.assertRaisesRegex(media.MediaError, r"ffmpeg failed \(exit 42\)") as ctx:
                m.read_segment(self.root, clip.name, 0, 6, 2, 480, ["frames"])
        err_msg = str(ctx.exception)
        self.assertNotIn("SECRET_FFMPEG_STDERR", err_msg)
        self.assertNotIn(str(self.root), err_msg)

        # 4. Spoofed / mismatched showinfo in stream_frames is rejected
        src = media.Source(
            self.fixture, Fraction(0), Fraction(4),
            media.Track(0, Fraction(1, 24), Fraction(0), Fraction(4)),
            None, 96, 64, 24.0,
        )
        mismatched_stderr = (
            b"[Parsed_showinfo_1 @ 0x1] [info] config in time_base: 1/24, frame_rate: 24/1\n"
            b"[Parsed_showinfo_1 @ 0x2] [info] n:   0 pts:    0 pts_time:0\n"
        )
        valid_jpeg = b"\xff\xd8\xff\xda\x00\x04\x00\x00\x00\x00\xff\xd9"

        def spoofed_popen(*args, **kwargs):
            return real_popen(
                [sys.executable, "-B", "-c",
                 f"import sys; sys.stdout.buffer.write({valid_jpeg!r}); "
                 f"sys.stderr.buffer.write({mismatched_stderr!r})"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )

        with mock.patch.object(subprocess, "Popen", side_effect=spoofed_popen):
            with self.assertRaisesRegex(media.MediaError, "Cannot verify decoded frame"):
                with media.stream_frames(src, Fraction(0), Fraction(3), Fraction(1), 0, 3, 96,
                                         time.monotonic() + 10) as stream:
                    list(stream)

    def test_jpeg_stream_parser_edge_cases(self):
        # JPEG 1 has APP1 containing embedded 0xFF 0xD9 bytes + SOS with byte-stuffed 0xFF 0x00 and RST0 0xFF 0xD0
        app1_payload = b"EXIF\xff\xd9THUMB"
        app1 = b"\xff\xe1" + (len(app1_payload) + 2).to_bytes(2, "big") + app1_payload
        sos = b"\xff\xda\x00\x04\x01\x02"
        scan = b"\x11\x22\xff\x00\x33\xff\xd0\x44\xff\xff"
        jpg1 = b"\xff\xd8" + app1 + sos + scan + b"\xd9"
        jpg2 = b"\xff\xd8\xff\xda\x00\x02\xaa\xbb\xff\xd9"
        combined = jpg1 + jpg2

        # Feed 1 byte at a time
        parser = media._JpegStreamParser()
        out = []
        for i in range(len(combined)):
            out.extend(parser.feed(combined[i:i + 1]))
        parser.finish()
        self.assertEqual(out, [jpg1, jpg2])

        # Truncated JPEG fails on finish()
        trunc = media._JpegStreamParser()
        trunc.feed(jpg1[:-1])
        with self.assertRaises(media.MediaError):
            trunc.finish()

        # Invalid SOI fails immediately
        bad = media._JpegStreamParser()
        with self.assertRaises(media.MediaError):
            bad.feed(b"\x00\x00")

    def test_positive_origin_and_late_start_audio_regression(self):
        # Positive container origin (-output_ts_offset 10) WebM/MKV
        command([*FFMPEG, "-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=4",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
                 "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8",
                 "-c:a", "libvorbis", "-output_ts_offset", "10",
                 str(self.root / "pos_origin_vp8_vorbis.webm")])
        command([*FFMPEG, "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=24:d=4",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
                 "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8",
                 "-c:a", "libopus", "-output_ts_offset", "10",
                 str(self.root / "pos_origin_vp9_opus.webm")])
        generate(self.root / "pos_origin_h264_opus.mkv",
                 ["color=c=green:s=160x120:r=24:d=4",
                  "sine=frequency=440:sample_rate=48000:duration=4"],
                 ["-c:a", "libopus", "-output_ts_offset", "10"])

        # Late-start audio track (-itsoffset 1.5) WebM/MKV/MP4
        command([*FFMPEG, "-f", "lavfi", "-i", "color=c=yellow:s=160x120:r=24:d=4",
                 "-itsoffset", "1.5", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.5",
                 "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8",
                 "-c:a", "libvorbis", str(self.root / "late_audio_vp8_vorbis.webm")])
        command([*FFMPEG, "-f", "lavfi", "-i", "color=c=cyan:s=160x120:r=24:d=4",
                 "-itsoffset", "1.5", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.5",
                 *VIDEO, "-c:a", "libopus", str(self.root / "late_audio_h264_opus.mkv")])
        command([*FFMPEG, "-f", "lavfi", "-i", "color=c=magenta:s=160x120:r=24:d=4",
                 "-itsoffset", "1.5", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.5",
                 *VIDEO, "-c:a", "aac", str(self.root / "late_audio_h264_aac.mp4")])

        cases = (
            ("pos_origin_vp8_vorbis.webm", "positive_origin", "complete"),
            ("pos_origin_vp9_opus.webm", "positive_origin", "complete"),
            ("pos_origin_h264_opus.mkv", "positive_origin", "complete"),
            ("late_audio_vp8_vorbis.webm", "late_audio", "late_start"),
            ("late_audio_h264_opus.mkv", "late_audio", "late_start"),
            ("late_audio_h264_aac.mp4", "late_audio", "late_start"),
        )
        for name, kind, expected_status in cases:
            with self.subTest(name=name, kind=kind):
                _, meta = m.probe(self.root, name)
                if kind == "positive_origin":
                    self.assertGreater(meta["source_start_seconds"], 9.0)
                else:
                    self.assertGreater(meta["audio_start_seconds"], 1.0)

                args = (name, 0, 3, 1, 128, ["audio"])
                whole = m.read_segment(self.root, *args)
                sw = summary(whole)
                self.assertEqual(sw["status"], "complete")
                self.assertEqual(sw["audio_status"], expected_status)
                audio = sw["audio"]
                self.assertIsNotNone(audio)
                self.assertEqual(audio["sample_rate"], 16000)
                self.assertGreater(audio["sample_count"], 20000)
                self.assertEqual(len(pcm(whole)), audio["sample_count"] * 2)
                self.assertEqual(audio["end_sample"] - audio["start_sample"], audio["sample_count"])

                pages = list(self.pages(*args, page_bytes=16000))
                self.assertGreater(len(pages), 1)
                pos = audio["start_sample"]
                for i, page in enumerate(pages):
                    sp = summary(page)
                    self.assertEqual(sp["audio_status"], expected_status if i == len(pages) - 1 else "partial")
                    pa = sp["audio"]
                    self.assertEqual(pa["start_sample"], pos)
                    self.assertEqual(pa["sample_count"], len(pcm(page)) // 2)
                    pos += pa["sample_count"]
                    self.assertEqual(pa["end_sample"], pos)
                self.assertEqual(pos, audio["end_sample"])
                self.assertEqual(b"".join(pcm(p) for p in pages), pcm(whole))
                self.assertEqual(any(summary(p)["audio"]["pts_irregular"] for p in pages),
                                 audio["pts_irregular"])

    def test_incremental_page_bytes_parity_synthetic(self):
        src = media.Source(
            self.fixture, Fraction(0), Fraction(20),
            media.Track(0, Fraction(1, 24), Fraction(0), Fraction(20)),
            None, 160, 120, 24.0,
        )
        jpeg = b"\xff\xd8" + (b"\x11" * 600) + b"\xff\xd9"

        def exact_space(page, audio=None, extra_record_bytes=0):
            # Reference implementation that re-serializes all accumulated records.
            summary_obj = page._summary("byte_budget", audio, include_records=True)
            size = len(m.compact({"content": [m.text(summary_obj)], "isError": False})) + extra_record_bytes
            return page.limit - size - page.block_bytes - 192

        def make_items(count, include_missing=False):
            items = []
            for i in range(count):
                if include_missing and i % 4 in (0, 2):
                    items.append((
                        {"sample_index": i, "sample_end_index": i + 1,
                         "target_seconds": i / 10.0,
                         "reason": "before_video_start" if i == 0 else "outside_window"},
                        None,
                    ))
                else:
                    items.append((
                        {"sample_index": i, "sample_end_index": i + 1,
                         "requested_seconds": i / 10.0, "timestamp_seconds": i / 10.0,
                         "pts": i * 2, "time_base": "1/24", "bytes": len(jpeg)},
                        jpeg,
                    ))
            return items

        def paginate_synthetic(items, limit, use_exact=False):
            pages = []
            index = 0
            count = len(items)
            space_patch = (mock.patch.object(m.Page, "_space", exact_space)
                           if use_exact else contextlib.nullcontext())
            with space_patch, mock.patch.object(m.time, "monotonic", return_value=100.0):
                while index < count:
                    page = m.Page(src, Fraction(0), Fraction(count, 10), Fraction(10), 160,
                                  ["frames"], b"parity-binding", (index, 0), limit, 100.0, 200.0)
                    before_reject = None
                    while index < count:
                        rec, img = items[index]
                        prev_record_bytes = page._record_bytes
                        prev_len = (len(page.frames), len(page.missing))
                        if not page._commit_frame(rec, img):
                            before_reject = (prev_record_bytes, page._record_bytes,
                                             prev_len, (len(page.frames), len(page.missing)))
                            break
                        index = page.index
                    if before_reject is not None:
                        self.assertEqual(before_reject[0], before_reject[1])
                        self.assertEqual(before_reject[2], before_reject[3])
                    # Verify _record_bytes matches exact serialized delta for frames + missing_frames
                    exact_with = len(m.compact({"content": [m.text(page._summary("byte_budget"))],
                                                "isError": False}).encode())
                    exact_without = len(m.compact({
                        "content": [m.text(page._summary("byte_budget", include_records=False))],
                        "isError": False,
                    }).encode())
                    self.assertEqual(page._record_bytes, exact_with - exact_without)

                    s = page._summary("byte_budget")
                    content = [m.text(s), *page.blocks]
                    wire_len = len(m.compact({"content": content, "isError": False}).encode())
                    self.assertLessEqual(wire_len, limit)
                    pages.append((
                        [f["sample_index"] for f in s["frames"]],
                        [f["sample_index"] for f in s["missing_frames"]],
                        s["next_sample_index"],
                        s["next_cursor"],
                        s["status"],
                    ))
                    self.assertGreater(page.index, page.first_index)
            return pages

        # 1. Single-page dense frames: _commit_frame must never re-serialize accumulated records
        dense_items = make_items(120, include_missing=False)
        with mock.patch.object(m.time, "monotonic", return_value=100.0), \
                mock.patch.object(m.Page, "_summary", wraps=m.Page._summary, autospec=True) as spy:
            page = m.Page(src, Fraction(0), Fraction(12), Fraction(10), 160,
                          ["frames"], b"dense-binding", None, m.MAX_PAGE_BYTES, 100.0, 200.0)
            for rec, img in dense_items:
                self.assertTrue(page._commit_frame(rec, img))
            self.assertEqual(spy.call_count, len(dense_items))
            self.assertTrue(all(call.kwargs.get("include_records") is False
                                for call in spy.call_args_list))

        # 2. Multi-page dense frames across tight page_bytes limits (including boundary offsets)
        for limit in (3500, 4200, 4230, 4260, 7500, 20000):
            with self.subTest(kind="dense", limit=limit):
                inc = paginate_synthetic(dense_items, limit, use_exact=False)
                exact = paginate_synthetic(dense_items, limit, use_exact=True)
                self.assertEqual(inc, exact)

        # 3. Mixed frames and missing_frames records across tight and loose limits
        mixed_items = make_items(60, include_missing=True)
        for limit in (2600, 3100, 5000, m.MAX_PAGE_BYTES):
            with self.subTest(kind="mixed", limit=limit):
                inc = paginate_synthetic(mixed_items, limit, use_exact=False)
                exact = paginate_synthetic(mixed_items, limit, use_exact=True)
                self.assertEqual(inc, exact)

    def test_incremental_page_bytes_parity_end_to_end(self):
        def exact_space(page, audio=None, extra_record_bytes=0):
            summary_obj = page._summary("byte_budget", audio, include_records=True)
            size = len(m.compact({"content": [m.text(summary_obj)], "isError": False})) + extra_record_bytes
            return page.limit - size - page.block_bytes - 192

        def collect(args, page_bytes, use_exact=False):
            out = []
            space_patch = (mock.patch.object(m.Page, "_space", exact_space)
                           if use_exact else contextlib.nullcontext())
            with space_patch, mock.patch.object(m.time, "monotonic", return_value=100.0):
                for page in self.pages(*args, page_bytes=page_bytes):
                    s = summary(page)
                    out.append((
                        s["frames"],
                        s["missing_frames"],
                        s["next_sample_index"],
                        s["next_cursor"],
                        s["status"],
                        s["stop_reason"],
                        s["audio"],
                        s["audio_status"],
                    ))
            return out

        cases = (
            ("single_page_dense", ("fixture.mp4", 0, 3, 8, 128, ["frames"]), m.PAGE_BYTES),
            ("multi_page_dense_tight", ("fixture.mp4", 0, 6, 10, 160, ["frames"]), 10000),
            ("mixed_frames_and_missing", ("tail.mov", 0, 4, 4, 96, ["frames"]), 4000),
            ("frames_and_audio_multi", ("fixture.mp4", 0, 3, 6, 128, ["frames", "audio"]), 18000),
            ("frames_and_audio_single", ("fixture.mp4", 0, 2, 4, 128, ["frames", "audio"]), m.PAGE_BYTES),
        )
        for label, args, page_bytes in cases:
            with self.subTest(case=label, page_bytes=page_bytes):
                inc = collect(args, page_bytes, use_exact=False)
                exact = collect(args, page_bytes, use_exact=True)
                self.assertEqual(inc, exact)

    def test_extreme_fps_page_boundary_parity(self):
        # Regression test for PERF-1229-R1: at fps=1e300, sample_end_index and
        # next_cursor grow by hundreds of bytes between frame 1 and frame 2,
        # exceeding any fixed slack constant.
        clip = self.root / "nob_3s_extreme_fps.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=24:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-c:v", "libx264", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(clip),
        ], check=True)

        def exact_space(page, audio=None, extra_record_bytes=0):
            summary_obj = page._summary("byte_budget", audio, include_records=True)
            size = len(m.compact({"content": [m.text(summary_obj)], "isError": False})) + extra_record_bytes
            return page.limit - size - page.block_bytes - 192

        # Compute exact 2-frame wire size so we test both the exact boundary and 12018.
        src = media.inspect(clip, time.monotonic() + 10)
        probe_page = m.Page(src, Fraction(0), Fraction(3), Fraction(10**300), 160,
                            ["frames"], b"probe", None, m.MAX_PAGE_BYTES,
                            time.monotonic(), time.monotonic() + 10)
        self.assertTrue(probe_page._add_frame())
        self.assertTrue(probe_page._add_frame())
        wire_two = len(m.compact({
            "content": [m.text(probe_page._summary("byte_budget")), *probe_page.blocks],
            "isError": False,
        }))

        def read_two_pages(limit, use_exact=False):
            space_patch = (mock.patch.object(m.Page, "_space", exact_space)
                           if use_exact else contextlib.nullcontext())
            with space_patch, mock.patch.object(m.time, "monotonic", return_value=100.0):
                p1 = m.read_segment(self.root, clip.name, 0, 3, fps=1e300, width=160,
                                    modalities=["frames"], page_bytes=limit)
                s1 = summary(p1)
                self.assertLessEqual(len(m.compact({"content": p1, "isError": False})), limit)
                p2 = None
                if s1["next_cursor"]:
                    p2 = m.read_segment(self.root, clip.name, 0, 3, fps=1e300, width=160,
                                        modalities=["frames"], cursor=s1["next_cursor"],
                                        page_bytes=limit)
                    self.assertLessEqual(len(m.compact({"content": p2, "isError": False})), limit)
                return p1, p2

        for limit in (wire_two - 10, wire_two - 100, wire_two - 300, 12018):
            with self.subTest(page_bytes=limit):
                inc_p1, inc_p2 = read_two_pages(limit, use_exact=False)
                ref_p1, ref_p2 = read_two_pages(limit, use_exact=True)
                self.assertEqual(inc_p1, ref_p1)
                self.assertEqual(inc_p2, ref_p2)
                s1 = summary(inc_p1)
                self.assertGreaterEqual(len(s1["frames"]), 1)
                self.assertTrue(s1["next_cursor"])
                if limit < wire_two:
                    self.assertEqual(len(s1["frames"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
