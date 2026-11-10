#!/usr/bin/env bash
# =====================================================================
# setup_remd_wsl.sh —— 在 WSL 里为 REMD 准备「MPI + CUDA」版 GROMACS
#
# 背景：Windows 原生无法跑 REMD（GROMACS 要 MPI 3.0+，微软 MS-MPI 只有 2.0）。
# 但 WSL 里可以装 conda-forge 的 mpi_openmpi_cuda 构建，显卡照样透传。
#
# 做三件事：
#   1. 用项目自带的 micromamba 建 envs/md_mpi（gromacs 2026.3 MPI+CUDA + openmpi）
#   2. 自检：gmx_mpi --version 必须显示 MPI library 且 GPU support: CUDA
#   3. 把项目 config.yaml 的 runtime.gmx_path 指向该 gmx_mpi，并重新生成 run_meta
#
# 用法：bash setup_remd_wsl.sh [项目根]
#   默认项目根 ~/ITIM2_MD
# =====================================================================
set -euo pipefail

ROOT="${1:-$HOME/ITIM2_MD}"
# 参数可能从 Windows 侧传入字面量 "~/ITIM2_MD"（引号阻止了展开），这里兜底
case "$ROOT" in
    "~/"*) ROOT="$HOME/${ROOT#\~/}" ;;
    "~")   ROOT="$HOME" ;;
esac
CH_TUNA="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"
CH_OFFICIAL="conda-forge"

info() { printf '\033[36m[REMD]\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m[REMD] [完成]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[REMD] [注意]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[REMD] [失败]\033[0m %s\n' "$*" >&2; exit 1; }

# ---- 0) 基本检查 ----
[ -f "$ROOT/04_md/run_meta.json" ] || fail "这不是老版本项目目录（找不到 04_md/run_meta.json）：$ROOT"
[ -f "$ROOT/08_gui/config.yaml" ] || fail "找不到 08_gui/config.yaml：$ROOT"
info "项目：$ROOT"

if command -v nvidia-smi >/dev/null 2>&1; then
    info "显卡：$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)"
else
    warn "WSL 里看不到 nvidia-smi：REMD 将以纯 CPU 运行（会慢很多）。"
    warn "  Windows 侧请更新 NVIDIA 驱动（≥550）并在新终端执行 wsl --update。"
fi

# ---- 1) micromamba ----
MB="$ROOT/01_setup/bin/micromamba"
if [ ! -x "$MB" ]; then
    info "项目里没有 micromamba，自动下载…"
    mkdir -p "$ROOT/01_setup/bin"
    url="https://micro.mamba.pm/api/micromamba/linux-64/latest"
    tmp="$ROOT/01_setup/.micromamba.tar.bz2"
    curl -L --fail --retry 3 -o "$tmp" "$url" || fail "micromamba 下载失败"
    mkdir -p "$ROOT/01_setup/.mmx"
    tar -xjf "$tmp" -C "$ROOT/01_setup/.mmx"
    cand=$(find "$ROOT/01_setup/.mmx" -name micromamba -type f | head -1)
    [ -n "$cand" ] || fail "解压后找不到 micromamba"
    cp "$cand" "$MB" && chmod +x "$MB"
    rm -rf "$tmp" "$ROOT/01_setup/.mmx"
fi
ok "micromamba：$MB"

ENV="$ROOT/01_setup/envs/md_mpi"
export MAMBA_ROOT_PREFIX="$ROOT/01_setup/mamba"

# ---- 2) 创建/修复 md_mpi 环境 ----
need_create=1
if [ -x "$ENV/bin/gmx_mpi" ]; then
    ver_out=$("$ENV/bin/gmx_mpi" --version 2>&1 || true)
    if echo "$ver_out" | grep -q "MPI library"; then
        if echo "$ver_out" | grep -qi "thread_mpi\|built-in"; then
            warn "已有 md_mpi 但是 thread_mpi 构建，重建…"
            rm -rf "$ENV"
        else
            need_create=0
            ok "md_mpi 已就绪（$(echo "$ver_out" | grep -m1 'GROMACS version' || true)）"
        fi
    fi
