# 📚 Internet Archive 漫画/书籍批量下载器

一键批量下载 [Internet Archive](https://archive.org) 上的漫画和书籍，自动转换为 PDF，生成 AI 中文简介和预览图。

## ✨ 功能特色

- **🚀 Aria2 高速下载** — 16 线程并发下载，速度拉满
- **📖 自动转换 PDF** — 支持 CBZ / CBR / EPUB / MOBI / DJVU 等格式自动转换为 PDF
- **🤖 AI 中文简介** — 调用 OpenAI 自动生成中文营销标题和书籍简介
- **🖼️ 预览图提取** — 自动从书籍中提取 9 张 PNG 预览图
- **🖥️ 桌面 GUI** — Tkinter 原生图形界面，输入 Collection ID 即可一键下载
- **💾 断点续传** — 已下载完成的项目自动跳过
- **🔄 自动重试** — 下载失败自动重试，提高成功率

## 📦 运行要求

- **Python 3.8+**
- **[Aria2](https://aria2.github.io/)** — 高速下载引擎（必需）
- **OpenAI API Key**（可选，用于生成 AI 简介）

## 🚀 快速开始

### 1. 安装 Aria2

```bash
# macOS
brew install aria2
```

### 2. 克隆项目

```bash
git clone https://github.com/YuJiaoChiu/comic.git
cd comic
```

### 3. 一键启动

双击 `start.command` 文件即可自动创建虚拟环境、安装依赖并启动程序。

或手动运行：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 download_ia.py
```

### 4. 使用方法

1. 在 GUI 中输入 Internet Archive 的 **Collection ID**（例如：`comics`）
2. （可选）填入 OpenAI API Key 以启用 AI 中文简介生成
3. 选择输出目录
4. 点击 **「开始下载」**

## 📁 输出结构

每本书/漫画会生成一个独立文件夹，包含：

```
downloads/
└── c001_书名/
    ├── 书名.pdf          # PDF 电子书
    ├── 书籍信息.txt       # 中文标题 + AI 简介
    ├── page_01.png       # 预览图 1
    ├── page_02.png       # 预览图 2
    ├── ...
    └── page_09.png       # 预览图 9
```

## 🔧 支持的格式

| 格式 | 下载 | 转换为 PDF | 提取预览图 |
|------|------|-----------|-----------|
| PDF  | ✅   | —         | ✅        |
| CBZ  | ✅   | ✅        | ✅        |
| CBR  | ✅   | ✅        | ✅        |
| EPUB | ✅   | ✅        | ✅        |
| MOBI | ✅   | ✅        | ✅        |
| DJVU | ✅   | ✅        | ❌        |

## 📋 依赖列表

| 包名 | 用途 |
|------|------|
| `internetarchive` | Internet Archive API |
| `PyMuPDF` | PDF 处理与格式转换 |
| `openai` | AI 简介生成 |
| `requests` | HTTP 请求 |
| `Pillow` | 图片处理 |
| `rarfile` | CBR (RAR) 解压 |
| `urllib3` | HTTP 连接管理 |

## ⚙️ 配置说明

程序会自动保存配置到 `config.json`（已在 `.gitignore` 中排除），包括：

- OpenAI API Key
- API Base URL（支持中转地址）
- 输出目录

## 📄 License

MIT
