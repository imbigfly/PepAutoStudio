#!/usr/bin/env bash
# 界面自检入口（自动用项目环境）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
export QT_PLUGIN_PATH="$ROOT/01_setup/envs/md/plugins"
export PYTHONPATH="$HERE"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"
cd "$HERE"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" python "$HERE/selftest.py" "$@"
