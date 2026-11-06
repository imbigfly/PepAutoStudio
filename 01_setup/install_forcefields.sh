#!/usr/bin/env bash
# 安装项目自带的 IDP 力场（amber99sb-ildn + TIP4P-D）到 GROMACS 数据目录。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
SRC="$ROOT/tools/forcefields/amber99sb-ildn-idp.ff"
DST="$ROOT/01_setup/envs/md/share/gromacs/top/amber99sb-ildn-idp.ff"

if [ ! -d "$SRC" ]; then
  echo "[错误] 找不到力场源目录：$SRC" >&2
  exit 1
fi
if [ ! -d "$ROOT/01_setup/envs/md/share/gromacs/top" ]; then
  echo "[错误] 找不到 GROMACS 拓扑目录；请先完成 01_setup 环境安装。" >&2
  exit 1
fi

rm -rf "$DST"
cp -R "$SRC" "$DST"
echo "[OK] 已安装 IDP 力场：$DST"
echo "     力场名：amber99sb-ildn-idp；水模型：tip4p-d（qH=0.58, qO(M)=-1.16）"
