#!/usr/bin/env bash
# ============================================================
# 跑单个重复(rep)的各压强条件（兼容旧参数位）
#   旧用法: run_replica.sh <rep> <nthreads> [tag:ref_p ...]
#   线程数现在由 04_md/run_meta.json / config.yaml 的 runtime 决定,
#   这里的第二个参数只为兼容旧调用而吞掉。
# 真实实现: tools/mdruns.py one --rep N --slug S
# ============================================================
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
REP="${1:?用法: run_replica.sh <rep> [nthreads] [tag:ref_p ...]}"; shift
if [ $# -gt 0 ] && [ -z "${1##[0-9]*}" ]; then shift; fi   # 吞掉旧的 nthreads 参数
if [ $# -eq 0 ]; then set -- "p1:1.0"; fi
rc=0
for spec in "$@"; do
  slug="${spec%%:*}"
  run_py "$MDROOT/tools/mdruns.py" one --rep "$REP" --slug "$slug" || rc=$?
done
exit $rc
