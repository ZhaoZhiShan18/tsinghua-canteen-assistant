#!/bin/bash
set -e
cd "$(dirname "$0")"

fail() {
  echo "$1"
  read -r -p "按回车关闭窗口……"
  exit 1
}

command -v python3 >/dev/null 2>&1 || fail "请先安装 Python 3.10 或更高版本：https://www.python.org/downloads/macos/"
python3 -c 'import sys; assert sys.version_info >= (3, 10)' 2>/dev/null || fail "需要 Python 3.10 或更高版本。"
[ -f frontend/dist/index.html ] || fail "缺少编译好的网页文件，请完整解压项目包。"

PYTHON=python3
if [ -x .venv-mac/bin/python ]; then
  PYTHON="$PWD/.venv-mac/bin/python"
fi
if ! "$PYTHON" -c 'import fastapi, uvicorn, multipart' >/dev/null 2>&1; then
  echo "首次启动：创建 Mac Python 环境并安装依赖，需要联网。"
  python3 -m venv .venv-mac || fail "创建 Python 环境失败。"
  PYTHON="$PWD/.venv-mac/bin/python"
  "$PYTHON" -m pip install -r backend/requirements.txt || fail "依赖安装失败，请检查网络后重新启动。"
fi

export PYTHONPATH="$PWD/backend${PYTHONPATH:+:$PYTHONPATH}"
echo "正在启动饭有谱，浏览器会自动打开。关闭此窗口或按 Ctrl+C 即可停止。"
"$PYTHON" launch.py || fail "启动失败，请查看上方错误信息。"
