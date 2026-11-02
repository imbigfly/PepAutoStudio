#!/usr/bin/env bash
# 安装 v1.1 新增的可选依赖：pdb2pqr（严格静电前处理）、apbs（严格静电势）、openpyxl（Excel 导出）。
# 设计原则：任何一项失败都不阻止主流程；报告会明确写“APBS 未运行”，绝不静默替换。
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
MAMBA="$HERE/bin/micromamba"
ENV="$HERE/envs/md"
APBS_ENV="$HERE/envs/apbs"

say()  { printf '%s\n' "$*"; }
warn() { printf '[提示] %s\n' "$*"; }

if [ ! -x "$MAMBA" ] || [ ! -d "$ENV" ]; then
  warn "还没找到 01_setup/envs/md，跳过可选依赖安装。"
  exit 0
fi

say "· 检查 Python 依赖（openpyxl 用于 Excel 导出）…"
if ! "$ENV/bin/python" -c 'import openpyxl' >/dev/null 2>&1; then
  WHEELHOUSE="${ITIM_WHEELHOUSE:-$ROOT/09_deploy/wheelhouse}"
  if [ -d "$WHEELHOUSE" ] && "$ENV/bin/python" -m pip --version >/dev/null 2>&1; then
    "$ENV/bin/python" -m pip install --no-index --find-links "$WHEELHOUSE" openpyxl et_xmlfile \
      || warn "openpyxl 离线安装失败；Excel 导出会提示缺少依赖。"
  else
    "$MAMBA" install -y -p "$ENV" -c conda-forge openpyxl \
      || warn "openpyxl 安装失败；Excel 导出会提示缺少依赖。"
  fi
fi

say "· 检查 pdb2pqr（APBS 前处理）…"
if ! "$ENV/bin/python" -c 'import pdb2pqr' >/dev/null 2>&1; then
  WHEELHOUSE="${ITIM_WHEELHOUSE:-$ROOT/09_deploy/wheelhouse}"
  if [ -d "$WHEELHOUSE" ] && ls "$WHEELHOUSE"/pdb2pqr-*.whl >/dev/null 2>&1 \
       && "$ENV/bin/python" -m pip --version >/dev/null 2>&1; then
    "$ENV/bin/python" -m pip install --no-index --find-links "$WHEELHOUSE" pdb2pqr \
      || warn "pdb2pqr 离线安装失败；继续尝试 conda。"
  fi
  if ! "$ENV/bin/python" -c 'import pdb2pqr' >/dev/null 2>&1; then
    "$MAMBA" install -y -p "$ENV" -c conda-forge pdb2pqr \
      || warn "pdb2pqr 安装失败；APBS 严格静电会自动降级为 Debye-Hückel 近似。"
  fi
fi

# APBS 在 macOS/arm64 只有 python 3.10 构建，和主环境 3.11 冲突；
# 因此 Linux/WSL 用独立环境安装，macOS 明确跳过（报告会标注 APBS 未运行）。
if [ "$(uname -s)" = "Linux" ] && [ "${ITIM_SKIP_APBS:-0}" != "1" ]; then
  say "· 检查 APBS（独立环境 envs/apbs）…"
  if [ -x "$APBS_ENV/bin/apbs" ]; then
    say "  已安装：$APBS_ENV/bin/apbs"
  else
    "$MAMBA" create -y -p "$APBS_ENV" -c conda-forge apbs \
      || warn "APBS 安装失败；不影响主流程，报告会写“APBS 未运行”。"
  fi
else
  say "· APBS：当前平台跳过（macOS 自动降级为 Debye-Hückel 近似）"
fi

say "可选依赖检查完成。"
