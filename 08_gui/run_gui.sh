#!/usr/bin/env bash
# ITIM-2 分子模拟配置台 —— 启动图形界面
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
export QT_PLUGIN_PATH="$ROOT/01_setup/envs/md/plugins"
export PYTHONPATH="$HERE"
cd "$HERE"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
     python "$HERE/app.py" "$@"
