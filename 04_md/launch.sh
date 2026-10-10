#!/usr/bin/env bash
# ============================================================
# 生产模拟总调度（前台运行；后台托管请用 daemon.sh start）
#   - 首次运行: 从头开跑
#   - 再次运行: 自动跳过已完成轨迹, 未完成的从检查点续跑  ← 断点续跑就靠这个
#
# 真实实现: tools/mdruns.py dispatch（跨平台；已修掉"4 条轨迹只跑 1 条"
# 的并行 bug —— 旧 bash 版让同一条重复的两个压强条件抢同一份 nvt.log）。
# 用法: bash 04_md/launch.sh
# ============================================================
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"
run_py "$MDROOT/tools/mdruns.py" dispatch
