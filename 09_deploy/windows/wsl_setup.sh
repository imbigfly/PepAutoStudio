#!/usr/bin/env bash
# =============================================================================
#  ITIM-2 分子模拟 —— Windows(WSL2) 一键部署 · WSL 内执行部分
#
#  由 一键部署.cmd / deploy.ps1 自动调用；也可以在 WSL 终端里手动跑。
#
#  用法（WSL 内）：
#     bash wsl_setup.sh <tar.gz 的 WSL 路径> [安装目录] [选项]
#
#  选项：
#     --force-extract   安装目录已存在时，仍然重新解包（覆盖代码，不动结果）
#     --no-bench        跳过 GPU 基准测试
#     --dry-run         只做体检 + 解包 + 准备 micromamba，不装环境（试运行）
#
#  例：
#     bash wsl_setup.sh /mnt/c/Users/me/Desktop/kit/ITIM2_MD_portable_20261010.tar.gz
# =============================================================================
set -uo pipefail

TARBALL="${1:-}"
TARGET=""
FORCE_EXTRACT=0
DO_BENCH=1
DRY_RUN=0
for a in "$@"; do
  case "$a" in
    --force-extract) FORCE_EXTRACT=1 ;;
    --no-bench)      DO_BENCH=0 ;;
    --dry-run)       DRY_RUN=1 ;;
    --help|-h)       sed -n '2,20p' "$0"; exit 0 ;;
    "")              ;;
    -*)              echo "✗ 未知选项：$a" >&2
                     echo "  （部署包可能不是最新版，请在 Mac 上重新执行 bash 3_打包Windows部署包.sh）" >&2
                     exit 2 ;;
    *)               [ -z "$TARGET" ] && [ "$a" != "$TARBALL" ] && TARGET="$a" ;;
  esac
done
# 允许 -InstallDir "~/xxx" 这种写法（单引号里的 ~ 不会被 bash 展开）
case "$TARGET" in
  "~")     TARGET="$HOME" ;;
  "~/"*)   TARGET="$HOME/${TARGET#\~/}" ;;
esac
[ -z "$TARGET" ] && TARGET="$HOME/ITIM2_MD"

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

sec()  { printf '\n\033[36m━━ %s ━━\033[0m\n' "$1"; }
ok()   { printf '   \033[32m✓\033[0m %s\n' "$1"; }
warn() { printf '   \033[33m!\033[0m %s\n' "$1"; }
inf()  { printf '   · %s\n' "$1"; }
die()  { printf '\n\033[31m✗ %s\033[0m\n' "$1" >&2; exit 1; }

printf '\033[1m\n==============================================\n'
printf ' ITIM-2 分子模拟 · Windows/WSL2 一键部署\n'
printf '==============================================\033[0m\n'

# =============================================================== 1 环境体检
sec "1/6 环境体检"

if ! grep -qi microsoft /proc/version 2>/dev/null; then
  warn "当前不像是在 WSL 里（/proc/version 没有 microsoft 标记）。"
  warn "如果不是 WSL，请改用： bash 09_deploy/bootstrap.sh"
fi

KERNEL="$(uname -r)"
GLIBC="$(ldd --version 2>/dev/null | head -1 | awk '{print $NF}')"
CORES="$(nproc 2>/dev/null || echo '?')"
MEMGB="$(awk '/MemTotal/{printf "%.0f", $2/1048576}' /proc/meminfo 2>/dev/null || echo '?')"
ok "系统：$(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || uname -s)  内核 $KERNEL"
ok "CPU：$CORES 线程   内存：${MEMGB} GB   glibc：${GLIBC:-?}"

FREE_KB="$(df -Pk "$(dirname "$TARGET")" 2>/dev/null | awk 'NR==2{print $4}')"
[ -z "$FREE_KB" ] && FREE_KB="$(df -Pk "$HOME" | awk 'NR==2{print $4}')"
FREE_GB="$((FREE_KB / 1024 / 1024))"
if [ "$FREE_GB" -lt 8 ]; then
  warn "可用磁盘只有 ${FREE_GB} GB。装环境约 4 GB + 项目约 1 GB，建议至少留 10 GB。"
else
  ok "可用磁盘：${FREE_GB} GB（够用）"
fi

GPU_OK=0
if command -v nvidia-smi >/dev/null 2>&1; then
  GPU_INFO="$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>/dev/null | head -1)"
  if [ -n "$GPU_INFO" ]; then
    GPU_OK=1
    ok "GPU：$GPU_INFO"
  else
    warn "找到了 nvidia-smi 但查不到显卡信息；会先按 CPU 装，之后可重跑本脚本。"
  fi
else
  warn "没有 nvidia-smi —— WSL 里看不到显卡。"
  inf "处理办法（Windows 侧）："
  inf "  1) 装 NVIDIA 驱动（版本 ≥ 550，GeForce/RTX 系列用 Game Ready 或 Studio 都行）"
  inf "  2) 管理员 PowerShell 执行： wsl --update"
  inf "  3) 关掉所有 WSL 窗口后重开，再跑 nvidia-smi"
  warn "现在仍然继续安装（GPU 版 GROMACS 装好后，等驱动就位即可用）。"
