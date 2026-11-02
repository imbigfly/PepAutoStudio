#!/usr/bin/env bash
# =============================================================================
#  在 Mac 上生成「Windows 一键部署包」
#
#  产物（默认输出到项目上一级目录）：
#     肽省心_Windows一键部署包_<日期>/       <—— 整个文件夹拷到 Windows
#     肽省心_Windows一键部署包_<日期>.zip    <—— 或者拷这个压缩包
#
#  用法：
#     bash 09_deploy/make_windows_kit.sh
#     bash 09_deploy/make_windows_kit.sh -o /Volumes/U盘
#     bash 09_deploy/make_windows_kit.sh --no-micromamba   # 不预下载离线包管理器
#
#  到 Windows 上之后：解压 -> 双击「一键部署.cmd」-> 剩下的全自动。
# =============================================================================
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
PARENT="$(cd "$ROOT/.." && pwd -P)"
WIN="$HERE/windows"

OUTDIR="$PARENT"
WANT_MICROMAMBA=1
KEEP_WORK=0

while [ $# -gt 0 ]; do
  case "$1" in
    -o) OUTDIR="$2"; shift 2 ;;
    --no-micromamba) WANT_MICROMAMBA=0; shift ;;
    --keep) KEEP_WORK=1; shift ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

# ---------------------------------------------------------------- 前置检查
[ -f "$ROOT/08_gui/app.py" ] || { echo "✗ 这不像项目根目录：$ROOT" >&2; exit 1; }
[ -d "$WIN" ] || { echo "✗ 找不到 Windows 部署脚本目录：$WIN" >&2; exit 1; }
for f in "一键部署.cmd" "deploy.ps1" "wsl_setup.sh" "说明.txt"; do
  [ -f "$WIN/$f" ] || { echo "✗ 缺少 $WIN/$f" >&2; exit 1; }
done
[ -d "$OUTDIR" ] || { echo "✗ 输出目录不存在：$OUTDIR" >&2; exit 1; }

STAMP="$(date +%Y%m%d_%H%M%S)"
KITNAME="肽省心_Windows一键部署包_$STAMP"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/itim2_kit.XXXXXX")"
KIT="$WORK/$KITNAME"
mkdir -p "$KIT"

echo "=============================================="
echo " 生成 Windows 一键部署包"
echo "   项目根目录 : $ROOT"
echo "   输出目录   : $OUTDIR"
echo "   日期标记   : $STAMP"
echo "=============================================="
echo

# ---------------------------------------------------------------- 1 项目本体
# ---------------------------------------------------------------- 0 刷新预览稿
# 让随包发出去的「界面设计稿」和被打包的代码是同一版，并且标题栏带上
# 本次打包的时间戳（版本号与时间的来源：08_gui/gui/build_stamp.py）。
PY_RUN="$ROOT/01_setup/envs/md/bin/python"
[ -x "$PY_RUN" ] || PY_RUN="$(command -v python3 || true)"
if [ -n "$PY_RUN" ] && [ -f "$ROOT/08_gui/make_mockup.py" ]; then
  echo "· 0/4 刷新界面设计预览稿…"
  if "$PY_RUN" "$ROOT/08_gui/make_mockup.py"; then
    :
  else
    echo "  ! 预览稿刷新失败（不影响打包，继续）"
  fi
  echo
fi

echo "· 1/4 打包项目本体…"
echo
bash "$HERE/make_bundle.sh" -o "$WORK"
echo

TARBALL=""
for t in "$WORK"/ITIM2_MD_portable_*.tar.gz; do
  [ -f "$t" ] && TARBALL="$t" && break
done
PARTS=()
for p in "$WORK"/ITIM2_MD_portable_*.tar.gz.part*; do
  [ -f "$p" ] && PARTS+=("$p")
done

if [ -n "$TARBALL" ]; then
  echo "  ✓ 项目包：$(basename "$TARBALL")  ($(du -h "$TARBALL" | cut -f1))"
