#!/usr/bin/env bash
# 继续被 pause.sh 冻结的 mdrun（SIGCONT）。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
run_py "$MDROOT/tools/mdruns.py" resume