fi

if [ ! -f "$TARBALL" ]; then
  die "找不到项目压缩包：${TARBALL:-（未提供）}
   请确认部署包里的 ITIM2_MD_portable_*.tar.gz 和 一键部署.cmd 在同一个文件夹。"
fi

# =============================================================== 2 解包
sec "2/6 解包项目到 $TARGET"

if [ -e "$TARGET" ] && [ -f "$TARGET/09_deploy/bootstrap.sh" ] && [ "$FORCE_EXTRACT" = "0" ]; then
  ok "安装目录已存在且看起来是完整项目，跳过解包"
  inf "（想强制用压缩包覆盖代码，请加 --force-extract）"
else
  PARENT="$(dirname "$TARGET")"
  mkdir -p "$PARENT" || die "无法创建目录：$PARENT"
  TMPX="$(mktemp -d "$PARENT/.itim2_unpack.XXXXXX")" || die "无法在 $PARENT 下建临时目录"

  inf "正在解包（约 1–2 分钟）…"
  if ! tar -xzf "$TARBALL" -C "$TMPX"; then
    find "$TMPX" -mindepth 1 -delete 2>/dev/null; rmdir "$TMPX" 2>/dev/null
    die "解包失败：${TARBALL}（压缩包可能不完整，重新拷一次试试）"
  fi

  N="$(ls -1A "$TMPX" | wc -l | tr -d ' ')"
  if [ "$N" = "1" ]; then SRC="$TMPX/$(ls -1A "$TMPX" | head -1)"; else SRC="$TMPX"; fi

  if [ -e "$TARGET" ]; then
    warn "目标目录已存在，先备份到 ${TARGET}.bak.$(date +%Y%m%d_%H%M%S)"
    mv "$TARGET" "${TARGET}.bak.$(date +%Y%m%d_%H%M%S)" || die "备份旧目录失败"
  fi
  mv "$SRC" "$TARGET" || die "移动到 $TARGET 失败"
  [ "$SRC" != "$TMPX" ] && { find "$TMPX" -mindepth 1 -delete 2>/dev/null; rmdir "$TMPX" 2>/dev/null; }
  ok "已解包到 $TARGET"
fi

[ -f "$TARGET/09_deploy/bootstrap.sh" ] || die "解包后的目录不完整（缺少 09_deploy/bootstrap.sh）"

