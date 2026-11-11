#!/usr/bin/env bash
# =====================================================================
# setup_remd_env.sh —— 在 WSL 里准备 REMD 的「Python 分析环境 + MPI+CUDA GROMACS」
#
# 由界面「安装/修复 REMD 环境」或 `tools/cli.py env install --yes` 调用。
# 运行在 WSL 内部，不碰 Windows 配置，不需要管理员权限。
#
# 用法：
#   bash setup_remd_env.sh --workspace /mnt/d/DNA-TEST-LOCAL \
#                          [--env-root "$HOME/.pepease/runtime"]
#
# 行为：
#   1) 优先复用旧项目 ~/ITIM2_MD/01_setup 里已验证可用的 md / md_mpi 环境；
#   2) 否则在 --env-root（默认 ~/.pepease/runtime，ext4）下创建：
#        envs/md      Python 3.11 + psutil/pyyaml/numpy/scipy/pandas/
#                     matplotlib/openpyxl/mdanalysis/mdtraj/dssp/PyMOL
#        envs/md_mpi  gromacs=2026.3=mpi_openmpi_cuda_* + openmpi
#   3) 自检 gmx_mpi 必须报告外部 MPI（不能是 thread_mpi），并检查 CUDA/nvidia-smi；
#   4) 写入 <env-root>/remd_env.json 清单，供界面适配层读取。
#
# 注意：旧项目正在跑 REMD 时，本脚本只“读取/复用”它的环境，不会修改或停止它。
# =====================================================================
set -euo pipefail

WORKSPACE=""
ENV_ROOT=""
for arg in "$@"; do
  case "$arg" in
    --workspace=*) WORKSPACE="${arg#*=}" ;;
    --env-root=*)  ENV_ROOT="${arg#*=}" ;;
    -h|--help)     sed -n '2,28p' "$0"; exit 0 ;;
    *) ;;
  esac
done
# 兼容 --workspace <值> 形式
while [ $# -gt 0 ]; do
  case "$1" in
    --workspace) WORKSPACE="${2:-}"; shift 2 ;;
    --env-root)  ENV_ROOT="${2:-}"; shift 2 ;;
    *) shift ;;
  esac
done

[ -n "$ENV_ROOT" ] || ENV_ROOT="$HOME/.pepease/runtime"
case "$ENV_ROOT" in
  "~/"*) ENV_ROOT="$HOME/${ENV_ROOT#\~/}" ;;
  "~")   ENV_ROOT="$HOME" ;;
esac
[ -n "$WORKSPACE" ] || WORKSPACE="$PWD"
case "$WORKSPACE" in
  "~/"*) WORKSPACE="$HOME/${WORKSPACE#\~/}" ;;
esac

info() { printf '\033[36m[REMD]\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m[REMD] [完成]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[REMD] [注意]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[REMD] [失败]\033[0m %s\n' "$*" >&2; exit 1; }

CH_TUNA="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"
CH_OFFICIAL="conda-forge"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
FETCH="$SCRIPT_DIR/../fetch_micromamba.sh"

LEGACY="$HOME/ITIM2_MD/01_setup"
ENGINE="$ENV_ROOT/envs/md"
GMXENV="$ENV_ROOT/envs/md_mpi"
BIN="$ENV_ROOT/bin"
MB="$BIN/micromamba"
MAMBA_ROOT="$ENV_ROOT/mamba"
MANIFEST="$ENV_ROOT/remd_env.json"

info "工作区：$WORKSPACE"
info "安装目录：$ENV_ROOT"
[ -d "$WORKSPACE" ] || fail "工作区不存在：$WORKSPACE"
[ -d "$WORKSPACE/04_md" ] || warn "工作区还没有 04_md/；环境仍可先安装，首次同步后会生成"
mkdir -p "$ENV_ROOT" "$BIN" "$MAMBA_ROOT"

# ------------------------------------------------------------------ 可用性判断
engine_ok() {
  local p="$1/bin/python"
  [ -x "$p" ] || return 1
  "$p" - <<'PY' >/dev/null 2>&1
import importlib.util, sys
mods = ["yaml", "psutil", "numpy", "scipy", "pandas",
        "matplotlib", "MDAnalysis", "mdtraj"]
sys.exit(0 if all(importlib.util.find_spec(m) for m in mods) else 1)
PY
}

