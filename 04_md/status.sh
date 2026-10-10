#!/usr/bin/env bash
# 查看所有轨迹的运行状态与进度。
# 界面与命令行共用同一实现：tools/mdstatus.py
# 用法: bash 04_md/status.sh              人类可读表格
#       bash 04_md/status.sh --json       机器可读 JSON
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
run_py "$MDROOT/tools/mdstatus.py" --root "$MDROOT" "$@"