# 顺手把项目里带的 Windows 部署脚本也更新一份到安装目录
if [ -d "$SELF_DIR" ] && [ "$SELF_DIR" != "$TARGET/09_deploy/windows" ]; then
  mkdir -p "$TARGET/09_deploy/windows"
  for f in "$SELF_DIR"/*; do
    [ -f "$f" ] && cp -f "$f" "$TARGET/09_deploy/windows/" 2>/dev/null
  done
fi

# =============================================================== 3 micromamba
sec "3/6 准备 micromamba"

MM="$TARGET/01_setup/bin/micromamba"
if [ -x "$MM" ] && "$MM" --version >/dev/null 2>&1; then
  ok "已就位：$MM ($("$MM" --version 2>&1 | head -1))"
else
  KIT_MM="$SELF_DIR/micromamba-linux-64.tar.bz2"
  if [ -f "$KIT_MM" ]; then
    inf "使用部署包里自带的 micromamba（离线，不需要联网下载）"
    mkdir -p "$TARGET/01_setup/bin"
    cp -f "$KIT_MM" "$TARGET/01_setup/micromamba.tar.bz2"
    ok "已放置 01_setup/micromamba.tar.bz2，安装脚本会自动解出"
  else
    inf "部署包没带 micromamba，安装脚本会联网下载（需要能访问 micro.mamba.pm）"
  fi
fi

if [ "$DRY_RUN" = "1" ]; then
  sec "试运行结束"
  ok "体检 / 解包 / micromamba 三步都正常"
  inf "项目已就位：$TARGET"
  inf "去掉 --dry-run 重跑即可继续安装环境"
  exit 0
fi

# =============================================================== 4 装环境
sec "4/6 安装运行环境（下载约 3 GB，视网速 5–40 分钟，请勿关闭窗口）"

inf "执行： bash 09_deploy/bootstrap.sh"
printf '\n'
( cd "$TARGET" && bash 09_deploy/bootstrap.sh )
BOOT_RC=$?

if [ "$BOOT_RC" != "0" ]; then
  printf '\n'
  die "环境安装/自检没有通过（退出码 ${BOOT_RC}）。
   常见原因：
     · 网络中断 → 重新跑一次 一键部署.cmd 即可续装（已下载的包会复用）
     · 磁盘不足 → 至少留 10 GB
     · 详见上面标 ✗ 的那几行"
fi

# =============================================================== 5 结论
sec "5/6 确认 GPU 能力"

ENV_PREFIX="$TARGET/01_setup/envs/md"
GMX="$ENV_PREFIX/bin/gmx"
[ -x "$GMX" ] || GMX="$ENV_PREFIX/bin.ARM_NEON_ASIMD/gmx"

GPU_SUPPORT=0
if [ -x "$GMX" ] && "$GMX" --version 2>/dev/null | grep -q "GPU support: *CUDA"; then
  GPU_SUPPORT=1
  ok "GROMACS 是 CUDA 版本：$("$GMX" --version 2>/dev/null | awk '/GROMACS version/{print $3}')"
else
  warn "GROMACS 没编译 CUDA 支持（或没找到 gmx）—— 会走纯 CPU。"
fi

if [ "$GPU_SUPPORT" = "1" ] && [ "$GPU_OK" = "1" ]; then
  ok "结论：这台机器可以跑 GPU 加速（mdrun 会自动加 -nb gpu -pme gpu -bonded gpu -update gpu）"
elif [ "$GPU_SUPPORT" = "1" ]; then
  warn "结论：GROMACS 支持 GPU，但 WSL 现在看不到显卡 —— 装好驱动后重跑本脚本即可。"
else
  warn "结论：暂时按纯 CPU 跑。"
fi

# =============================================================== 6 GPU 基准
if [ "$DO_BENCH" = "1" ] && [ "$GPU_SUPPORT" = "1" ] && [ "$GPU_OK" = "1" ]; then
  sec "6/6 GPU 基准测试（约 1–3 分钟，纯测速度，不产生正式数据）"
  BENCH="$(mktemp -d "$HOME/.itim2_bench.XXXXXX")"
  NTHREAD="$(nproc 2>/dev/null || echo 4)"
  [ "$NTHREAD" -gt 4 ] && NTHREAD=4

  inf "用项目自带的体系生成一个 20 ps 的测试任务…"
  if ( cd "$TARGET/03_system" && "$GMX" grompp \
        -f "$TARGET/04_md/mdp/nvt.mdp" -c em.gro -p topol.top \
        -o "$BENCH/bench.tpr" -maxwarn 2 > "$BENCH/grompp.log" 2>&1 ); then

    inf "开始跑（-nsteps 10000 = 20 ps，GPU）…"
    START=$(date +%s)
    if "$GMX" mdrun -s "$BENCH/bench.tpr" -deffnm "$BENCH/bench" \
         -nb gpu -pme gpu -pmefft gpu -bonded gpu -update gpu \
         -ntmpi 1 -ntomp "$NTHREAD" -nsteps 10000 -noconfout \
         > "$BENCH/mdrun.log" 2>&1; then
      ELAPSED=$(( $(date +%s) - START ))
      [ "$ELAPSED" -lt 1 ] && ELAPSED=1
      # 20 ps / 秒数 -> ns/day
      NSPD="$(awk -v e="$ELAPSED" 'BEGIN{printf "%.1f", 0.020*86400/e}')"
      ok "GPU 基准：20 ps 用了 ${ELAPSED} 秒  →  约 ${NSPD} ns/day"
      inf "按这个速度，4 × 100 ns（共 400 ns）大约需要 $(awk -v s="$NSPD" 'BEGIN{printf "%.1f", 400/s*24}') 小时"
      inf "参考：Mac(CPU) 单条约 21 ns/day"
    else
      warn "GPU 基准没跑起来，日志尾部："
      tail -n 12 "$BENCH/mdrun.log" 2>/dev/null | sed 's/^/     /'
      inf "不影响使用；正式开跑后第 7 页会显示真实速度。"
    fi
  else
    warn "grompp 生成测试任务失败（不影响使用），日志尾部："
    tail -n 8 "$BENCH/grompp.log" 2>/dev/null | sed 's/^/     /'
  fi
  find "$BENCH" -mindepth 1 -delete 2>/dev/null; rmdir "$BENCH" 2>/dev/null
else
  sec "6/6 GPU 基准测试"
  inf "跳过（GPU 尚未就绪，或加了 --no-bench）"
fi

# =============================================================== 汇总
cat <<EOF

$(printf '\033[1m')==============================================$(printf '\033[0m')
$(printf '\033[32m 部署完成$(printf '\033[0m'))
$(printf '\033[1m')==============================================$(printf '\033[0m')
 项目位置 : $TARGET
 界面程序 : $TARGET/08_gui/run_gui.sh

 日常操作（在 WSL 终端里）：
   cd $TARGET
   bash 04_md/status.sh            # 看进度
   bash 04_md/daemon.sh start      # 后台开跑
   bash 04_md/pause.sh             # 暂停
   bash 04_md/resume.sh            # 继续
   bash 04_md/stop.sh              # 停止
   $TARGET/08_gui/run_gui.sh       # 打开图形界面

 Windows 桌面上的快捷方式已经建好，双击即可打开界面：
   · ITIM-2 分子模拟配置台
   · ITIM-2 后台开跑

 建议先做一次「快速测试」验证全链路，再正式开跑 400 ns。
EOF
