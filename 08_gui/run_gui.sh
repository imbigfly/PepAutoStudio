#!/usr/bin/env bash
# 肽省心 —— 启动图形界面
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
# v2.0：PySide6（pip 安装）自带 Qt6 插件目录，勿再指向 conda 的 Qt5 插件路径。
export QT_API=pyside6
export PYTHONPATH="$HERE"
# 强制 Python 使用 UTF-8：Windows/WSL 上避免中文路径、中文日志变乱码。
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
cd "$HERE"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
     python "$HERE/app.py" "$@"