elif [ ${#PARTS[@]} -gt 0 ]; then
  echo "  ✓ 项目包已切分，共 ${#PARTS[@]} 个分片（部署脚本会自动识别）"
else
  echo "  ✗ 没有找到打包产物" >&2
  exit 1
fi

# ---------------------------------------------------------------- 2 micromamba
echo
echo "· 2/4 预下载 Linux 版 micromamba（让 Windows 侧不必联网取包管理器）…"
if [ "$WANT_MICROMAMBA" = "1" ]; then
  if bash "$HERE/fetch_micromamba.sh" --subdir linux-64 \
       --out-tar "$KIT/micromamba-linux-64.tar.bz2"; then
    echo "  ✓ 已就位：$(du -h "$KIT/micromamba-linux-64.tar.bz2" | cut -f1)"

    # 同时导出一份【裸二进制】。目标机的 Ubuntu 精简镜像可能没有 bzip2，
    # tar -j 会失败；直接 cp 二进制过去最稳，完全不需要解压工具。
    MMX="$WORK/.mmx"
    mkdir -p "$MMX"
    if tar -xjf "$KIT/micromamba-linux-64.tar.bz2" -C "$MMX" bin/micromamba 2>/dev/null \
       && [ -f "$MMX/bin/micromamba" ]; then
      cp -f "$MMX/bin/micromamba" "$KIT/micromamba-linux-64"
      chmod +x "$KIT/micromamba-linux-64"
      shasum -a 256 "$KIT/micromamba-linux-64" | awk '{print $1}' \
        > "$KIT/micromamba-linux-64.sha256"
      echo "  ✓ 裸二进制已导出：$(du -h "$KIT/micromamba-linux-64" | cut -f1)"
    else
      echo "  ! 没能导出裸二进制（不影响：目标机会尝试解压或联网）"
    fi
    rm -rf "$MMX"
  else
    echo "  ! 没取到（不影响，Windows 侧会自己联网下载）"
  fi
else
  echo "  · 按要求跳过"
fi

# ---------------------------------------------------------------- 3 组装
echo
echo "· 3/4 组装部署包（Windows 侧脚本转 CRLF + UTF-8 BOM）…"
cp "$WIN/wsl_setup.sh" "$KIT/wsl_setup.sh"
chmod +x "$KIT/wsl_setup.sh"

# PowerShell 5.1 读无 BOM 的 UTF-8 会把中文读花，这里补 BOM；行尾统一转 CRLF。
# 先去掉可能已存在的 CR，避免出现 \r\r\n（重复转换会让记事本多出空行）。
to_crlf() { awk '{ sub(/\r$/, ""); printf "%s\r\n", $0 }' "$1"; }

printf '\xEF\xBB\xBF' > "$KIT/deploy.ps1"
to_crlf "$WIN/deploy.ps1" >> "$KIT/deploy.ps1"
printf '\xEF\xBB\xBF' > "$KIT/说明.txt"
to_crlf "$WIN/说明.txt" >> "$KIT/说明.txt"
to_crlf "$WIN/一键部署.cmd" > "$KIT/一键部署.cmd"

# .cmd 必须保持纯 ASCII：cmd.exe 解析批处理时不一定按 UTF-8 读，
# 中文注释/标题会在部分 Windows 上直接变乱码甚至影响执行。
if tr -d '\r' < "$KIT/一键部署.cmd" | LC_ALL=C grep -n '[^ -~]' >/dev/null 2>&1; then
  echo "✗ 一键部署.cmd 含非 ASCII 字符，Windows 上可能乱码/执行异常" >&2
  exit 1
fi

if [ -n "$TARBALL" ]; then
  cp "$TARBALL" "$KIT/"
else
  for p in "${PARTS[@]+"${PARTS[@]}"}"; do cp "$p" "$KIT/"; done
fi
echo "  ✓ 部署包内容："
ls -1 "$KIT" | sed 's/^/      /'

# ---------------------------------------------------------------- 4 产出
echo
echo "· 4/4 输出到 $OUTDIR …"
DEST="$OUTDIR/$KITNAME"
if [ -e "$DEST" ]; then
  mv "$DEST" "${DEST}.旧_$(date +%H%M%S)"
fi
mv "$KIT" "$DEST"
ZIP="$OUTDIR/$KITNAME.zip"
[ -e "$ZIP" ] && /usr/bin/python3 -c "
import os,sys
try: os.remove(sys.argv[1])
except OSError: pass
" "$ZIP"
if [ -n "${PY_RUN:-}" ]; then
  "$PY_RUN" "$HERE/zip_utf8.py" "$DEST" "$ZIP"
else
  /usr/bin/python3 "$HERE/zip_utf8.py" "$DEST" "$ZIP"
fi

if [ "$KEEP_WORK" = "0" ]; then
  /usr/bin/python3 -c "
import shutil,sys
shutil.rmtree(sys.argv[1], ignore_errors=True)
" "$WORK"
fi

echo
echo "=============================================="
echo " ✓ 部署包已生成"
echo "=============================================="
echo "   文件夹 : $DEST"
echo "   压缩包 : $ZIP    ($(du -h "$ZIP" | cut -f1))"
echo
echo "接下来："
echo "   1) 把【文件夹】或【压缩包】拷到那台 Windows 电脑（U 盘 / 局域网 / 网盘都行）"
echo "   2) 在 Windows 上解压，进入文件夹，双击「一键部署.cmd」"
echo "   3) 剩下的全自动：解包 -> 装环境 -> 自检 -> GPU 基准 -> 建桌面快捷方式"
echo
echo "   前提：那台 Windows 已经装好 WSL2。没装的话先看「说明.txt」里的三步。"
echo
