#!/usr/bin/env bash
# =============================================================================
#  肽省心（PepEase）—— 打包成可搬到别的电脑的压缩包
#
#  用法：
#     bash 09_deploy/make_bundle.sh              # 只打代码+文档+已有结果（约 60 MB）
#     bash 09_deploy/make_bundle.sh --with-env   # 连环境一起打（3.5 GB，仅限同平台）
#     bash 09_deploy/make_bundle.sh -o /Volumes/U盘
#
#  默认**不含**环境（01_setup/envs 与包缓存），到新机器跑 bootstrap.sh 重建即可。
# =============================================================================
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
PARENT="$(cd "$ROOT/.." && pwd)"
NAME="$(basename "$ROOT")"

WITH_ENV=0
OUTDIR="$PARENT"
CHUNK_MB=400

while [ $# -gt 0 ]; do
  case "$1" in
    --with-env) WITH_ENV=1; shift ;;
    -o) OUTDIR="$2"; shift 2 ;;
    --split) CHUNK_MB="$2"; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

STAMP="$(date +%Y%m%d)"
if [ "$WITH_ENV" = "1" ]; then
  TARBALL="$OUTDIR/${NAME}_full_${STAMP}.tar.gz"
else
  TARBALL="$OUTDIR/${NAME}_portable_${STAMP}.tar.gz"
fi

# ------------------------------------------------------------------ 清单
INCLUDE=(
  1_打包.sh
  2_安装.sh
  3_打包Windows部署包.sh
  00_docs
  01_setup/install.sh
  01_setup/install_extras.sh
  01_setup/install_forcefields.sh
  01_setup/environment.txt
  02_structure
  03_system
  04_md
  05_analysis
  06_figures
  07_report
  08_gui
  09_deploy
  tools
)

# 注意：**不打包** 01_setup/bin/micromamba —— 它是原机器的二进制（macOS 版在
# Windows/WSL 上跑不起来）。目标机器上跑 09_deploy/bootstrap.sh 会自动下载
# 本平台对应的 micromamba。

EXCLUDES=(
  --exclude='.DS_Store'
  --exclude='__pycache__'
  --exclude='*.pyc'
  --exclude='#*#'
  --exclude='*.egg-info'
  --exclude='_archive*'
  --exclude='_upgrade_backup_*'
  --exclude='_test_run_done'
  --exclude='_test_run'
  --exclude='_test_config.yaml'
  --exclude='shots/*.png.bak'
  --exclude='.git'
  --exclude='logs'
  --exclude='runs'
  --exclude='*/runs/*'
  --exclude='01_setup/envs'
  --exclude='01_setup/mamba'
  --exclude='08_gui/_backup*'
  --exclude='08_gui/*.app'
  --exclude='08_gui/build'
  --exclude='*.xtc'
  --exclude='*.trr'
  --exclude='*.cpt'
  --exclude='*.edr'
)

if [ "$WITH_ENV" = "1" ]; then
  INCLUDE+=(01_setup/envs 01_setup/mamba)
  # 完整包必须真正包含运行环境；同时带上同平台的 .app 启动器。
  # 默认 portable 包仍会排除这几项，方便跨平台迁移后在目标机重建。
  KEEP_EXCLUDES=()
  for item in "${EXCLUDES[@]}"; do
    case "$item" in
      --exclude='01_setup/envs'|--exclude='01_setup/mamba'|--exclude='08_gui/*.app')
        ;;
      *) KEEP_EXCLUDES+=("$item") ;;
    esac
  done
  EXCLUDES=("${KEEP_EXCLUDES[@]}")
  echo "⚠️  含环境模式：只能在【同 OS 同 CPU 架构】的机器上用（当前是 $(uname -s)/$(uname -m)）。"
  echo "   macOS -> Windows/WSL 属于跨平台，绝对不能用这个模式（CUDA 版 GROMACS 架构不同），"
  echo "   请改用默认模式 + 目标机器上跑 09_deploy/bootstrap.sh 重建（约 3 GB，5–40 分钟）。"
  echo
fi

echo "=============================================="
echo " 打包 肽省心（PepEase）"
echo "   源目录 : $ROOT"
echo "   输出   : $TARBALL"
echo "   含环境 : $([ "$WITH_ENV" = "1" ] && echo 是 || echo 否)"
echo "=============================================="
echo

# 只保留实际存在的条目
PRESENT=()
for p in "${INCLUDE[@]}"; do
  [ -e "$ROOT/$p" ] && PRESENT+=("$p") || echo "  · 跳过（不存在）：$p"
done

