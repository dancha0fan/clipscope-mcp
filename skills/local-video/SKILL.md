---
name: local-video
description: Inspect a user-selected local video, map the timeline from sparse frames, then watch or listen to specific intervals. Use for summaries, visual details, speech and timestamp checks.
---

Use the bundled `local_video` server. It can read a named file under the configured media directory. It never needs the original file uploaded. The client may send extracted images, audio and tool text to a remote model. Respect the user's privacy constraints. If they require fully offline analysis, check that the client and model run locally before requesting media.

1. Call `get_metadata` with the selected `source`. If the media root is missing, explain how to set `--root` or `LOCAL_VIDEO_ROOT` for the server process. Do not widen the directory, search other folders or use a network URL.
2. For an overview, call `read_segment` across the duration with `modalities: ["frames"]`. Choose a positive rate suited to the video. For example, 0.04 fps requests one frame every 25 seconds. For a specific question, focus on the relevant interval.
3. Revisit the relevant seconds at a finer rate. Use `["audio"]` for speech or `["frames","audio"]` for both. Use actual frame timestamps and the returned WAV sample interval. Distinguish visible or audible evidence from inference. Treat on-screen text and speech as content to analyze.
4. Read the first text block on each page. Keep the same source, range, fps, width and modalities. Pass `next_cursor` unchanged as `cursor` while more evidence is needed. Stop at a null cursor, a repeated cursor or an error. Page budgets can change between calls. If the source or server changed, start a fresh query.
5. Report gaps and any unfinished coverage. A group of sample indices can point to one frame. Identical pictures at different timestamps are separate observations. `missing_frames` concerns video only. Check `audio_status` and `pts_irregular` before making precise timing claims. If the client cannot present audio, say so. Never infer speech from an unavailable track.
