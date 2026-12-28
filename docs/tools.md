# Setup and tool reference / 配置与工具参考

[English README](../README.md) · [中文首页](../README.zh-CN.md) · [Verification](../verification.md)

## Standalone MCP / 独立 MCP

Use Python 3.10+ and a recent FFmpeg build. Put `python` (or `python3` on macOS 12.3+ and Debian/Ubuntu), `ffmpeg` and `ffprobe` on the server's `PATH`. The tests also require lavfi, libx264 and AAC encoding.

Before running with `python3` on macOS or Linux, verify that `python3` resolves to a real interpreter (not a macOS Xcode Command Line Tools stub) with version >= 3.10:

```sh
command -v python3
python3 --version
```

From the package root, start the stdio server with an explicitly selected media directory:

```sh
# Windows (or systems with python on PATH)
python -B video_mcp.py --root "<media-directory>"

# macOS 12.3+ and Debian/Ubuntu (where only python3 is on PATH)
python3 -B video_mcp.py --root "<media-directory>"
```

The server expects newline-delimited JSON-RPC on stdin. For third-party standalone MCP client configurations (outside Agent Plugins 1.0 `mcp.json` / Codex `.mcp.json`), you may configure `python`, `python3`, or an absolute Python 3.10+ interpreter path when supported by that host, along with the absolute script path; on macOS, do not blindly point to `/usr/bin/python3` without checking `python3 --version` because it may be an Xcode Command Line Tools stub or older than Python 3.10 (for example 3.9.6). `LOCAL_VIDEO_ROOT` can also be set in the server process environment. An explicit `--root` takes priority. No root means media calls return a configuration error.

在项目根目录运行上述命令，通过标准输入接收 JSON-RPC。在 macOS 或 Linux 上使用 `python3` 前，请先运行 `command -v python3` 与 `python3 --version`，确认指向真实解释器（而非 macOS Xcode Command Line Tools 占位程序）且版本 `>= 3.10`。对于第三方独立 MCP 客户端配置（非 Agent Plugins 1.0 的 `mcp.json` / Codex 的 `.mcp.json`），在宿主支持的情况下可填写 `python`、`python3` 或本机 Python 3.10+ 解释器的绝对路径（并配脚本绝对路径与明确的媒体目录）；在 macOS 上不要盲目填写 `/usr/bin/python3`，它可能是 Xcode Command Line Tools 占位程序或低于 3.10 的版本（例如 3.9.6）。未设置根目录时不读取媒体。

## Codex installation alternatives / Codex 安装方式

The recommended desktop configuration is the private local checkout in the README. The Git marketplace route is also available when the server environment is configured separately:

```sh
codex plugin marketplace add dancha0fan/clipscope-mcp
codex plugin add clipscope-mcp@clipscope
```

