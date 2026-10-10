#!/usr/bin/env bash
# ============================================================
# 体系构建（界面第 ①②③ 页对应的真实动作）
#   序列建模 -> pdb2gmx 拓扑 -> 加盒 -> 溶剂化 -> 加离子 -> 能量最小化
#
# 参数全部来自 04_md/config.sh（由 tools/mdconfig.py 从 config.yaml 渲染）。
# 脚本自己判断要不要重建：
#   - 体系参数（序列/力场/水模型/端基/盒子/离子）变了 -> 重建，并归档旧的 04_md/rep*
#   - 只改了能量最小化参数                        -> 只重跑 EM
#   - 都没变                                      -> 直接跳过，秒回
#
# 用法: bash 04_md/build_system.sh [--force]
# ============================================================
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
source "$HERE/config.sh"

. "$HERE/_pyenv.sh"

CONFIG_YAML="${CONFIG_YAML:-$ROOT/08_gui/config.yaml}"

run_py "$ROOT/tools/build_system.py" --config "$CONFIG_YAML" --root "$ROOT" "$@"
