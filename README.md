# YouTube 频道字幕下载器 / YouTube Channel Subtitle Downloader

批量下载 YouTube 频道的视频字幕，输出为去时间戳的纯文本文件。支持断点续传、多频道并行、多语言字幕。

Download subtitles from any YouTube channel in bulk, output as clean timestamp-free text files. Supports resume, multi-channel parallel downloads, and multi-language subtitles.

## 功能特性 / Features

- **批量下载** — 下载整个频道的所有视频字幕
- **断点续传** — 重复运行自动跳过已下载，只下载新增视频
- **多频道并行** — `run_parallel.py` 同时跑多个频道，充分利用带宽
- **多语言** — 支持同时下载多种语言字幕（如英文 + 简体中文）
- **纯文本输出** — 自动去除时间戳和序号，可直接用于翻译或 AI 处理
- **频道配置** — `channels.txt` 管理频道列表，自动标记完成/失败状态

## 环境要求 / Requirements

- Python 3.8+
- [yt-dlp](https://github.com/yt-dlp/yt-dlp)

```bash
pip install yt-dlp
```

## 快速开始 / Quick Start

### 单频道（交互式）/ Single Channel

```
双击 启动.bat → 粘贴频道链接 → 回车
```

或命令行：

```bash
python download_subs.py https://www.youtube.com/@channelname
python download_subs.py https://www.youtube.com/@channelname --langs en zh-Hans
python download_subs.py https://www.youtube.com/@channelname --max-videos 100
```

### 多频道并行 / Multi-Channel Parallel

1. 编辑 `channels.txt`，每行一个频道（注释行以 `#` 开头）：

```
# TED
https://www.youtube.com/@TED --langs en zh-Hans
# Kurzgesagt
https://www.youtube.com/@kurzgesagt --langs en
```

2. 运行：

```
双击 批量下载.bat
```

或命令行：

```bash
python run_parallel.py                     # 默认 3 并发
python run_parallel.py --parallel 5        # 5 个频道同时跑
python run_parallel.py --no-cookies        # 不用浏览器 cookie
python run_parallel.py --force             # 强制重扫所有频道
```

## 命令行参数 / Command-Line Options

### download_subs.py

| 参数 | 说明 |
|------|------|
| `--langs en zh-Hans` | 下载语言（默认 zh-Hans zh en） |
| `--max-videos 100` | 最多下载视频数（0=全部） |
| `--delay 60` | 视频间延迟秒数（默认 60） |
| `--cookiefrom-browser chrome` | 从浏览器读 cookie（chrome/edge/firefox） |
| `--auto-only` | 只下载自动生成字幕 |
| `--manual-only` | 只下载手动上传字幕 |

### run_parallel.py

| 参数 | 说明 |
|------|------|
| `--parallel 3` | 并发频道数（默认 3） |
| `--max-videos 100` | 每频道最多下载视频数 |
| `--delay 60` | 视频间延迟秒数 |
| `--stagger 30` | 频道错开启动间隔秒数（默认 30） |
| `--force` | 强制全扫（即使已标记完成） |
| `--no-cookies` | 不使用浏览器 cookie |
| `--cookiefrom-browser chrome` | 从浏览器读 cookie |

## 输出结构 / Output Structure

```
yt_subs/
├── TED/
│   ├── 2024-01-15 - 视频标题 - TED [en].txt
│   ├── 2024-01-15 - 视频标题 - TED [zh-Hans].txt
│   └── _metadata.json        ← 下载记录（用于断点续传）
├── Veritasium/
│   └── ...
└── ...
```

每个 `.txt` 文件是纯文本字幕，去掉了时间戳和序号。

## 常见问题 / FAQ

**Q: 提示 "No module named yt_dlp"**
A: 打开 cmd 运行 `pip install yt-dlp`

**Q: 下载速度很慢**
A: 每个视频间隔默认 60 秒是为了避免被 YouTube 限流。可以尝试 `--delay 30`，但不建议低于 30。

**Q: 有些视频没有字幕**
A: 正常现象，程序会自动跳过并标记"无字幕"。

**Q: 遇到 "Sign in" 提示**
A: 添加 `--cookiefrom-browser chrome` 从浏览器读取登录 cookie。

**Q: 国内用户无法访问 YouTube**
A: 需要科学上网。程序本身不内置代理，如需代理请自行在系统中配置。

## License

MIT