This installs the plugin but does not grant media access. Choose either the local or the Git route, not both. The portable Agent Plugins 1.0 entry points are `plugin.json` and `mcp.json`; the Codex overlay uses `.codex-plugin/plugin.json` and `.mcp.json`. Because both schemas only accept a single static `"command"` token with no OS-conditional branching—and Agent Plugins 1.0 restricts `mcp.json` `"command"` to a bare executable name on `PATH` or a `./`-relative path (absolute paths are not valid)—both manifests currently keep `"command": "python"` (starting `python -B ${PLUGIN_ROOT}/video_mcp.py`) for Windows compatibility and expose `skills/local-video/SKILL.md`. On macOS 12.3+ or Debian/Ubuntu systems without `python` on `PATH`, plugin launch will fail with `ENOENT` unless you manually set `"command"` in both `mcp.json` and `.mcp.json` to the bare command `"python3"` (after confirming with `command -v python3` and `python3 --version` that it resolves to a real Python >= 3.10 interpreter, not a macOS Xcode stub), or provide `python` (>= 3.10) on `PATH` (for example via `python-is-python3` on Debian/Ubuntu). Do not put absolute interpreter paths in `mcp.json` or `.mcp.json`. Keep hidden files when copying. See the [Codex plugin guide](https://developers.openai.com/plugins/build/plugins).

推荐按首页配置本地副本。由于 `mcp.json` 与 `.mcp.json` 仅支持单一静态 `"command"` 字段（无按系统分支或命令回退能力），且 Agent Plugins 1.0 规定 `mcp.json` 中的 `"command"` 只能是 `PATH` 中的裸命令名或 `./` 相对路径（不允许绝对路径），两个清单目前保留 `"command": "python"` 以兼容 Windows；在 macOS 12.3+ 及未安装 `python-is-python3` 的 Debian/Ubuntu 上，直接启动插件会因找不到 `python` 而报 `ENOENT`，需手动将 `mcp.json` 与 `.mcp.json` 中的 `"command"` 改为裸命令名 `"python3"`（先用 `command -v python3` 和 `python3 --version` 确认指向真实 Python >= 3.10 解释器而非 macOS Xcode 占位程序），或在 `PATH` 中提供可用的 `python`（>= 3.10，例如在 Debian/Ubuntu 上安装 `python-is-python3`）；不要在 `mcp.json` 或 `.mcp.json` 中填写绝对路径。如果已为服务进程单独设置媒体目录，也可直接从 GitHub 市场安装，但该命令本身不会授权读取文件。两种安装方式选一种即可。

## Tools / 工具

Use a relative filename such as `demo.mp4`. Local MP4, M4V, MOV, MKV, WebM and AVI containers are accepted when the installed codecs can decode them. URLs, UNC paths and files resolving outside the root are rejected.<br>
优先用相对文件名。支持以上容器，解码能力取决于本机 FFmpeg。拒绝网址、UNC 路径和解析后越界的文件。

The following are tool arguments for a 270-second example. Read metadata first and use the actual duration.<br>
下面以 270 秒视频为例，展示工具参数。先用 `get_metadata` 确定实际时长，再调用 `read_segment`。

```json
{"source":"demo.mp4"}
```

```json
{"source":"demo.mp4","start_seconds":0,"end_seconds":270,"fps":0.04,"modalities":["frames"]}
```

```json
{"source":"demo.mp4","start_seconds":20,"end_seconds":30,"fps":2,"width":480,"modalities":["frames","audio"]}
```

| Parameter / 参数 | Default / 默认 | Meaning / 含义 |
| --- | --- | --- |
| `fps` | 1 | Positive finite targets per second. 正有限采样率，0.04 表示每 25 秒一次。 |
| `width` | 480 | JPEG width, 64–960 px. 截图宽度。 |
| `modalities` | `["frames","audio"]` | Choose one or both. 按需选画面、音频或两者。 |
| `page_bytes` | 655360 | Compact UTF-8 tool result including labels and base64, up to 8 MiB. 包含摘要和媒体，不含 JSON-RPC 外层。 |
| `page_seconds` | 10 | Media work per page, up to 120 s. 单页处理时间，每个外部命令另有 30 秒超时。 |
| `cursor` | omitted / 省略 | Pass the exact previous `next_cursor`. 原样传回上一页的游标。 |

Read the first text block as JSON. While `next_cursor` is non-null, repeat the same query with `cursor` added. Only the two budgets may change. The server keeps no per-query state. Changing the file, query or server process invalidates a cursor. The 640 KiB default is an engineering choice. Client truncation and audio support vary.

首个文本块是 JSON 摘要。有 `next_cursor` 时，把它填入原参数的 `cursor` 继续，只能调整两项预算。服务不保存分页记录。文件、查询条件或服务进程改变后需重新开始。640 KiB 是工程默认值，客户端仍可能截断结果或不支持音频。

- **Frames / 画面** · Times use the container start as zero. For each target in `[start,end)`, pick the first in-window PTS at or after it within the video stream. `sample_index` through `sample_end_index` (exclusive) map to one source frame or one `missing_frames` entry. Identical images at different PTS stay separate.<br>
  以容器起点为零。第 i 个目标为 `start + i / fps`，从 0 编号。读目标时刻及之后的首个窗口内真实帧，返回整数 PTS 和时间基。多个目标命中同一帧时用左闭右开的索引区间表示。流外或尾部无帧会明确记录。
- **Audio / 声音** · Frames go first. Use `["audio"]` to listen immediately. Concatenate decoded PCM samples from each WAV, using `[start_sample,end_sample)` at 16 kHz, mono, signed 16-bit. `pts_irregular` flags timestamp deviations.<br>
  画面优先。音频按实际返回的样本数推进，拼接时取各页 WAV 内的 PCM。`audio_status` 会区分等待读取、部分返回、读完、音轨缺失或提前结束。若时间戳有跳动，样本时长不能证明原音轨无间断。
- **Errors / 错误** · Stop on `error` or `isError`. A partial result keeps the successful blocks. If a page cannot advance, increase its budget or request a smaller width.<br>
  预算耗尽会分页。遇到错误先查看已返回内容，排查后再试。不要反复重试同一个失败游标。

[Verification results](../verification.md) · [MIT License](../LICENSE)
