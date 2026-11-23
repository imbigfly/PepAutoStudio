#!/usr/bin/env bash
# 肽省心 —— 启动图形界面
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
# v2.0：PySide6（pip 安装）自带 Qt6 插件目录，勿再指向 conda 的 Qt5 插件路径。
export QT_API=pyside6
export PYTHONPATH="$HERE"
# Linux：项目 conda 环境自带的 libxkbcommon 0.13.2 在解析部分 X 服务器 keymap 时
# 会段错误（Qt6 xcb 启动即崩）。优先加载系统的 1.6+ 版本，避免 GUI 无法启动。
if [ -e /lib/x86_64-linux-gnu/libxkbcommon.so.0 ]; then
    export LD_PRELOAD="/lib/x86_64-linux-gnu/libxkbcommon.so.0:/lib/x86_64-linux-gnu/libxkbcommon-x11.so.0${LD_PRELOAD:+:$LD_PRELOAD}"
fi
# REMD：项目内装了 md_mpi（外部 MPI + CUDA 版 GROMACS）时优先使用它。
if [ -x "$ROOT/01_setup/envs/md_mpi/bin/gmx_mpi" ]; then
    export PEPEASE_GMX="$ROOT/01_setup/envs/md_mpi/bin/gmx_mpi"
fi
# 强制 Python 使用 UTF-8：Windows/WSL 上避免中文路径、中文日志变乱码。
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
cd "$HERE"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
     python "$HERE/app.py" "$@"
