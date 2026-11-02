#!/usr/bin/env bash
# 肽省心 —— 启动图形界面
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
export QT_PLUGIN_PATH="$ROOT/01_setup/envs/md/plugins"
export PYTHONPATH="$HERE"
# 强制 Python 使用 UTF-8：Windows/WSL 上避免中文路径、中文日志变乱码。
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
cd "$HERE"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
     python "$HERE/app.py" "$@"
