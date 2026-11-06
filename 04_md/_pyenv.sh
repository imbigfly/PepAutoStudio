#!/usr/bin/env bash
# ============================================================
# 跨平台公共入口：用"项目自带环境"跑 Python 脚本。
# 被 04_md/ 下各脚本 source；不要在命令行直接执行。
#
#   macOS      : 01_setup/bin/micromamba  -> envs/md
#   WSL2/Linux : 同上（micromamba 由 01_setup/install.sh 的 Linux 分支装好）
#   兜底       : envs/md/bin/python 直接调（没有 micromamba 时）
# ============================================================
MDROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export MAMBA_ROOT_PREFIX="$MDROOT/01_setup/mamba"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

_py_cmd=()
if [ -x "$MDROOT/01_setup/bin/micromamba" ]; then
  _py_cmd=("$MDROOT/01_setup/bin/micromamba" "run" "-p" "$MDROOT/01_setup/envs/md" "python")
elif [ -x "$MDROOT/01_setup/envs/md/bin/python" ]; then
  _py_cmd=("$MDROOT/01_setup/envs/md/bin/python")
else
  echo "[错误] 找不到项目环境。请先跑： bash 01_setup/install.sh" >&2
  exit 1
fi

run_py(){ "${_py_cmd[@]}" "$@"; }
