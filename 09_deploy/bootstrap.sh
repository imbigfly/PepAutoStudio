#!/usr/bin/env bash
# =============================================================================
#  肽省心（PepEase）—— 新机器一键环境搭建
#
#  用法：
#     bash 09_deploy/bootstrap.sh            # 按包名解析（跨平台通用，推荐）
#     bash 09_deploy/bootstrap.sh --exact    # 用钉死的包清单精确复现（仅限同平台）
#     bash 09_deploy/bootstrap.sh --cn       # 强制走国内清华镜像
#     bash 09_deploy/bootstrap.sh --proxy    # 走本机 7890 代理（境外源用）
#
#  说明：项目自包含，所有东西都装进 01_setup/ 目录，不碰系统环境。
# =============================================================================
set -euo pipefail

# 统一 UTF-8：Windows/WSL 上避免中文路径、中文日志、导出文件名乱码。
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
SETUP="$ROOT/01_setup"
ENV_PREFIX="$SETUP/envs/md"

# ------------------------------------------------- 前置检查：项目本体在不在？
# bootstrap.sh 只负责【装环境】，项目代码/文档/数据不包含在 09_deploy/ 里。
MISSING=()
for p in 08_gui/gui/schema.py 08_gui/app.py 00_docs 02_structure; do
  [ -e "$ROOT/$p" ] || MISSING+=("$p")
done
if [ ${#MISSING[@]} -gt 0 ]; then
  cat <<EOF
✗ 项目文件不完整，无法继续。

  bootstrap.sh 只负责装环境，不包含项目本体。当前缺少：
$(printf '    - %s\n' "${MISSING[@]}")

  正确做法：搬【整个项目目录】，而不是只拷 09_deploy/。
  在原机器上执行：  bash 09_deploy/make_bundle.sh
  把产出的 ITIM2_MD_portable_<日期>.tar.gz 整个解包到新机器，再跑本脚本。

  当前项目根目录：$ROOT
EOF
  exit 1
fi

MODE="names"
CHANNEL="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"
USE_PROXY=0

for arg in "$@"; do
  case "$arg" in
    --exact) MODE="exact" ;;
    --cn)    CHANNEL="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge" ;;
    --defaults) CHANNEL="conda-forge" ;;
    --proxy) USE_PROXY=1 ;;
    --force-recreate) FORCE_RECREATE=1 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "未知参数：${arg}（-h 看用法）" >&2; exit 2 ;;
  esac
done

# ---------------------------------------------------------------- 平台识别
OS="$(uname -s)"
ARCH="$(uname -m)"
case "$OS-$ARCH" in
  Darwin-arm64) PLATFORM="osx-arm64" ;;
  Darwin-x86_64) PLATFORM="osx-64" ;;
  Linux-x86_64) PLATFORM="linux-64" ;;
  Linux-aarch64|Linux-arm64) PLATFORM="linux-aarch64" ;;
  *) echo "✗ 不支持的平台：$OS-$ARCH" >&2; exit 1 ;;
esac

echo "=============================================="
echo " 肽省心 环境搭建"
echo "   平台      : $PLATFORM   ($OS / $ARCH)"
echo "   项目根目录: $ROOT"
echo "   安装位置  : $ENV_PREFIX"
echo "   安装方式  : $MODE"
echo "=============================================="
echo

if [ "$USE_PROXY" = "1" ]; then
  export https_proxy="http://127.0.0.1:7890"
  export http_proxy="http://127.0.0.1:7890"
  echo "· 已启用代理 $https_proxy"
fi

# ---------------------------------------------------------------- micromamba
# 优先用随项目打包的副本（离线可用，不依赖境外主机）；
# 如果那个副本是别的平台编译的、在本机跑不起来，再用多源回退脚本联网取。
MAMBA="$SETUP/bin/micromamba"

usable() { [ -x "$1" ] && "$1" --version >/dev/null 2>&1; }