gmx_ok() {
  local g="$1/bin/gmx_mpi"
  [ -x "$g" ] || return 1
  local out
  out="$("$g" --version 2>&1 || true)"
  echo "$out" | grep -q "MPI library" || return 1
  if echo "$out" | grep -qi "thread_mpi\|built-in\|built in"; then
    return 1
  fi
  return 0
}

find_micromamba() {
  if [ -x "$LEGACY/bin/micromamba" ]; then
    MB="$LEGACY/bin/micromamba"
    MAMBA_ROOT="$LEGACY/mamba"
    return 0
  fi
  if [ -x "$BIN/micromamba" ]; then
    MB="$BIN/micromamba"
    MAMBA_ROOT="$ENV_ROOT/mamba"
    return 0
  fi
  return 1
}

# ------------------------------------------------------------------ micromamba
if ! find_micromamba; then
  info "没有 micromamba，正在下载（linux-64）…"
  if [ -f "$FETCH" ]; then
    bash "$FETCH" --prefix "$ENV_ROOT" --subdir linux-64 || true
  fi
  if [ ! -x "$BIN/micromamba" ]; then
    info "回退到官方源下载…"
    tmp="$ENV_ROOT/.micromamba.tar.bz2"
    mkdir -p "$ENV_ROOT/.mmx"
    curl -L --fail --retry 3 --connect-timeout 15 --max-time 600 \
         -o "$tmp" "https://micro.mamba.pm/api/micromamba/linux-64/latest" \
      || fail "micromamba 下载失败（网络不可用？）"
    tar -xjf "$tmp" -C "$ENV_ROOT/.mmx" || fail "micromamba 解压失败"
    cand="$(find "$ENV_ROOT/.mmx" -name micromamba -type f | head -1)"
    [ -n "$cand" ] || fail "解压后找不到 micromamba"
    cp "$cand" "$BIN/micromamba" && chmod +x "$BIN/micromamba"
    rm -rf "$tmp" "$ENV_ROOT/.mmx"
  fi
fi
[ -x "$MB" ] || fail "micromamba 不可用：$MB"
export MAMBA_ROOT_PREFIX="$MAMBA_ROOT"
ok "micromamba：$MB"

# ------------------------------------------------------------------ 引擎环境
if engine_ok "$LEGACY/envs/md"; then
  ENGINE="$LEGACY/envs/md"
  ok "复用旧项目的 Python 环境：$ENGINE"
elif engine_ok "$ENGINE"; then
  ok "Python 环境已就绪：$ENGINE"
else
  info "创建/修复 Python 分析环境（首次约 1–2 GB）…"
  pkgs=(python=3.11 psutil pyyaml numpy scipy pandas matplotlib openpyxl
        seaborn mdanalysis mdtraj dssp)
  if ! "$MB" create -y -p "$ENGINE" -c "$CH_TUNA" "${pkgs[@]}"; then
    warn "清华镜像解析失败，改用官方 conda-forge 重试…"
    rm -rf "$ENGINE"
    "$MB" create -y -p "$ENGINE" -c "$CH_OFFICIAL" "${pkgs[@]}" \
      || fail "Python 分析环境创建失败"
  fi
  # PyMOL 单独装：失败时只影响自动出图，不影响模拟/分析
  info "安装 PyMOL（可选，失败只影响自动出图）…"
  "$MB" install -y -p "$ENGINE" -c "$CH_TUNA" pymol-open-source \
    || "$MB" install -y -p "$ENGINE" -c "$CH_OFFICIAL" pymol-open-source \
    || warn "PyMOL 安装失败：自动出图会跳过，模拟与数据不受影响"
  engine_ok "$ENGINE" || fail "Python 环境仍缺少依赖：$ENGINE"
  ok "Python 环境已就绪：$ENGINE"
fi

