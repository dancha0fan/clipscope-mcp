# ClipScope MCP

A local video preprocessing MCP server. It runs FFmpeg and FFprobe on your machine to extract frames and audio clips before handing them to a model, skipping full-video uploads and remote transcoding.

[简体中文](README.zh-CN.md) · [Download](https://github.com/dancha0fan/clipscope-mcp/releases/latest) · [Tool reference](docs/tools.md) · [MIT](LICENSE)

## Background

When using Codex with GPT-6.3 Astra on a video, the client uploads the entire file to a remote service that splits out images and audio for the model. Large clips take a long time to upload and process.

ClipScope moves that step to your machine using local FFmpeg and FFprobe. The original video stays on disk, and the client only sends the extracted frames or audio segments to the model.

![Comparison: observed remote processing uploads an original video to a remote extractor; ClipScope extracts frames and audio locally before sending selected media to the model.](docs/flow-en.svg)

ClipScope works with any MCP client that can run a local stdio server and pass returned images or audio to a model. Vision-only models can request `frames` without audio; see the [standalone MCP setup](docs/tools.md#standalone-mcp--独立-mcp). So far it has only been tested end to end in Codex, so other clients depend on how they handle media tool results.

## What it does

- Sample sparse frames across a whole clip first, then pull closer frames or audio for specific timestamps.
- Pick your own sampling rate and paginate with a cursor whenever a response hits its size or time limit.
- Keep original frame timestamps and audio ranges, and report end-of-file gaps separately from decode errors.

## Measured timing

Tool preprocessing time on a single 4m 30s sample (excluding model inference):

| Approach | Tool time |
| --- | ---: |
| Remote video workflow (metadata + 3 intervals) | 37.824 s |
| Local prototype (same metadata + 3 intervals) | 2.904 s |
| Current paged version (11 overview frames) | 0.817 s |

Numbers are from one sample file and will vary with codec, hardware, network and requested media. See the [verification notes](verification.md).

## Quick start

Requires Python 3.10+ with FFmpeg and FFprobe on `PATH` (no pip packages needed). Tested on Codex CLI 0.180.0.

1. Clone the repository into a private local folder:

   ~~~sh
   git clone https://github.com/dancha0fan/clipscope-mcp.git
   ~~~

2. In both `clipscope-mcp/mcp.json` and `clipscope-mcp/.mcp.json`, add an `env` block to `mcpServers.local_video` alongside `command` and `args`, pointing to the absolute directory you want the server to read:

   ~~~json
   "env": {
     "LOCAL_VIDEO_ROOT": "<absolute-media-directory>"
   }
   ~~~

   Forward slashes work on Windows. If `LOCAL_VIDEO_ROOT` is unset, the server refuses to read any media. Remove your local path before sharing the config.

   Because Agent Plugins 1.0 `mcp.json` and Codex `.mcp.json` only accept a single static `"command"` token (with no OS-conditional branching) and Agent Plugins 1.0 forbids absolute paths in `mcp.json` (`command` must be a bare executable name on `PATH` or a `./`-relative path), both manifests currently keep `"command": "python"` for Windows compatibility and cannot auto-select `python3` on POSIX hosts. On macOS 12.3+ or Debian/Ubuntu systems where `python` is not on `PATH`, either provide `python` on `PATH` (for example, via `python-is-python3` on Debian/Ubuntu) or manually change `"command"` in both `mcp.json` and `.mcp.json` to the bare command `"python3"` (do **not** use an absolute path in plugin manifests; absolute Python 3.10+ paths only apply to standalone third-party MCP client configs in [docs/tools.md](docs/tools.md#standalone-mcp--独立-mcp)). Before switching to `"python3"`, verify it resolves to a real Python >= 3.10 interpreter (not a macOS Xcode Command Line Tools stub or older version):

   ~~~sh
   command -v python3
   python3 --version
   ~~~

3. From the parent directory of your checkout, register the marketplace and install the plugin:

   ~~~sh
   codex plugin marketplace add ./clipscope-mcp
   codex plugin add clipscope-mcp@clipscope
   ~~~

Open Codex, enable the ClipScope MCP plugin, and try:

> Give me a timeline of demo.mp4. Then tell me what happens and what is said from 20 to 30 seconds.

For other MCP clients or an existing marketplace, see [setup and tool reference](docs/tools.md).

## Privacy and verification

ClipScope keeps the raw video file on your machine, though your MCP client still sends tool arguments, metadata and extracted frames or audio to the remote model. Treat it as local preprocessing rather than fully offline inference.

The repo includes 41 offline regression tests and has been verified in Codex with isolated marketplace and ZIP installs. Details (including historical v0.2.0 verification records and v0.3.0 pre-release candidate runs) are in [verification.md](verification.md).

Licensed under [MIT](LICENSE).
