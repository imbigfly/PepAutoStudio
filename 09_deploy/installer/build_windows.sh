#!/usr/bin/env bash
# =====================================================================
# build_windows.sh —— Windows 侧安装器组装（在 Windows / Git Bash 上执行）
#   $1 = payload 目录   $2 = 版本
# 产物：有 Inno Setup (ISCC) → PepEase_<版本>_Windows.exe 安装器
#       没有 ISCC       → PepEase_<版本>_Windows_portable.zip 便携包
# =====================================================================
set -euo pipefail
PAYLOAD="$(cd "$1" && pwd -P)"
VERSION="$2"
HERE="$(cd "$(dirname "$0")" && pwd -P)"
BUILD="$(cd "$HERE/.." && pwd -P)"
DIST="$BUILD/dist"
mkdir -p "$DIST"

info() { printf '\033[36m[Windows]\033[0m %s\n' "$*"; }

# ---- 首启冒烟：runtime python 必须能 import 关键库 ----
info "冒烟：runtime python import 检查…"
PYEXE="$PAYLOAD/runtime/envs/md/python.exe"
[ -f "$PYEXE" ] || info "警告：未找到 python.exe（payload 需在 Windows 上解包构建）"
if [ -f "$PYEXE" ]; then
    PYTHONPATH="$PAYLOAD/08_gui" "$PYEXE" - <<'SMOKE'
import sys
sys.path.insert(0, ".")
for m in ("numpy", "pandas", "matplotlib", "MDAnalysis", "mdtraj", "yaml",
          "PySide6.QtCore", "psutil"):
    __import__(m)
print("[Windows] runtime 冒烟通过")
SMOKE
fi

# ---- 快捷方式目标：pythonw.exe（无控制台窗口）----
cat > "$PAYLOAD/肽省心.cmd" <<'CMD'
@echo off
rem 肽省心 启动入口（等价开始菜单快捷方式；便于命令行/排障直接双击）
set "DIR=%~dp0"
start "" "%DIR%runtime\envs\md\pythonw.exe" -X utf8 "%DIR%08_gui\app.py" %*
CMD

cat > "$PAYLOAD/肽省心 后台开跑.cmd" <<'CMD'
@echo off
set "DIR=%~dp0"
set "WS=%USERPROFILE%\Documents\PepEase"
if not exist "%WS%\04_md" set "WS=%DIR%workspace"
"%DIR%runtime\envs\md\python.exe" -X utf8 "%DIR%tools\cli.py" --root "%WS%" daemon start
pause
CMD

# ---- Inno Setup ----
ISCC="${ProgramFiles(x86)}/Inno Setup 6/ISCC.exe"
if command -v iscc >/dev/null 2>&1; then ISCC="$(command -v iscc)"; fi
if [ -f "$ISCC" ]; then
    info "Inno Setup 打包…"
    "$ISCC" /DAppVersion="$VERSION" /DPayloadDir="$PAYLOAD" \
        /O"$DIST" "$HERE/pepease.iss"
    info "安装器：$DIST/PepEase_${VERSION}_Windows.exe"
else
    info "未找到 Inno Setup 6（可选装后重跑获得单文件安装器）"
    info "改出便携 zip（解压即用，运行 肽省心.cmd）…"
    ( cd "$BUILD" && powershell.exe -NoProfile -Command \
        "Compress-Archive -Force -Path payload\\* -DestinationPath 'dist\\PepEase_${VERSION}_Windows_portable.zip'" )
    info "便携包：$DIST/PepEase_${VERSION}_Windows_portable.zip"
fi
info "Windows 安装器完成"
