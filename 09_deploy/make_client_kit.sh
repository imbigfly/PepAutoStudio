#!/usr/bin/env bash
# =====================================================================
# make_client_kit.sh —— 打「客户升级包」（在开发机 macOS 上执行）
#
# 场景：客户机器上装着 v1.x（WSL 部署），任务做到一半。把本脚本产出的
# zip 发给客户（微信/U 盘均可，约 60 MB），客户解压后双击「一键升级.cmd」，
# 脚本自动：停老任务(写检查点) → 装 v2.0 原生环境(客户机需联网) →
# 迁移老项目(含半程轨迹) → 打开新界面。
#
# 用法：
#   bash 09_deploy/make_client_kit.sh
#   bash 09_deploy/make_client_kit.sh --cuda-bin <已构建的 bin.CUDA_AVX2_256 目录>
#       （可选：把 Windows CUDA 版 GROMACS 一起打进包，客户机免编译直接 GPU）
# =====================================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
CUDA_BIN=""
if [ "${1:-}" = "--cuda-bin" ] && [ -n "${2:-}" ]; then CUDA_BIN="$2"; fi

PY="$ROOT/01_setup/envs/md/bin/python"
[ -x "$PY" ] || PY="python3"
BUILD="$ROOT/build/client_kit"
PAYLOAD="$BUILD/payload"
DIST="$ROOT/09_deploy/dist"

info() { printf '\033[36m[升级包]\033[0m %s\n' "$*"; }
fail()  { printf '\033[31m[失败]\033[0m %s\n' "$*" >&2; exit 1; }

VERSION="$("$PY" - "$ROOT/08_gui" <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
from gui import __version__ as v
print(v)
PYEOF
)"
NAME="肽省心_${VERSION}客户升级包"
info "版本 $VERSION"

# ---------------------------------------------------------------- 1. 载荷
info "收集代码载荷（不含 git / runtime / 用户数据）…"
rm -rf "$BUILD"
mkdir -p "$PAYLOAD"

cp -R "$ROOT/tools" "$PAYLOAD/tools"
cp -R "$ROOT/08_gui/gui" "$PAYLOAD/08_gui/gui" 2>/dev/null || { mkdir -p "$PAYLOAD/08_gui"; cp -R "$ROOT/08_gui/gui" "$PAYLOAD/08_gui/gui"; }
mkdir -p "$PAYLOAD/08_gui" "$PAYLOAD/05_analysis"
cp "$ROOT/08_gui/app.py" "$ROOT/08_gui/config.yaml" "$ROOT/08_gui/README.md" "$PAYLOAD/08_gui/" 2>/dev/null || true
[ -d "$ROOT/08_gui/assets" ] && cp -R "$ROOT/08_gui/assets" "$PAYLOAD/08_gui/assets"
[ -d "$ROOT/08_gui/build/icon" ] && { mkdir -p "$PAYLOAD/08_gui/build"; cp -R "$ROOT/08_gui/build/icon" "$PAYLOAD/08_gui/build/icon"; }
cp -R "$ROOT/05_analysis/scripts" "$PAYLOAD/05_analysis/scripts"
cp "$HERE/installer/THIRD_PARTY_NOTES.md" "$PAYLOAD/" 2>/dev/null || true
mkdir -p "$PAYLOAD/09_deploy/windows"
cp "$HERE/windows/setup_native.ps1" "$HERE/windows/upgrade_from_wsl.ps1" "$PAYLOAD/09_deploy/windows/"
cp "$HERE/build_gromacs_win.ps1" "$PAYLOAD/09_deploy/windows/"
# PowerShell 5.1 读无 BOM 的 UTF-8 会把中文读花：加 BOM
printf '\xEF\xBB\xBF' > "$PAYLOAD/09_deploy/windows/.bom"
cat "$PAYLOAD/09_deploy/windows/build_gromacs_win.ps1" >> "$PAYLOAD/09_deploy/windows/.bom"
mv "$PAYLOAD/09_deploy/windows/.bom" "$PAYLOAD/09_deploy/windows/build_gromacs_win.ps1"
find "$PAYLOAD" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$PAYLOAD" -name ".DS_Store" -delete 2>/dev/null || true
find "$PAYLOAD" -name "*.pyc" -delete 2>/dev/null || true

# 可选：Windows CUDA 版 GROMACS 随包
if [ -n "$CUDA_BIN" ]; then
    [ -d "$CUDA_BIN" ] || fail "CUDA 二进制目录不存在：$CUDA_BIN"
    info "随包 Windows CUDA GROMACS：$CUDA_BIN"
    cp -R "$CUDA_BIN" "$PAYLOAD/gmx_cuda"
fi

# ---------------------------------------------------------------- 2. 入口与说明
info "生成一键入口（CRLF + UTF-8 BOM，PowerShell 5.1 兼容）…"
to_crlf() { awk '{ sub(/\r$/, ""); printf "%s\r\n", $0 }' "$1"; }

