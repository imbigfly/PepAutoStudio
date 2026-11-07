#!/usr/bin/env bash
# 界面全功能测试入口（自动用项目环境，无窗口运行）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
# v2.0：PySide6（pip 安装）自带 Qt6 插件目录，勿再指向 conda 的 Qt5 插件路径。
export QT_API=pyside6
export PYTHONPATH="$HERE"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"
cd "$HERE"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" python "$HERE/functest.py" "$@"