fi

if [ "$need_create" = 1 ]; then
    info "创建 md_mpi 环境（MPI + CUDA 版 GROMACS 2026.3 + OpenMPI，下载约 2GB）…"
    pkgs=( "gromacs=2026.3=mpi_openmpi_cuda_*" openmpi )
    # CUDA 是"虚拟包"，给个下限让求解在驱动信息不全时也能算依赖
    if ! CONDA_OVERRIDE_CUDA="${CONDA_OVERRIDE_CUDA:-12.0}" \
         "$MB" create -y -p "$ENV" -c "$CH_TUNA" "${pkgs[@]}"; then
        warn "清华镜像解析失败，改用官方 conda-forge 重试…"
        rm -rf "$ENV"
        CONDA_OVERRIDE_CUDA="${CONDA_OVERRIDE_CUDA:-12.0}" \
            "$MB" create -y -p "$ENV" -c "$CH_OFFICIAL" "${pkgs[@]}" \
            || fail "md_mpi 环境创建失败"
    fi
fi

# ---- 3) 自检：MPI 与 CUDA 必须都在 ----
GMX_MPI="$ENV/bin/gmx_mpi"
[ -x "$GMX_MPI" ] || fail "环境里没有 gmx_mpi：$GMX_MPI"
ver=$("$GMX_MPI" --version 2>&1 || true)
mpi_line=$(echo "$ver" | grep -m1 "MPI library" || true)
gpu_line=$(echo "$ver" | grep -m1 "GPU support" || true)
info "MPI library: ${mpi_line:-（未报告）}"
info "GPU support: ${gpu_line:-（未报告）}"

if echo "$mpi_line" | grep -qi "thread_mpi\|built-in"; then
    fail "当前构建仍是内置 thread_mpi，REMD 无法运行"
fi
if ! echo "$gpu_line" | grep -qi "CUDA"; then
    warn "这个 gmx_mpi 没有 CUDA：REMD 会以 CPU 运行。"
fi

# ---- 4) 让项目用上这个 gmx_mpi ----
PY="$ROOT/01_setup/envs/md/bin/python"
[ -x "$PY" ] || PY="python3"
info "写入 runtime.gmx_path → $GMX_MPI"
"$PY" - "$ROOT" "$GMX_MPI" <<'PYEOF'
import os, sys
root, gmx = sys.argv[1], sys.argv[2]
p = os.path.join(root, "08_gui", "config.yaml")
try:
    import yaml
except ImportError:
    sys.exit("缺少 pyyaml：%s" % p)
with open(p, encoding="utf-8") as f:
    d = yaml.safe_load(f) or {}
d["runtime.gmx_path"] = gmx
with open(p, "w", encoding="utf-8") as f:
    yaml.safe_dump(d, f, allow_unicode=True, sort_keys=False, indent=2)
print("  config.yaml 已更新")
PYEOF

info "重新生成 run_meta.json…"
( cd "$ROOT" && "$PY" tools/mdconfig.py --config 08_gui/config.yaml --root "$ROOT" | tail -2 )

ok "REMD 运行环境已就绪"
cat <<EOF

下一步（在 WSL 里）：
  cd $ROOT
  bash 04_md/daemon.sh start      # 后台开跑（REMD 会用上面这个 gmx_mpi）
  bash 04_md/status.sh            # 看进度

说明：
  - REMD 的 16 个副本共享一张显卡，比普通任务吃显存；若 GPU 相关报错，
    把界面「计算设备」设为「强制 CPU」，或减少副本数。
  - 这个设置只影响 WSL 里的老项目；Windows 原生副本的 REMD 已被关闭。
EOF