# 解压 .tar.bz2 / .tar.gz。Ubuntu 精简镜像可能没装 bzip2，
# 这时 GNU tar -j 会直接失败；再用 python3 的 bz2 模块兜底。
extract_archive() {  # $1=压缩包 $2=目标目录
  tar -xjf "$1" -C "$2" 2>/dev/null && return 0
  tar -xzf "$1" -C "$2" 2>/dev/null && return 0
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$1" "$2" >/dev/null 2>&1 <<'PYX'
import bz2, gzip, sys, tarfile
src, dst = sys.argv[1], sys.argv[2]
fh = bz2.BZ2File(src, "rb") if src.endswith(".bz2") else gzip.open(src, "rb")
with tarfile.open(fileobj=fh, mode="r:") as tf:
    tf.extractall(dst)
PYX
    return $?
  fi
  return 1
}

if usable "$MAMBA"; then
  echo "· 使用项目自带的 micromamba：$MAMBA"
else
  # 先看有没有随包的压缩包（Windows 一键部署包会带一个 linux-64 的）
  for arc in "$SETUP/micromamba.tar.bz2" "$SETUP/micromamba.tar.gz"; do
    [ -f "$arc" ] || continue
    TMPD="$(mktemp -d)"
    if extract_archive "$arc" "$TMPD"; then
      echo "· 从随包压缩文件解出 micromamba：$arc"
      mkdir -p "$SETUP/bin"
      if [ -f "$TMPD/bin/micromamba" ]; then
        cp -f "$TMPD/bin/micromamba" "$MAMBA"; chmod +x "$MAMBA"
      elif [ -f "$TMPD/micromamba" ]; then
        cp -f "$TMPD/micromamba" "$MAMBA"; chmod +x "$MAMBA"
      fi
    else
      echo "  · 解不开 $arc（本机可能缺 bzip2）；改用其它方式"
    fi
    find "$TMPD" -mindepth 1 -delete 2>/dev/null; rmdir "$TMPD" 2>/dev/null
    usable "$MAMBA" && break
  done
fi

if ! usable "$MAMBA"; then
  # 先试国内镜像上的固定版本包：地址稳定，不需要解析 repodata，
  # 比 fetch_micromamba.sh 那条「先查仓库再下载」的链路更抗折腾。
  echo "· 从国内镜像直接下载 micromamba（$PLATFORM）…"
  mkdir -p "$SETUP"
  for u in \
    "https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge/$PLATFORM/micromamba-2.9.0-0.tar.bz2" \
    "https://mirrors.ustc.edu.cn/anaconda/cloud/conda-forge/$PLATFORM/micromamba-2.9.0-0.tar.bz2" \
  ; do
    TMPD="$(mktemp -d)"
    if curl -fL --connect-timeout 15 --max-time 900 -o "$TMPD/mm.tar.bz2" "$u" 2>/dev/null; then
      if extract_archive "$TMPD/mm.tar.bz2" "$TMPD"; then
        if [ -f "$TMPD/bin/micromamba" ]; then
          mkdir -p "$SETUP/bin"
          cp -f "$TMPD/bin/micromamba" "$MAMBA"
          chmod +x "$MAMBA"
        fi
      else
        echo "  · 下载成功但解压失败（本机缺 bzip2），继续试下一个源…"
      fi
    else
      echo "  · 下载失败：$u"
    fi
    find "$TMPD" -mindepth 1 -delete 2>/dev/null; rmdir "$TMPD" 2>/dev/null
    if usable "$MAMBA"; then break; fi
  done
fi

if ! usable "$MAMBA"; then
  echo "· 需要联网获取 micromamba（按 国内镜像 -> 官方源 -> GitHub 镜像 的顺序尝试）"
  if [ -f "$HERE/fetch_micromamba.sh" ]; then
    bash "$HERE/fetch_micromamba.sh" --prefix "$SETUP" --subdir "$PLATFORM" || true
  else
    mkdir -p "$SETUP/bin"
    TMPD="$(mktemp -d)"
    if curl -fsSL --connect-timeout 15 --max-time 600 --speed-limit 5000 --speed-time 30 \
         -o "$TMPD/mm.tar.bz2" "https://micro.mamba.pm/api/micromamba/$PLATFORM/latest" \
       && tar -xjf "$TMPD/mm.tar.bz2" -C "$TMPD"; then
      [ -f "$TMPD/bin/micromamba" ] && cp -f "$TMPD/bin/micromamba" "$MAMBA" && chmod +x "$MAMBA"
    fi
    find "$TMPD" -mindepth 1 -delete 2>/dev/null; rmdir "$TMPD" 2>/dev/null
  fi
