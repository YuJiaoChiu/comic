#!/bin/bash
cd "$(dirname "$0")"

# 检查虚拟环境是否存在，不存在则创建
if [ ! -d ".venv" ]; then
    echo "创建虚拟环境..."
    python3 -m venv .venv
fi

# 激活虚拟环境
source .venv/bin/activate

# 安装依赖
if [ -f "requirements.txt" ]; then
    echo "检查依赖..."
    pip install -q -r requirements.txt
fi

# 运行程序
echo "启动下载器..."
python3 download_ia.py
