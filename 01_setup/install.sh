#!/usr/bin/env bash
# ============================================================
# ITIM2_MD 环境安装脚本（macOS / WSL2-Linux 双平台，项目自包含，不改系统配置）
#
#   macOS      : conda-forge 的 CPU 版 gromacs
#   WSL2/Linux : conda-forge 的 CUDA 版 gromacs（nompi_cuda_*）+ conda 自带的
#                CUDA 运行时（libcublas/libcufft），**不需要**系统 CUDA 工具链。
#                GPU 由 Windows 侧的 NVIDIA 驱动经 WSL 透传（wsl 里 nvidia-smi 能看到卡）。
#
# 用法: bash 01_setup/install.sh
# ============================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export MAMBA_ROOT_PREFIX="$HERE/mamba"
BIN="$HERE/bin"; MAMBA="$BIN/micromamba"
CH="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"   # 国内加速镜像

# 0) 境外源需要代理时，取消下一行注释（本机系统代理端口 7890）
# export https_proxy=http://127.0.0.1:7890 http_proxy=http://127.0.0.1:7890

OS="$(uname -s)"; ARCH="$(uname -m)"
case "$OS-$ARCH" in
  Darwin-arm64)   PLAT="osx-arm64";   IS_MAC=1 ;;
  Darwin-x86_64)  PLAT="osx-64";      IS_MAC=1 ;;
  Linux-x86_64)   PLAT="linux-64";    IS_MAC=0 ;;
  Linux-aarch64)  PLAT="linux-aarch64"; IS_MAC=0 ;;
  *) echo "不支持的平台：$OS $ARCH"; exit 1 ;;
esac
echo "== 平台：$OS $ARCH  (conda 子目录 $PLAT) =="

# 1) micromamba：没有就取一个（WSL 全新建的机器走这条）
#    国内直连 micro.mamba.pm 常常只有几 KB/s，所以用 09_deploy/fetch_micromamba.sh
#    做「国内镜像 -> 官方源 -> GitHub 镜像」多源回退。
if [ ! -x "$MAMBA" ]; then
  FETCH="$HERE/../09_deploy/fetch_micromamba.sh"
  if [ -f "$FETCH" ]; then
    echo "== 获取 micromamba（${PLAT}）=="
    bash "$FETCH" --prefix "$HERE" --subdir "$PLAT" || true
  else
    echo "== 下载 micromamba（${PLAT}）=="
    mkdir -p "$BIN"
    TMP="$(mktemp -d)"
    curl -fsSL --connect-timeout 15 --max-time 600 --speed-limit 5000 --speed-time 30 \
         -o "$TMP/micromamba.tar.bz2" \
         "https://micro.mamba.pm/api/micromamba/$PLAT/latest" || true
    tar -xjf "$TMP/micromamba.tar.bz2" -C "$TMP" 2>/dev/null || true
    [ -f "$TMP/bin/micromamba" ] && cp "$TMP/bin/micromamba" "$MAMBA" && chmod +x "$MAMBA"
    find "$TMP" -mindepth 1 -delete 2>/dev/null || true
    rmdir "$TMP" 2>/dev/null || true
  fi
fi

if [ ! -x "$MAMBA" ]; then
  echo "✗ micromamba 不可用，无法继续。请重跑本脚本，或按 README 手工放入 $MAMBA" >&2
  exit 1
fi
"$MAMBA" --version

# 2) 创建环境
if [ "$IS_MAC" = 1 ]; then
  "$MAMBA" create -y -p "$HERE/envs/md" -c "$CH" \
    python=3.11 gromacs mdanalysis mdtraj dssp pymol-open-source openpyxl pdb2pqr \
    matplotlib numpy scipy pandas seaborn pyqt=5 pyyaml
else
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    echo "⚠ 没找到 nvidia-smi。GPU 版 GROMACS 需要 NVIDIA 驱动（WSL 里由 Windows 驱动透传）。"
    echo "  仍然继续安装；装完后请先确认 WSL 里 nvidia-smi 能看到显卡，再跑 GPU 计算。"
    echo "  Windows 侧：更新 NVIDIA 驱动（≥525，建议 ≥550），然后在新终端里执行 wsl --update。"
  else
    echo "== nvidia-smi 可见：$(bash -lc 'nvidia-smi --query-gpu=name,driver_version --format=csv,noheader' 2>/dev/null | head -1) =="
  fi
  # __cuda / __glibc 是"虚拟包"，正常由系统提供；这里给一个下限，
  # 让求解在驱动/glibc 还没就绪的机器上也能先把依赖算出来（不影响运行时行为）。
  CONDA_OVERRIDE_CUDA="${CONDA_OVERRIDE_CUDA:-12.0}" \
  CONDA_OVERRIDE_GLIBC="${CONDA_OVERRIDE_GLIBC:-2.35}" \
  "$MAMBA" create -y -p "$HERE/envs/md" -c "$CH" \
    python=3.11 "gromacs=2026.3=nompi_cuda_*" mdanalysis mdtraj dssp pymol-open-source openpyxl pdb2pqr \
    matplotlib numpy scipy pandas seaborn pyqt=5 pyyaml
fi

# 2.4) GUI 绑定 PySide6（v2.0，LGPL）。pip 安装：Qt6 插件自带在
# site-packages 内，避免与 conda 的 Qt5（pyqt，供 pymol 使用）插件目录互相覆盖。
echo "== 安装 PySide6（GUI 绑定，pip）=="
"$HERE/envs/md/bin/python" -m pip install --no-input "PySide6>=6.6" \
  || echo "⚠ PySide6 安装失败：图形界面将无法启动；可重跑本脚本或手动 pip install PySide6"

# 2.5) 安装项目自带的 IDP 力场（amber99sb-ildn + TIP4P-D）
if [ -f "$HERE/install_forcefields.sh" ]; then
  echo "== 安装 IDP 力场（amber99sb-ildn + TIP4P-D）=="
  bash "$HERE/install_forcefields.sh" || echo "⚠ IDP 力场安装失败；不影响默认 amber14sb 流程。"
fi

# 3) 版本快照
"$MAMBA" run -p "$HERE/envs/md" bash -lc '
  echo "== environment snapshot =="; date
  echo; echo "-- gmx --";   gmx --version | head -25
  echo; echo "-- python --"; python -V
  echo; echo "-- packages --"; python -c "import MDAnalysis,mdtraj,numpy,scipy;print(\"MDAnalysis\",MDAnalysis.__version__);print(\"mdtraj\",mdtraj.version.version);print(\"numpy\",numpy.__version__)"
  echo; echo "-- dssp --"; mkdssp --version || true
  echo; echo "-- pymol --"; python -c "import pymol; print(\"pymol ok\")" || true
' | tee "$HERE/environment.txt"

echo
echo "== 完成 =="
echo "下一步："
echo "  bash 04_md/build_system.sh      # 构建体系（建模→拓扑→加盒→溶剂化→加离子→EM）"
echo "  bash 04_md/daemon.sh start      # 后台开跑（Windows/WSL 里用 setsid 脱离终端）"
echo "  bash 04_md/status.sh            # 看进度"
