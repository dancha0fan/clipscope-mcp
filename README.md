# ClipScope MCP

**Bring video preprocessing back to your machine.**

[简体中文](README.zh-CN.md) · [Download](https://github.com/dancha0fan/clipscope-mcp/releases/latest) · [Tool reference](docs/tools.md) · [MIT](LICENSE)

## Why ClipScope?

In the Codex video workflow we observed with GPT-6.3 Astra, a video is first uploaded to a remote processing service, which extracts images and audio for the model. The model does not receive the original video directly through that workflow.

ClipScope replaces that preprocessing step with local FFmpeg and FFprobe calls. Your original video stays on disk; the client gives the model only the extracted frames and audio it needs. That removes the raw-video upload and remote preprocessing wait, without pretending to add native video capabilities to the model.

![Comparison: observed remote processing uploads an original video to a remote extractor; ClipScope extracts frames and audio locally before sending selected media to the model.](docs/flow-en.svg)

### Beyond GPT-6.3 Astra

ClipScope is a model-agnostic MCP server, not a GPT-6.3 Astra-specific video decoder. Other models can use it through MCP clients that support a local stdio server and can deliver the returned images or audio to the model. A vision-only model can request `frames` without audio. See the [standalone MCP setup](docs/tools.md#standalone-mcp--独立-mcp).

Codex is the verified integration so far; compatibility with other clients and models depends on their media support and has not yet been tested.

## What it does

- **Overview first, detail on demand.** Sample the entire video sparsely, then inspect a specific moment with timestamped images or audio.
- **Read in pages.** Request the sampling rate you want; continue with a cursor when a response exceeds its byte or time budget.
- **Keep real timing.** Preserve source frame timestamps and audio sample ranges, and distinguish missing video at the end of a clip from decoding errors.

### Measured results

| Single 4m 30s sample | Tool time |
| --- | ---: |
| Remote video workflow: metadata + three intervals | 37.824 s |
| Local prototype: same metadata + three intervals | 2.904 s |
| Current paged version: 11 overview frames | 0.817 s |

These are measured tool times, not end-to-end model response times. The original prototype failed the full overview; the current version fixed that case. Performance depends on the file, hardware, network and requested media. [Verification details](verification.md)

## Quick start

**Requirements:** Python 3.10+, FFmpeg and FFprobe on PATH; no pip dependencies. Tested with Codex CLI 0.180.0.

1. Clone the repository into a private local directory.

   ~~~sh
   git clone https://github.com/dancha0fan/clipscope-mcp.git
   ~~~

2. In both `clipscope-mcp/mcp.json` and `clipscope-mcp/.mcp.json`, add the following `env` property to the existing `mcpServers.local_video` object, beside `command` and `args`. Replace the placeholder with an absolute directory containing only videos you intend to let the tool read. Keep this configured copy private.

   ~~~json
   "env": {
     "LOCAL_VIDEO_ROOT": "<absolute-media-directory>"
   }
   ~~~

   On Windows, forward slashes in the path work well. No configured directory means no media access.

3. From the parent directory of your checkout, register and install.

   ~~~sh
   codex plugin marketplace add ./clipscope-mcp
   codex plugin add clipscope-mcp@clipscope
   ~~~

In Codex, select the ClipScope MCP plugin and ask:

> Give me a timeline of demo.mp4. Then tell me what happens and what is said from 20 to 30 seconds.

For other MCP clients or an existing marketplace, see [setup and tool reference](docs/tools.md).

## Privacy and validation

ClipScope's server does not upload the original video. Your MCP client may still transmit tool arguments, metadata and extracted frames or audio to a remote model. Local preprocessing is not the same as fully offline inference.

26 offline regression tests passed. A real Codex smoke test confirmed native image and audio delivery and two-page continuation; the final public marketplace and ZIP were also installed in isolated Codex homes. [Test evidence](verification.md) · [Tool reference](docs/tools.md)

Licensed under [MIT](LICENSE).