# 一键升级.cmd：内容必须纯 ASCII（沿用 v1.x 升级包的教训）
cat > "$BUILD/.cmd_body" <<'CMD'
@echo off
cd /d %~dp0
echo ==================================================
echo  PepEase v2.0 upgrade - do NOT close this window
echo  (download 2-3 GB, takes 10-40 minutes)
echo ==================================================
powershell -ExecutionPolicy Bypass -File "09_deploy\windows\upgrade_from_wsl.ps1"
echo.
echo ===== DONE. If the app did not open, double-click it on the Desktop. =====
pause
CMD
to_crlf "$BUILD/.cmd_body" > "$PAYLOAD/一键升级.cmd"
# ASCII 校验必须先去掉 \r（CRLF 的 \r=0x0D 本身就在可打印范围外，会被误报）
if tr -d '\r' < "$PAYLOAD/一键升级.cmd" | LC_ALL=C grep -q '[^ -~]'; then
    fail "一键升级.cmd 含非 ASCII 字符"
fi
rm -f "$BUILD/.cmd_body"

# GPU 加速第 1 步：在客户机编译 CUDA 版 GROMACS（要求 VS2022 + CUDA Toolkit，
# 脚本会自己检查并给出下载指引）。编译产物 build_gmx\ 会被「一键升级.cmd」
# 自动检测并启用——所以顺序是：先编译，后一键升级。
cat > "$BUILD/.cmd_gpu" <<'CMD'
@echo off
cd /d %~dp0
echo ============================================================
echo  STEP 1/2: build CUDA GROMACS (GPU). Requirements:
echo    1) Visual Studio 2022 Community + "Desktop development with C++"
echo    2) NVIDIA CUDA Toolkit 12.8  (https://developer.nvidia.com/cuda-downloads)
echo  Downloads ~10 GB. Takes 20-60 minutes. Do NOT close this window.
echo ============================================================
powershell -ExecutionPolicy Bypass -File "09_deploy\windows\build_gromacs_win.ps1" -OutDir "%~dp0build_gmx"
echo.
echo ===== Build finished. Now double-click the OTHER cmd file (step 2/2). =====
pause
CMD
to_crlf "$BUILD/.cmd_gpu" > "$PAYLOAD/编译GPU加速-第1步.cmd"
rm -f "$BUILD/.cmd_gpu"

# 升级说明（中文，BOM+CRLF 供记事本/PowerShell 5.1）
{
    printf '\xEF\xBB\xBF'
    printf '肽省心 v%s 客户升级包\r\n\r\n' "$VERSION"
    printf '【您只需要做一件事】\r\n'
    printf '  双击「一键升级.cmd」，然后等它跑完（10-40 分钟，中途别关黑窗口）。\r\n'
    printf '  结束后软件会自动打开，之前做到一半的任务会自动接着算。\r\n\r\n'
    printf '【要用 GPU 加速（可选）】\r\n'
    printf '  顺序是：先双击「编译GPU加速-第1步.cmd」（需要先装 Visual Studio\r\n'
    printf '  2022 社区版和 CUDA Toolkit 12.8，装好后它会自己检查），编译完\r\n'
    printf '  再双击「一键升级.cmd」——升级脚本会自动装上 GPU 版，任务直接\r\n'
    printf '  用 GPU 算。不装也能用，软件自动用 CPU 跑。\r\n\r\n'
    printf '【前提】\r\n'
    printf '  电脑能上网（要下载运行环境，约 2-3 GB）。\r\n'
    printf '  电脑里装着老版本（WSL 里），且没有正在计算的任务也没关系，脚本会自动停。\r\n\r\n'
    printf '【常见问题】\r\n'
    printf '  Q: 中途断网/失败了怎么办？\r\n'
    printf '  A: 重新双击「一键升级.cmd」即可，会接着上次的进度继续，不会重来。\r\n'
    printf '  Q: 老版本会被删掉吗？\r\n'
    printf '  A: 不会。老目录原样保留，新版本确认没问题后才可以清理。\r\n'
    printf '  Q: 数据会丢吗？\r\n'
    printf '  A: 不会。所有数据自动复制到新工作区（文档\PepEase），\r\n'
    printf '     做到一半的任务从检查点继续，不从头算。\r\n'
} > "$PAYLOAD/升级说明.txt"

# ---------------------------------------------------------------- 3. 打 zip
info "压缩（中文文件名 UTF-8 兼容）…"
mkdir -p "$DIST"
ZIP="$DIST/${NAME}.zip"
[ -e "$ZIP" ] && rm -f "$ZIP"
# 客户解压后看到的顶层文件夹名
PKGDIR="$BUILD/${NAME}"
mv "$PAYLOAD" "$PKGDIR"
"$PY" "$HERE/zip_utf8.py" "$PKGDIR" "$ZIP"

info "完成：$ZIP  ($(du -h "$ZIP" | cut -f1))"
info "把这个 zip 发给客户：解压 → 双击「一键升级.cmd」→ 等待 → 自动打开新界面"