# 写一份清单进包
MAN="$ROOT/09_deploy/BUNDLE_MANIFEST.txt"
{
  echo "肽省心（PepEase）—— 迁移包清单"
  echo "打包时间 : $(date '+%Y-%m-%d %H:%M:%S %Z')"
  echo "来源机器 : $(uname -s) $(uname -m)  ($(sw_vers -productVersion 2>/dev/null || echo n/a))"
  echo "是否含环境: $([ "$WITH_ENV" = "1" ] && echo 是 || echo 否)"
  echo
  echo "包内目录："
  for p in "${PRESENT[@]}"; do printf '  %s\n' "$p"; done
  echo
  echo "在目标机器上："
  echo "  1) tar -xzf $(basename "$TARBALL")"
  echo "  2) cd $NAME && bash 09_deploy/bootstrap.sh"
  echo "  3) cd 08_gui && ./run_gui.sh"
  echo
  echo "如果是 Windows，最省事的做法："
  echo "  0) 在 Mac 上跑 bash 3_打包Windows部署包.sh，把生成的文件夹拷到 Windows"
  echo "  1) 解压后双击「一键部署.cmd」，剩下的全自动（解包/装环境/自检/建快捷方式）"
  echo
  echo "如果是 Windows 手工做（等效于上面自动流程）："
  echo "  0) 项目务必放在 WSL 的 ext4 里（~/ITIM2_MD），不要放 /mnt/c（IO 慢 10 倍以上）"
  echo "     tar -xzf $(basename "$TARBALL") -C ~ && cd ~/$NAME"
  echo "  1) 先确认 WSL 里 nvidia-smi 能看到显卡；再 bash 09_deploy/bootstrap.sh"
  echo "  2) cd 08_gui && ./run_gui.sh"
  echo "  3)（可选）Windows 桌面快捷方式："
  echo "     wsl.exe -d <发行版> -- bash -lc \"cd ~/$NAME/08_gui && ./run_gui.sh\""
} > "$MAN"

echo
# 记下这次打包的时间（写进 08_gui/BUILD_INFO.json）。
# 界面标题栏与设计稿都会显示它，目标机器上一看就知道这份界面是什么时候打的包。
if [ -f "$ROOT/08_gui/gui/build_stamp.py" ]; then
  PY_BOOT="python3"
  [ -x "$ROOT/01_setup/envs/md/bin/python" ] && PY_BOOT="$ROOT/01_setup/envs/md/bin/python"
  STAMP_OUT="$(PYTHONPATH="$ROOT/08_gui" "$PY_BOOT" -c \
      "from gui.build_stamp import write_build_info; v,t=write_build_info(); print(v,t)" \
      2>/dev/null || true)"
  if [ -n "$STAMP_OUT" ]; then
    echo "· 界面版本 / 打包时间：$STAMP_OUT"
  else
    echo "· 提示：没能写入界面打包时间戳（不影响打包）"
  fi
fi

echo "· 正在打包（默认不含环境，约 60 MB，几十秒）…"
# macOS 的 bsdtar 默认会把 com.apple.* 扩展属性写进归档，Linux 解包时
# GNU tar 会逐条警告 "Ignoring unknown extended header keyword"。
TAR_XATTR=""
if tar --version 2>/dev/null | grep -qi 'bsdtar'; then
  TAR_XATTR="--no-xattrs"
fi
tar $TAR_XATTR -czf "$TARBALL" -C "$PARENT" \
  "${EXCLUDES[@]}" \
  "${PRESENT[@]/#/$NAME/}"

SIZE="$(du -h "$TARBALL" | cut -f1)"
echo
echo "✓ 打包完成：$TARBALL  ($SIZE)"
echo

# 需要就切分（方便拷进 U 盘 / 网盘单文件限制）
if [ "$CHUNK_MB" -gt 0 ]; then
  BYTES=$(stat -f%z "$TARBALL" 2>/dev/null || stat -c%s "$TARBALL")
  if [ "$BYTES" -gt $((CHUNK_MB * 1024 * 1024)) ]; then
    echo "· 体积超过 ${CHUNK_MB} MB，自动切分…"
    rm -f "${TARBALL}.part"*
    split -b "${CHUNK_MB}m" "$TARBALL" "${TARBALL}.part"
    rm -f "$TARBALL"
    echo "  切分完成，共 $(ls "${TARBALL}.part"* | wc -l | tr -d ' ') 个分片"
    echo "  目标机器上先合并： cat $(basename "$TARBALL").part* > $(basename "$TARBALL")"
  fi
fi

echo
echo "目标机器上的操作："
echo "  tar -xzf $(basename "$TARBALL")"
echo "  cd $NAME"
echo "  bash 09_deploy/bootstrap.sh      # 装环境（约 5–40 分钟）"
echo "  cd 08_gui && ./run_gui.sh        # 打开界面"
echo
echo "Windows / WSL2（GPU）：项目放 WSL 的 ~/ 下（不要放 /mnt/c），"
echo "  在 WSL 里跑 bootstrap.sh 与 ./run_gui.sh；界面由 WSLg 显示。"
