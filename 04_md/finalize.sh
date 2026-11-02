#!/usr/bin/env bash
# ============================================================
# 一键收尾：出图 -> 分析 -> 生成报告
# 用于模拟已经跑完、但还没有分析/报告的情况。
# 用法: bash 04_md/finalize.sh
# ============================================================
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
run_py "$MDROOT/tools/mdruns.py" finalize
