#!/usr/bin/env bash
# 从各条生产轨迹中提取代表构象（末帧）用于出图。
# 只保留肽段（组 1 = Protein），否则水分子会把画面糊满，
# make_figures.pml 里的 resi 702 高亮也会被淹没。
#
# 轨迹清单由 tools/mdlayout.py 统一给出（新布局 04_md/rep<N>/<压强>/prod.xtc
# 与旧的 04_md/rep<N>/prod_<压强>.xtc 都认），不要在 shell 里自己 glob。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
R="$ROOT/01_setup"; export MAMBA_ROOT_PREFIX="$R/mamba"
gmx(){ "$R/bin/micromamba" run -p "$R/envs/md" gmx "$@"; }
OUT="$ROOT/06_figures"; mkdir -p "$OUT"

LIST_PY="import os, sys
sys.path.insert(0, os.path.join(r'$ROOT', 'tools'))
import mdlayout
for r in mdlayout.iter_runs(os.path.join(r'$ROOT', '04_md')):
    print('%s\t%s\t%s' % (mdlayout.tag_of(r), r['prefix'] + '.tpr', r['prefix'] + '.xtc'))"

found=0
while IFS="$(printf '\t')" read -r tag tpr xtc; do
  [ -n "${xtc:-}" ] || continue
  [ -f "$xtc" ] || continue
  [ -f "$tpr" ] || continue
  found=1
  echo "### $tag"
  # -dump -1 = 最后一帧；两个 "1" 分别是 -center 与输出的组选择（都是 Protein）
  printf "1\n1\n" | gmx trjconv -s "$tpr" -f "$xtc" -o "$OUT/${tag}_last.pdb" \
      -pbc mol -center -dump -1 2>&1 | tail -1
done < <("$R/bin/micromamba" run -p "$R/envs/md" python -c "$LIST_PY")

if [ "$found" -eq 0 ]; then
  echo "还没有生产轨迹（04_md/rep<N>/<压强>/prod.xtc 不存在）。"
  echo "先用平衡末帧出图："
  printf "1\n1\n" | gmx trjconv -s "$ROOT/03_system/npt.tpr" -f "$ROOT/03_system/npt.gro" \
      -o "$OUT/equilibrated_last.pdb" -pbc mol -center 2>&1 | tail -1
fi

# GROMACS 覆盖写会留 #xxx# 备份，清掉
find "$OUT" -maxdepth 1 -name '#*#' -delete 2>/dev/null || true
echo "frames -> $OUT"
