# ClipScope MCP

**Local video inspection for Codex and other MCP clients. No original video upload required.**

本机抽帧、听音频、按需分页读取，让 Codex 不必先上传完整视频。

Read a local video through two stdio tools. Ask for a sparse overview, then inspect the moments that matter with timestamped JPEGs and mono WAV audio. Python handles local preprocessing. The client and model interpret the results.

通过两个 stdio 工具读本地视频。先稀疏抽帧看全片，再选片段看画面、听声音。Python 在本机预处理，客户端和模型负责理解内容。

**Privacy / 隐私** · The server reads only a named video under a configured directory. It has no upload step. Clients may send tool arguments, metadata, extracted frames and audio to a remote model. For fully offline use, choose a local client and model.<br>
服务只读明确授权目录内指定的视频，不上传原片。客户端可能将工具参数、元数据、截图和音频发送给远端模型。严格离线时需同时使用本地客户端和本地模型。

**What you get / 核心功能**

- A sparse overview with real timestamps, followed by focused frame or audio reads. / 先看全片大纲，再精准看某段画面和声音。
- Continuation by cursor rather than a fixed total frame count. / 按实际返回预算分页，不固定全片总帧数。
- Local FFmpeg preprocessing; no extra Python dependencies. / FFmpeg 本地预处理，无额外 Python 依赖。

**Measured example / 一次实测：** 11 overview frames from a 4 min 30 s video in about 0.82 s of local tool time. 26 offline tests passed, and a real Codex smoke test confirmed native images, audio and paging. Single-sample results, not a general speed guarantee.

## Quick start / 快速使用

Use Python 3.10+ and a recent FFmpeg build. Put `python`, `ffmpeg` and `ffprobe` on the server's PATH. No pip packages are needed. The tests also require lavfi, libx264 and AAC encoding.<br>
需要 Python 3.10 以上版本和近期 FFmpeg。确保服务进程能找到上述三个命令。无需安装 Python 依赖。测试另需 FFmpeg 支持 lavfi、libx264 和 AAC 编码。

Run this command from the package root, replacing the placeholder with one trusted directory. The server waits for newline-delimited JSON-RPC on stdin.<br>
在包根目录执行，把占位符替换为你选定的本地目录。服务会等待标准输入，每行一条 JSON-RPC 消息。

```sh
python -B video_mcp.py --root "<media-directory>"
```

In an MCP client, try “Give me a timeline of demo.mp4. Check what happens and what is said between 20 and 30 seconds.”<br>
在 MCP 客户端里试试「先看 demo.mp4 的全片时间线，再说说第 20 到 30 秒发生了什么、说了什么。」

### Codex plugin / 本地插件

With Codex CLI 0.180.0 (the tested version), two installation paths are available. Prefer **the local checkout below** for desktop users who want to configure a media directory.

```sh
codex plugin marketplace add dancha0fan/clipscope-mcp
codex plugin add clipscope-mcp@clipscope
```

The server intentionally reads no media until a directory is explicitly configured. The GitHub marketplace commands alone do not configure it. For a private local marketplace that permits a custom media directory, clone the repository to a private checkout, set the directory in the two MCP manifests as shown below, and register the checkout path rather than the GitHub repository.

```sh
git clone https://github.com/dancha0fan/clipscope-mcp.git
# Set LOCAL_VIDEO_ROOT in the private copy's two manifests first.
codex plugin marketplace add ./clipscope-mcp
codex plugin add clipscope-mcp@clipscope
```

在 Codex CLI 中可以添加上述 GitHub 插件市场并安装。默认不读取任何文件；若要为本机插件配置媒体目录，先克隆到私有副本，按下方说明修改两个 MCP 清单，再注册该本地副本。首次安装请选择一种方式，不需要两个都装。不要提交含个人路径的清单。

Use the package directory as the plugin root in a [local marketplace](https://developers.openai.com/plugins/build/plugins). Keep the hidden files when copying. The portable Agent Plugins 1.0 entry points are `plugin.json` and `mcp.json`. The Codex fallback uses `.codex-plugin/plugin.json` and `.mcp.json`. Both start `python -B ${PLUGIN_ROOT}/video_mcp.py` and expose `skills/local-video/SKILL.md`.

将整个包目录作为本地插件源，保留隐藏文件。两套清单共用同一个服务和技能。已实际安装并用 Codex 原生工具验证了一个小视频；发布名称另在隔离的 Codex 环境验证了安装。

Set `LOCAL_VIDEO_ROOT` in the **server process** environment. For the tested desktop setup, put this field inside `mcpServers.local_video` in both MCP files of a **private copy** before loading it. Substitute an absolute directory, using forward slashes on Windows. Do not commit the configured copy. An explicit `--root` takes priority. Without a root, media calls return a configuration error.

给**服务进程**设置 `LOCAL_VIDEO_ROOT`。桌面端已实测的配置方式是在**私人副本**的两份 MCP 文件中，给 `mcpServers.local_video` 增加下面的字段再加载。换成实际绝对目录，Windows 路径可用正斜杠。配置后的副本不要提交。`--root` 优先，未配置目录时读取会报错。

```json
{ "env": { "LOCAL_VIDEO_ROOT": "<absolute-media-directory>" } }
```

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

## Verification / 验证

In the source checkout, run `python -B -m unittest -v test_video`. Tests synthesize small fixtures in a temporary directory. See `verification.md` in the source tree for measured results and outstanding client checks.<br>
在源码仓库运行上述命令。测试在临时目录生成短片，全程离线。实测结果与待验项见源码中的 `verification.md`。

A prior prototype comparison timed metadata plus the same three intervals in one long video. The official tool took 37.824 s and the local prototype took 2.904 s. The prototype's full overview failed in that run. This single observation cannot predict general performance.<br>
原型曾在同一部长片上测量元数据加相同三段，官方工具耗时 37.824 秒，本地原型耗时 2.904 秒。那次原型的全片概览失败。仅此一个样本，不能据此推断普遍性能。

License / 许可证 · [MIT](LICENSE).
