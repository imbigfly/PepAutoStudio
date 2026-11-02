#!/usr/bin/env bash
# 命令行方式运行执行引擎（不开图形界面）
# 用法: ./run_engine.sh <config.yaml> [--only struct,system,em,md,analysis]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"
export PYTHONPATH="$HERE"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
CONFIG="${1:?用法: ./run_engine.sh <config.yaml> [--only ...]}"; shift || true
cd "$(dirname "$CONFIG")"
exec "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
     python -m gui.engine --config "$(basename "$CONFIG")" "$@"
