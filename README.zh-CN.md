# ClipScope MCP

本地视频预处理 MCP 服务：用你电脑上的 FFmpeg 抽帧、提音频，再把结果交给模型，省掉整片上传和远端转码等待。

[English](README.md) · [下载](https://github.com/dancha0fan/clipscope-mcp/releases/latest) · [工具参考](docs/tools.md) · [MIT](LICENSE)

## 背景

实测 Codex（GPT-6.3 Astra）处理视频时，客户端会先把整个视频传到远端服务器，拆出画面和音频后再送给模型。文件一大，上传和转码都要等很久。

ClipScope 把这一步搬回本机，直接调用本地的 FFmpeg 和 FFprobe 抽帧、提音频。原视频留在自己电脑上，只把切出来的画面或音频片段交给模型。

![流程对比：原流程上传完整视频到远端处理；ClipScope 在本地提取画面和音频，再交给模型。](docs/flow-zh.svg)

它不绑定 GPT-6.3 Astra。只要客户端支持本地 stdio MCP，且能把工具返回的图片或音频传给模型，都可以直接接进来用；只支持看图的模型单独调 `frames` 就行，不用读音频，配置方法见[独立 MCP 配置](docs/tools.md#standalone-mcp--独立-mcp)。目前只在 Codex 上完整测过，其他客户端能用到什么程度，取决于各自对多媒体返回的支持。

## 功能

- 先稀疏抽帧看全片脉络，需要细节时再按时间段切出对应画面和音频。
- 采样频率自定；单次返回超出大小或时长限制时用游标翻页，不锁死全片帧数。
- 每帧带原视频时间戳，音频带对应时间区间，片尾没帧和解码出错会分开提示。

## 耗时实测

以同一个 4 分 30 秒的视频为例，下面只统计工具预处理耗时（不含模型推理时间）：

| 方案 | 耗时 |
| --- | ---: |
| 远端视频流程（元数据 + 3 个片段） | 37.824 秒 |
| 本地原型（同样的元数据 + 3 个片段） | 2.904 秒 |
| 当前分页版（11 张全片概览图） | 0.817 秒 |

这组数据仅来自单个样本，实际耗时受视频规格、本机硬件和网络影响。详见[验证记录](verification.md)。

## 快速开始

需要 Python 3.10+ 和已在 `PATH` 中的 FFmpeg、FFprobe，无需额外装 pip 包。已在 Codex CLI 0.180.0 上实测通过。

1. 克隆仓库到本地私有目录：

   ~~~sh
   git clone https://github.com/dancha0fan/clipscope-mcp.git
   ~~~

2. 打开 `clipscope-mcp/mcp.json` 和 `clipscope-mcp/.mcp.json`，在 `mcpServers.local_video` 下补上 `env`（与 `command`、`args` 同级），填入允许读取视频的绝对目录：

   ~~~json
   "env": {
     "LOCAL_VIDEO_ROOT": "<absolute-media-directory>"
   }
   ~~~

   Windows 路径可以直接写正斜杠。没配这个变量时，工具会拒绝读取任何媒体文件；分享配置文件前记得去掉本机路径。

   由于 Agent Plugins 1.0 的 `mcp.json` 与 Codex 的 `.mcp.json` 仅支持单一静态 `"command"` 字段（不支持按操作系统分支或命令回退），且 Agent Plugins 1.0 规定 `mcp.json` 中的 `command` 只能是 `PATH` 中的裸命令名或 `./` 相对路径（不允许绝对路径），两个清单目前保留 `"command": "python"` 以兼容 Windows，无法在 POSIX 主机上自动切换为 `python3`。如果你在 macOS 12.3+ 或 Debian/Ubuntu 上，`PATH` 中没有 `python` 命令，请确保 `PATH` 中有可用的 `python`（例如在 Debian/Ubuntu 上安装 `python-is-python3`），或者手动同时把 `mcp.json` 和 `.mcp.json` 里的 `"command"` 改为裸命令名 `"python3"`（不要在插件清单里填绝对路径；绝对路径仅适用于 [独立 MCP 配置](docs/tools.md#standalone-mcp--独立-mcp) 中的第三方客户端）。切换为 `"python3"` 前，请先运行以下检查，确认 `python3` 指向真实解释器（而非 macOS Xcode Command Line Tools 占位程序）且版本 `>= 3.10`：

   ~~~sh
   command -v python3
   python3 --version
   ~~~

3. 在克隆目录的上一级注册插件市场并安装：

   ~~~sh
   codex plugin marketplace add ./clipscope-mcp
   codex plugin add clipscope-mcp@clipscope
   ~~~

打开 Codex 启用 ClipScope MCP 后，可以直接这样试：

> 先给我看看 demo.mp4 的全片时间线，再告诉我第 20 到 30 秒发生了什么、说了什么。

其他客户端接法、参数说明和分页用法看[配置与工具参考](docs/tools.md)。

## 隐私与说明

ClipScope 不会把原始视频文件传出去，但 MCP 客户端仍会把提取出的画面、音频、元数据和调用参数发给远端模型，属于本地预处理，别当成完全离线推理。

仓库内置 41 项离线回归测试，并在真实 Codex 环境和隔离安装下做过验证，详见[验证记录](verification.md)（包含历史 v0.2.0 验证记录与 v0.3.0 预发布候选提交检查）。

协议：[MIT](LICENSE)。
