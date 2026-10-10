#!/usr/bin/env bash
# =============================================================================
#  获取 micromamba —— 多源自动回退（官方源 + 国内镜像）
#
#  背景：官方 micro.mamba.pm 在国外很快，国内经常只有几 KB/s 甚至挂住，
#  所以这里按「国内镜像 -> 官方源 -> GitHub 镜像」的顺序依次尝试。
#
#  用法：
#     bash 09_deploy/fetch_micromamba.sh --prefix 01_setup
#     bash 09_deploy/fetch_micromamba.sh --out-tar /path/micromamba.tar.bz2
#     bash 09_deploy/fetch_micromamba.sh --subdir linux-64 --prefix 01_setup
#
#  成功返回 0（并把可执行文件放到 <prefix>/bin/micromamba），失败返回 1。
# =============================================================================
set -uo pipefail

SUBDIR=""
PREFIX=""
OUT_TAR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --prefix)   PREFIX="$2"; shift 2 ;;
    --out-tar)  OUT_TAR="$2"; shift 2 ;;
    --subdir)   SUBDIR="$2"; shift 2 ;;
    -h|--help)  sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [ -z "$SUBDIR" ]; then
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64)             SUBDIR="osx-arm64" ;;
    Darwin-x86_64)            SUBDIR="osx-64" ;;
    Linux-x86_64)             SUBDIR="linux-64" ;;
    Linux-aarch64|Linux-arm64) SUBDIR="linux-aarch64" ;;
    *)                        SUBDIR="linux-64" ;;
  esac
fi
[ -n "$PREFIX" ] || [ -n "$OUT_TAR" ] || { echo "✗ 至少要给 --prefix 或 --out-tar" >&2; exit 2; }

log() { printf '   · %s\n' "$1"; }

# ------------------------------------------------------------------ 下载器
# --speed-limit/--speed-time：速率长期低于 5 KB/s 就主动放弃（专治国内连官方源挂住）
dl() {
  curl -fsSL --connect-timeout 10 --max-time 600 \
       --speed-limit 5000 --speed-time 30 \
       -o "$2" "$1" 2>/dev/null
}

is_mm_tar() {
  [ -s "$1" ] || return 1
  tar -tjf "$1" 2>/dev/null | grep -q 'bin/micromamba'
}

MIRRORS="
https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge
https://mirrors.bfsu.edu.cn/anaconda/cloud/conda-forge
https://mirrors.ustc.edu.cn/anaconda/cloud/conda-forge
"

# conda-forge 上 micromamba 的常见版本（新的在前）。只是"快速通道"，
# 找不到时会退回解析 current_repodata.json，所以不需要永远保持最新。
CANDIDATES="2.9.0-0 2.5.0-0 2.1.0-0 2.0.5-0 1.5.10-0"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/itim2_mm.XXXXXX")" || exit 1
trap 'find "$TMP" -mindepth 1 -delete 2>/dev/null; rmdir "$TMP" 2>/dev/null' EXIT
GOT=""

# ------------------------------------------------------------------ 1 镜像直取
echo "· 目标平台：$SUBDIR"
for M in $MIRRORS; do
  [ -n "$GOT" ] && break
  for V in $CANDIDATES; do
    URL="$M/$SUBDIR/micromamba-$V.tar.bz2"
    if dl "$URL" "$TMP/mm.tbz2" && is_mm_tar "$TMP/mm.tbz2"; then
      log "命中镜像：$(echo "$M" | sed 's#https://##; s#/.*##')  micromamba-$V"
      GOT="$TMP/mm.tbz2"; break
    fi
  done
done

# ------------------------------------------------------------------ 2 镜像索引
if [ -z "$GOT" ]; then
  for M in $MIRRORS; do
    [ -n "$GOT" ] && break
    log "查询镜像索引：$(echo "$M" | sed 's#https://##; s#/.*##')"
    FN="$(curl -fsSL --connect-timeout 10 --max-time 240 "$M/$SUBDIR/current_repodata.json" 2>/dev/null \
          | grep -o "\"micromamba-[0-9][^\"]*\.tar\.bz2\"" | tr -d '"' | sort -u | head -1)"
    [ -z "$FN" ] && continue
    if dl "$M/$SUBDIR/$FN" "$TMP/mm.tbz2" && is_mm_tar "$TMP/mm.tbz2"; then
      log "命中索引：$FN"
      GOT="$TMP/mm.tbz2"
    fi
  done
fi

# ------------------------------------------------------------------ 3 官方源
if [ -z "$GOT" ]; then
  log "尝试官方源 micro.mamba.pm（国外快，国内可能很慢）"
  if dl "https://micro.mamba.pm/api/micromamba/$SUBDIR/latest" "$TMP/mm.tbz2" && is_mm_tar "$TMP/mm.tbz2"; then
    log "命中官方源"
    GOT="$TMP/mm.tbz2"
  fi
fi

# ------------------------------------------------------------------ 4 GitHub 镜像
if [ -z "$GOT" ]; then
  for GH in "https://ghfast.top/https://github.com" "https://gh-proxy.com/https://github.com"; do
    log "尝试 GitHub 镜像：$(echo "$GH" | sed 's#https://##; s#/.*##')"
    if dl "$GH/mamba-org/micromamba-releases/releases/latest/download/micromamba-$SUBDIR" "$TMP/mm.raw" \
       && is_mm_tar "$TMP/mm.raw"; then
      cp "$TMP/mm.raw" "$TMP/mm.tbz2"; GOT="$TMP/mm.tbz2"; log "命中 GitHub 镜像"; break
    fi
  done
fi

if [ -z "$GOT" ]; then
  cat >&2 <<EOF
✗ 所有来源都没拿到 micromamba。

  网络恢复后重跑即可（已下载的包不会被浪费）。
  也可以在能上网的机器上手工下载：
      https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge/$SUBDIR/
  搜 micromamba-<版本>-0.tar.bz2，下载后放到目标机器的
      01_setup/micromamba.tar.bz2
  再重跑安装脚本，会自动识别。
EOF
  exit 1
fi

# ------------------------------------------------------------------ 落地
if [ -n "$OUT_TAR" ]; then
  mkdir -p "$(dirname "$OUT_TAR")"
  cp -f "$GOT" "$OUT_TAR"
  log "已保存：$OUT_TAR ($(du -h "$OUT_TAR" | cut -f1))"
fi

if [ -n "$PREFIX" ]; then
  mkdir -p "$PREFIX/bin"
  tar -xjf "$GOT" -C "$TMP" 2>/dev/null
  if [ -f "$TMP/bin/micromamba" ]; then
    cp -f "$TMP/bin/micromamba" "$PREFIX/bin/micromamba"
    chmod +x "$PREFIX/bin/micromamba"
    log "已安装：$PREFIX/bin/micromamba"
  else
    echo "✗ 压缩包里没有 bin/micromamba" >&2
    exit 1
  fi
fi

exit 0
