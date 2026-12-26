# ClipScope MCP

**把视频预处理从服务器搬回本机。**

[English](README.md) · [下载](https://github.com/dancha0fan/clipscope-mcp/releases/latest) · [工具参考](docs/tools.md) · [MIT](LICENSE)

## 为什么需要 ClipScope？

在我们实测的 Codex GPT-6.3 Astra 视频工作流中，原视频需要先上传到远端处理服务，抽出画面和音频后再交给模型。该流程并不是让模型直接接收原始视频。

ClipScope 用本机 FFmpeg 和 FFprobe 替代这个预处理环节。原片保留在你的电脑里，客户端只需把提取的画面和音频交给模型，从而省去完整视频的上传和远端预处理等待。它不会给模型增加原生视频理解能力。

![流程对比：原流程上传完整视频到远端处理；ClipScope 在本地提取画面和音频，再交给模型。](docs/flow-zh.svg)

### 不止 GPT-6.3 Astra

ClipScope 是与模型无关的 MCP 服务，并非 GPT-6.3 Astra 专用的视频解码器。其他模型也可以通过支持本地 stdio MCP 服务、且能将返回的图片或音频交给模型的客户端使用。只支持图片的模型可以单独请求 `frames`，不必读取音频。见[独立 MCP 配置](docs/tools.md#standalone-mcp--独立-mcp)。

目前已实测的是 Codex；其他客户端和模型能否完整使用，取决于其媒体支持情况，尚未逐一实测。

## 能做什么？

- **先看全片，再看细节。** 稀疏抽帧了解整体内容，再精确查看某个时间段的画面或音频。
- **按需分页。** 自选采样频率，达到单页大小或时间预算时，用游标继续读取，不固定全片总帧数。
- **保留真实时间。** 返回源视频帧时间戳、音频样本区间，区分片尾缺帧与解码故障。

### 实测

| 同一个 4 分 30 秒视频 | 工具耗时 |
| --- | ---: |
| 远端视频流程：元数据 + 三个片段 | 37.824 秒 |
| 本地原型：同样的元数据 + 三个片段 | 2.904 秒 |
| 当前分页版：11 张全片概览图 | 0.817 秒 |

这是单个样本的工具耗时，不是模型端到端响应耗时。早期原型的全片概览失败，当前版本已修复该用例。实际速度取决于视频、硬件、网络和请求内容。[详细验证记录](verification.md)

## 快速使用

**依赖：** Python 3.10+；FFmpeg 与 FFprobe 可在 PATH 中找到；无需 pip 依赖。已实测 Codex CLI 0.180.0。

1. 克隆仓库到本地的私有目录。

   ~~~sh
   git clone https://github.com/dancha0fan/clipscope-mcp.git
   ~~~

2. 在 `clipscope-mcp/mcp.json` 与 `clipscope-mcp/.mcp.json` 中，给现有的 `mcpServers.local_video` 对象增加下面的 `env` 字段，与 `command` 和 `args` 同级。将占位符改为你允许读取视频的绝对目录，注意不要公开含个人路径的配置副本。

   ~~~json
   "env": {
     "LOCAL_VIDEO_ROOT": "<absolute-media-directory>"
   }
   ~~~

   Windows 路径可用正斜杠；未指定目录就不会读取媒体。

3. 在克隆目录的上一级注册市场并安装。

   ~~~sh
   codex plugin marketplace add ./clipscope-mcp
   codex plugin add clipscope-mcp@clipscope
   ~~~

打开 Codex，选择 ClipScope MCP 插件，即可尝试：

> 先给我看看 demo.mp4 的全片时间线，再告诉我第 20 到 30 秒发生了什么、说了什么。

其他 MCP 客户端、详细参数及分页用法请看[配置与工具参考](docs/tools.md)。

## 隐私与验证

ClipScope 服务本身不上传原始视频。MCP 客户端仍可能将工具参数、元数据、提取出的画面和音频发送给远端模型。本地预处理不等同于完全离线推理。

26 项离线回归测试全部通过；真实 Codex 验收确认图片、音频与两页连续读取可用，最终公开插件市场和 ZIP 也通过隔离安装验证。[测试证据](verification.md) · [工具参考](docs/tools.md)

许可证：[MIT](LICENSE)。
