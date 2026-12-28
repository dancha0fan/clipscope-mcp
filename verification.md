# ClipScope MCP 0.2.0 verification

Windows, Python 3.11.9, FFmpeg and ffprobe 9.0. Offline checks ran locally without a model; a separate native-client smoke test used a model.

## Offline regression

`python -B -m unittest -v test_video` ran 26 tests in 21.890 s. All passed, with no skips.

- The 9 s fixture at 12 fps returned all 108 target indices in order. The VFR fixture matched independently probed PTS values, including equal pictures at different times.
- Joined 16 kHz PCM matched a continuous decode for fractional windows on 44.1 and 48 kHz sources, including a window longer than 30 s.
- Tests covered separate stream bounds, absent audio, invalid requests, corruption, command timeouts, page deadlines, byte counts, source changes, cursor integrity, scope and stdio.

## Read-only Apollo sample

A 270 s container had 260.010811 s of video and 270 s of audio. The extracted package ran over stdio at width 480. Times measure request write through response read, summed across pages. Server startup and the separate metadata call (0.0513 s) are excluded.

| Window (s) | Request | Budget | Pages | Largest result (B) | JPEGs | Audio samples | Time (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [0, 270) | 0.04 fps, frames | 640 KiB | 1 | 247720 | 11 | — | 0.8167 |
| [0, 270) | 0.04 fps, frames | 128 KiB | 3 | 125097 | 11 | — | 1.0299 |
| [258, 268) | 0.5 fps, both | 640 KiB | 1 | 442845 | 1 | 160000 | 0.2909 |
| [258, 268) | 0.5 fps, both | 128 KiB | 4 | 130888 | 1 | 160000 | 0.6276 |

Both budgets yielded identical target mappings, PTS, JPEGs, missing ranges and concatenated PCM. The tail frame was at 258 s. No frame remained for the targets at 260, 262, 264 or 266 s. The WAV data matched an independent continuous decode of the same 10 s. Some audio timestamps were irregular. Source size and modification time were unchanged. These are single-file observations.

## Package and limits

The nine-file ZIP matched the runtime source files. Both manifest commands ran after local placeholder expansion in a separate directory containing spaces. Each handled a missing root and read a configured clip. The server returned two JPEGs and 24,000 audio samples.

## Native Codex installation and acceptance

Installed the pre-release v0.2.0 under its earlier Local Video MCP name from a dedicated local marketplace using Codex CLI 0.180.0, with a private explicitly configured media directory. The host listed the plugin as installed and enabled. The original package and other plugins were not modified.

A single native Codex desktop turn (GPT-6.3 Astra, persistent) called the installed `local_video` MCP server directly: metadata plus two pages of a 9 s synthetic fixture, range [0, 3), 1 fps, 320 px, 90,000-byte page budget. Tool timings: 62, 311 and 118 ms. The model reported three red frames at 0, 1 and 2 s and an audible steady tone, approximately 440 Hz, with no speech. A separate local-only read of the installed server corroborated 3 JPEG frames, consecutive PCM ranges [0, 32043) and [32043, 48000), 48,000 samples at 16 kHz, and about 439.67 Hz by zero crossings. The final cursor was null and neither page reported an error. This verifies one normal client round trip, not general client media capacity or maximum clip coverage.

Under the final ClipScope MCP name, an isolated Codex home also registered the local marketplace and listed clipscope-mcp@clipscope v0.2.0 as installed and enabled. The tested release source reuses the same runtime implementation.

Page budgets are local settings. The public source is licensed under MIT. The runtime code differs from the tested pre-release only in its reported server name.

---

# ClipScope MCP 0.3.0 pre-release candidate verification (2026-12-29)

Scope: strictly bound to pre-release candidate SHA `d0d78b3d4ed2e80fff0491e7c6a749afdc4f823f` (PR #6 candidate). This is a pre-release candidate SHA, **not** the final combined merge SHA of PR #6 + PR #3 on `main`; the final combined `main` branch is not verified by these runs and requires separate re-verification after merge.

## Offline regression (candidate `d0d78b3d4ed2e80fff0491e7c6a749afdc4f823f`)

- **Windows (Python 3.11.9 / FFmpeg 9.0):** `python -B -m unittest -v test_video` -> `41/41` passed in `51.854s` (exit 0, 0 failures / 0 errors / 0 skips).
- **Ubuntu 24.04.5 (Python 3.12.16 / FFmpeg 6.1.1):** `python3 -B -m unittest -v test_video` -> `41/41` passed in `68.453s` (exit 0, 0 failures / 0 errors / 0 skips).

## Untested / remaining verification

- **macOS:** Not tested.
- **Final combined `main` branch (after merging PR #6 + PR #3):** Not verified here; requires separate re-verification after merge.
