#!/usr/bin/env bash
# 暂停所有 mdrun（SIGSTOP 冻结进程：不占 CPU，内存保留）。
# 真实实现: mdplatform/procsig.py；Windows 原生会如实提示"不支持"。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
run_py "$MDROOT/tools/mdruns.py" pause
