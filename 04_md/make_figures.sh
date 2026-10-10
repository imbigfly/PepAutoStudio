#!/usr/bin/env bash
# ============================================================
# 按界面「出图工具 / 图片分辨率」生成结构示意图
#   - 工具≠PyMOL 时跳过并说明（当前只实现了 PyMOL）
#   - 有生产轨迹 → 每条轨迹末帧出一张
#   - 没有生产轨迹 → 用平衡末帧出一张
# 由 launch.sh 在所有轨迹跑完后自动调用，也可单独执行。
# ============================================================
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
source "$HERE/config.sh"

. "$HERE/_pyenv.sh"

case "${FIG_TOOL:-PyMOL}" in
  不出图)
    echo "[出图] 界面设为「不出图」，跳过。"; exit 0 ;;
  PyMOL)
    : ;;
  *)
    echo "[出图] 工具「${FIG_TOOL}」未接入自动流程（目前只实现 PyMOL），跳过。"
    echo "       可手动：bash 06_figures/extract_frames.sh"
    echo "               $ROOT/01_setup/envs/md/bin/pymol -cq 06_figures/make_figures.pml -- <结构.pdb> <图.png> 标题 ${FIG_DPI:-300}"
    exit 0 ;;
esac

echo "[出图] 工具=PyMOL  分辨率=${FIG_DPI:-300} dpi"
export PYTHONPATH="$ROOT/08_gui"
# --root 传项目根：工作目录固定在这里，避免 config.yaml 里被改过的工作目录
# 把出图写到别处、找不到轨迹。
run_py -m gui.engine --config "${CONFIG_YAML}" --root "$ROOT" --only figures