fi

if usable "$MAMBA"; then
  echo "· micromamba 就绪：$("$MAMBA" --version 2>&1 | head -1)"
else
  cat >&2 <<EOF
  ✗ micromamba 获取失败。

  手动处理办法：
    1) 在能上网的机器上下载对应平台的 micromamba 压缩包
       （国内：https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge/ 里搜 micromamba）
    2) 放到本机：$SETUP/micromamba.tar.bz2
    3) 重新运行本脚本，会自动识别

  如果这台机器要走代理：
    export https_proxy=http://代理地址:端口 && bash $0
EOF
  exit 1
fi

export MAMBA_ROOT_PREFIX="$SETUP/mamba"
mkdir -p "$MAMBA_ROOT_PREFIX"

# ---------------------------------------------------------------- 已装则跳过
# 上一次安装中途失败时，envs/md 可能只建了一半（有目录、没有 gmx）。
# 这种残骸会让后面的 create 直接报 "prefix already exists"，先清掉再装。
if [ -d "$ENV_PREFIX" ] \
   && [ ! -x "$ENV_PREFIX/bin/gmx" ] \
   && [ ! -x "$ENV_PREFIX/bin.ARM_NEON_ASIMD/gmx" ]; then
  echo "· 发现上次未装完的残留环境，先清理：$ENV_PREFIX"
  chmod -R u+w "$ENV_PREFIX" 2>/dev/null || true
  rm -rf "$ENV_PREFIX"
fi

if [ -x "$ENV_PREFIX/bin/gmx" ] || [ -x "$ENV_PREFIX/bin.ARM_NEON_ASIMD/gmx" ]; then
  echo "· 检测到已存在的环境：$ENV_PREFIX"
  ans="n"
  if [ -t 0 ]; then
    read -r -p "  要删除并重建吗？[y/N] " ans || ans="n"
  fi
  if [ "${FORCE_RECREATE:-0}" = "1" ]; then ans="y"; fi
  ans_lc="$(printf '%s' "$ans" | tr '[:upper:]' '[:lower:]')"
  if [ "$ans_lc" != "y" ]; then
    echo "  （非交互模式，默认不重建；要重建请加 --force-recreate）"
    echo "· 跳过创建，直接做校验。"
    exec bash "$HERE/verify.sh"
  fi
  rm -rf "$ENV_PREFIX"
fi

# ---------------------------------------------------------------- 创建环境
echo
if [ "$MODE" = "exact" ]; then
  SPEC="$HERE/env.explicit.${PLATFORM}.txt"
  if [ ! -f "$SPEC" ]; then
    echo "✗ 找不到钉死清单 $SPEC" >&2
    echo "  该平台没有精确清单，请改用： bash $0 （按包名安装）" >&2
    exit 1
  fi
  echo "· 按钉死清单安装（$(grep -c 'http' "$SPEC") 个包）…"
  # 清单里写死了原机器的镜像地址，这里替换成当前选定的频道
  sed -E "s#https?://[^ ]+/conda-forge#${CHANNEL}#" "$SPEC" > "$SETUP/.explicit.tmp.txt"
  "$MAMBA" create -y -p "$ENV_PREFIX" --file "$SETUP/.explicit.tmp.txt"
  rm -f "$SETUP/.explicit.tmp.txt"
