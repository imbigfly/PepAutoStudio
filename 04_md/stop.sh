#!/usr/bin/env bash
# 优雅停止: 先冻结调度进程, 再让 mdrun 写完检查点后退出（之后可续跑）。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
run_py "$MDROOT/tools/mdruns.py" stop
