#!/usr/bin/env bash
# =============================================================================
#  生成「肽省心 独立升级包」——只含程序代码，不含环境/轨迹/配置
#
#  用法：
#      bash 09_deploy/make_upgrade_kit.sh
#      bash 09_deploy/make_upgrade_kit.sh -o /Users/you/Desktop
# =============================================================================
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
PARENT="$(cd "$ROOT/.." && pwd -P)"
WIN="$HERE/windows"
OUTDIR="$PARENT"

while [ $# -gt 0 ]; do
  case "$1" in
    -o) OUTDIR="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

[ -f "$ROOT/08_gui/app.py" ] || { echo "✗ 不像项目根目录：$ROOT" >&2; exit 1; }
[ -d "$OUTDIR" ] || { echo "✗ 输出目录不存在：$OUTDIR" >&2; exit 1; }

PY_BOOT="$ROOT/01_setup/envs/md/bin/python"
[ -x "$PY_BOOT" ] || PY_BOOT="$(command -v python3 || true)"
VERSION="$($PY_BOOT -c "import sys; sys.path.insert(0, '$ROOT/08_gui'); from gui import __version__; print(__version__)" 2>/dev/null || echo 1.0.0)"
STAMP="$(date +%Y%m%d_%H%M%S)"
NAME="肽省心_独立升级包_v${VERSION}_${STAMP}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/itim2_upgrade.XXXXXX")"
PKG="$WORK/$NAME"
PAYLOAD="$PKG/payload"
mkdir -p "$PAYLOAD"

echo "=============================================="
echo " 生成 肽省心 独立升级包"
echo "   版本     : v$VERSION"
echo "   输出目录 : $OUTDIR"
echo "=============================================="
echo

echo "· 1/4 收集程序代码（不含 config.yaml / 轨迹 / 环境）…"
TAR_XATTR=""
if tar --version 2>/dev/null | grep -qi 'bsdtar'; then TAR_XATTR="--no-xattrs"; fi
tar $TAR_XATTR -cf - -C "$ROOT" \
  --exclude='.DS_Store' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='_upgrade_backup_*' \
  --exclude='08_gui/config.yaml' \
  --exclude='08_gui/presets.yaml' \
  --exclude='08_gui/presets.yaml.bak' \
  --exclude='08_gui/presets.yaml.bad-*' \
  --exclude='08_gui/ui_settings.json' \
  --exclude='08_gui/*.app' \
  --exclude='08_gui/build' \
  --exclude='08_gui/shots' \
  --exclude='08_gui/_test_run_done' \
  --exclude='08_gui/_test_run' \
  --exclude='08_gui/_test_config.yaml' \
  --exclude='08_gui/_backup' \
  tools 08_gui 09_deploy 05_analysis/scripts 01_setup/install_extras.sh 01_setup/install_forcefields.sh 04_md/finalize.sh \
  | tar -xf - -C "$PAYLOAD"
  # v2.0 布局说明：安装目录里本脚本只替换代码层（tools / 08_gui 的代码部分 /
  # 05_analysis/scripts），runtime/ 与用户工作区（Documents/PepEase）一律不动。
  # PySide6 迁移这类"代码+runtime 必须同发"的大版本走全新安装器，不走本升级包。

echo "· 1b/4 放入离线依赖 wheel（Excel / pdb2pqr）…"
mkdir -p "$PAYLOAD/09_deploy/wheelhouse"
if [ -d "$HERE/wheelhouse" ]; then
  cp -f "$HERE/wheelhouse"/*.whl "$PAYLOAD/09_deploy/wheelhouse/" 2>/dev/null || true
fi
if ! ls "$PAYLOAD/09_deploy/wheelhouse"/*.whl >/dev/null 2>&1; then
  echo "  · 本机没有预置 wheel，尝试下载离线依赖…"
  "$PY_BOOT" -m pip download --only-binary=:all: --dest "$PAYLOAD/09_deploy/wheelhouse" \
      openpyxl==3.1.5 et_xmlfile==2.0.0 pdb2pqr==3.8.0 propka==3.5.1 \
      mmcif_pdbx==2.0.1 typing_extensions >/dev/null 2>&1 || \
      echo "  ! 下载失败；目标机将尝试联网安装"
fi

echo "· 2/4 放入升级入口脚本…"
cp "$HERE/upgrade.sh" "$PKG/upgrade.sh"
cp "$HERE/upgrade.command" "$PKG/升级.command"
chmod +x "$PKG/upgrade.sh" "$PKG/升级.command" "$PAYLOAD/01_setup/install_extras.sh" "$PAYLOAD/01_setup/install_forcefields.sh" 2>/dev/null || true

# PowerShell 5.1 需要 UTF-8 BOM；中文说明用 CRLF 方便记事本。
to_crlf() { awk '{ sub(/\r$/, ""); printf "%s\r\n", $0 }' "$1"; }
printf '\xEF\xBB\xBF' > "$PKG/upgrade.ps1"
to_crlf "$WIN/upgrade.ps1" >> "$PKG/upgrade.ps1"
to_crlf "$WIN/一键升级.cmd" > "$PKG/一键升级.cmd"
printf '\xEF\xBB\xBF' > "$PKG/升级说明.txt"
to_crlf "$WIN/升级说明.txt" >> "$PKG/升级说明.txt"

if tr -d '\r' < "$PKG/一键升级.cmd" | LC_ALL=C grep -n '[^ -~]' >/dev/null 2>&1; then
  echo "✗ 一键升级.cmd 含非 ASCII 字符，Windows 上可能乱码/执行异常" >&2
  exit 1
fi

{
  printf '\xEF\xBB\xBF'
  printf '肽省心（PepEase）独立升级包\r\n'
  printf '版本: v%s\r\n' "$VERSION"
  printf '打包时间: %s\r\n' "$(date '+%Y-%m-%d %H:%M:%S')"
  printf '说明: 只替换程序代码，保留 config.yaml、presets.yaml、计算数据与运行环境。\r\n'
} > "$PKG/VERSION.txt"

echo "· 3/4 生成校验清单…"
( cd "$PKG" && find . -type f ! -name SHA256SUMS.txt -print0 \
    | sort -z | xargs -0 shasum -a 256 > SHA256SUMS.txt )

echo "· 4/4 输出压缩包…"
DEST="$OUTDIR/$NAME"
if [ -e "$DEST" ]; then mv "$DEST" "${DEST}.旧_$(date +%H%M%S)"; fi
mv "$PKG" "$DEST"
ZIP="$OUTDIR/$NAME.zip"
if [ -e "$ZIP" ]; then
  "$PY_BOOT" - "$ZIP" <<'PY'
import os, sys
try: os.remove(sys.argv[1])
except OSError: pass
PY
fi
"$PY_BOOT" "$HERE/zip_utf8.py" "$DEST" "$ZIP"

echo
echo "=============================================="
echo " ✓ 独立升级包已生成"
echo "=============================================="
echo "   文件夹 : $DEST"
echo "   压缩包 : $ZIP    ($(du -h "$ZIP" | cut -f1))"
echo
echo "已安装电脑：解压后双击 一键升级.cmd（Windows）或 升级.command（macOS）。"

if [ "${ITIM_KEEP_WORK:-0}" = "0" ]; then
  "$PY_BOOT" - "$WORK" <<'PY'
import shutil, sys
shutil.rmtree(sys.argv[1], ignore_errors=True)
PY
fi