# ------------------------------------------------------------------ MPI GROMACS
if gmx_ok "$LEGACY/envs/md_mpi"; then
  GMXENV="$LEGACY/envs/md_mpi"
  ok "复用旧项目的 MPI 版 GROMACS：$GMXENV"
elif gmx_ok "$GMXENV"; then
  ok "MPI 版 GROMACS 已就绪：$GMXENV"
else
  info "创建 MPI + CUDA 版 GROMACS（下载约 2 GB）…"
  pkgs=("gromacs=2026.3=mpi_openmpi_cuda_*" openmpi)
  if ! CONDA_OVERRIDE_CUDA="${CONDA_OVERRIDE_CUDA:-12.0}" \
       "$MB" create -y -p "$GMXENV" -c "$CH_TUNA" "${pkgs[@]}"; then
    warn "清华镜像解析失败，改用官方 conda-forge 重试…"
    rm -rf "$GMXENV"
    CONDA_OVERRIDE_CUDA="${CONDA_OVERRIDE_CUDA:-12.0}" \
      "$MB" create -y -p "$GMXENV" -c "$CH_OFFICIAL" "${pkgs[@]}" \
      || fail "MPI 版 GROMACS 创建失败"
  fi
  gmx_ok "$GMXENV" || fail "gmx_mpi 自检未通过（不是外部 MPI 构建）"
  ok "MPI 版 GROMACS 已就绪：$GMXENV"
fi

# mpirun 必须存在
if [ ! -x "$GMXENV/bin/mpirun" ] && [ ! -x "$GMXENV/bin/mpiexec" ]; then
  warn "没找到 mpirun，尝试补装 openmpi…"
  "$MB" install -y -p "$GMXENV" -c "$CH_TUNA" openmpi \
    || "$MB" install -y -p "$GMXENV" -c "$CH_OFFICIAL" openmpi \
    || fail "mpirun 安装失败"
fi

# ------------------------------------------------------------------ 自检
PY="$ENGINE/bin/python"
GMX="$GMXENV/bin/gmx_mpi"
info "Python：$("$PY" -V 2>&1)"
info "GROMACS：$("$GMX" --version 2>&1 | grep -m1 'GROMACS version' || true)"
info "MPI：$("$GMX" --version 2>&1 | grep -m1 'MPI library' || true)"
info "GPU：$("$GMX" --version 2>&1 | grep -m1 'GPU support' || true)"

if command -v nvidia-smi >/dev/null 2>&1; then
  info "显卡：$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)"
else
  warn "WSL 里看不到 nvidia-smi：REMD 将以纯 CPU 运行（会慢很多）。"
  warn "请更新 Windows 侧 NVIDIA 驱动（≥550）并执行 wsl --update。"
fi

# 清单给界面适配层读；路径全部是 WSL 绝对路径
"$PY" - "$MANIFEST" "$ENV_ROOT" "$ENGINE" "$GMXENV" "$MAMBA_ROOT" \
       "$MB" "$WORKSPACE" <<'PY'
import json, os, sys, time
manifest, env_root, engine, gmxenv, mamba_root, mb, workspace = sys.argv[1:8]
d = {
    "schema": 1,
    "env_root": env_root,
    "engine_env": engine,
    "gmx_env": gmxenv,
    "python": os.path.join(engine, "bin", "python"),
    "gmx": os.path.join(gmxenv, "bin", "gmx_mpi"),
    "micromamba": mb,
    "mamba_root": mamba_root,
    "workspace": workspace,
    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
}
with open(manifest, "w", encoding="utf-8") as f:
    json.dump(d, f, ensure_ascii=False, indent=2)
print("  manifest:", manifest)
PY

ok "REMD 运行环境已就绪"
cat <<EOF

下一步：
  回到肽省心界面 → 第 5 页「REMD 运行环境」→ 点「检测环境」
  通过后点「开始运行」，整批任务会自动在 WSL2 中执行。

说明：
  - 本脚本不修改 Windows 原生环境，也不停止旧项目正在跑的任务。
  - 工作区仍在 Windows 目录，WSL 通过 /mnt 访问；大轨迹写入稍慢，
    但 GROMACS 计算本身在 WSL 内，GPU 由 Windows 驱动透传。
EOF