elif [ "$PLATFORM" = "linux-64" ] || [ "$PLATFORM" = "linux-aarch64" ]; then
  # Linux / WSL：装 conda-forge 的 CUDA 版 GROMACS（nompi_cuda_*）。
  # CUDA 运行时（libcublas/libcufft）由 conda 一起装，不需要系统 CUDA 工具链；
  # 显卡由 Windows 侧的 NVIDIA 驱动经 WSL 透传（WSL 里 nvidia-smi 能看到卡即可）。
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    echo "⚠ 没有找到 nvidia-smi：WSL 里需要 Windows 侧的 NVIDIA 驱动（≥525，建议 ≥550）+ wsl --update。"
    echo "  仍会继续安装；装完后先确认 nvidia-smi 能看到显卡，再跑 GPU 计算。"
  fi
  echo "· 按包名解析安装 GPU 版（这一步要下约 3 GB，视网速 5–40 分钟）…"
  create_env() {
    CONDA_OVERRIDE_CUDA="${CONDA_OVERRIDE_CUDA:-12.0}" \
    CONDA_OVERRIDE_GLIBC="${CONDA_OVERRIDE_GLIBC:-2.35}" \
    "$MAMBA" create -y -p "$ENV_PREFIX" -c "$CHANNEL" \
      python=3.11 \
      "gromacs=2026.3=nompi_cuda_*" mdanalysis mdtraj dssp pymol-open-source openpyxl pdb2pqr \
      matplotlib numpy scipy pandas seaborn psutil \
      pyqt=5 pyyaml
  }
  if ! create_env; then
    echo
    echo "⚠ 第一次安装中断了（多半是网络抖动）。已下载的包会保留，60 秒后自动重试一次…"
    sleep 60
    rm -rf "$ENV_PREFIX"
    create_env
  fi
else
  echo "· 按包名解析安装（这一步要下 2–3 GB，视网速 5–40 分钟）…"
  "$MAMBA" create -y -p "$ENV_PREFIX" -c "$CHANNEL" \
    python=3.11 \
    gromacs mdanalysis mdtraj dssp pymol-open-source openpyxl pdb2pqr \
    matplotlib numpy scipy pandas seaborn psutil \
    pyqt=5 pyyaml
fi

echo
echo "✓ 环境创建完成"

# v2.0：GUI 绑定 PySide6（LGPL）。走 pip 而不是 conda：pip 轮子把 Qt6 插件
# 自带在 site-packages 里，避免与 conda 的 Qt5（pyqt，供 pymol 使用）在
# $PREFIX/plugins 下同名插件互相覆盖。失败不阻止部署，verify.sh 会报出。
echo "· 安装 PySide6（GUI 绑定，pip）…"
if ! "$ENV_PREFIX/bin/python" -m pip install --no-input \
      -i https://pypi.tuna.tsinghua.edu.cn/simple \
      --trusted-host pypi.tuna.tsinghua.edu.cn "PySide6>=6.6"; then
  echo "  ! 清华 PyPI 失败，回退官方源…" >&2
  if ! "$ENV_PREFIX/bin/python" -m pip install --no-input "PySide6>=6.6"; then
    echo "  ! PySide6 安装失败：图形界面将无法启动。可重跑本脚本或手动安装：" >&2
    echo "    $ENV_PREFIX/bin/python -m pip install PySide6" >&2
  fi
fi

# v1.1 可选依赖：openpyxl 已随主环境安装；这里补齐 APBS 独立环境（Linux）
# 并做一次存在性检查。失败不阻止部署，报告会明确标注 APBS 未运行。
if [ -x "$SETUP/install_extras.sh" ]; then
  echo
  echo "· 检查 v1.1 可选依赖（APBS / Excel）…"
  bash "$SETUP/install_extras.sh" || echo "  ! 可选依赖未完全就绪（不影响主流程）"
fi

# 项目自带 IDP 力场（amber99sb-ildn + TIP4P-D）
if [ -f "$SETUP/install_forcefields.sh" ]; then
  echo
  echo "· 安装 IDP 力场（amber99sb-ildn + TIP4P-D）…"
  bash "$SETUP/install_forcefields.sh" || echo "  ! IDP 力场安装失败（不影响默认 amber14sb 流程）"
fi

exec bash "$HERE/verify.sh"
