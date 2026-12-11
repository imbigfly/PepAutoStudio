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
BUILD="$(cd "$HERE/../.." && pwd -P)/build/installer"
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
# 注意：bash 里 ${ProgramFiles(x86)} 是非法变量名（bad substitution），
# 必须用显式路径/环境变量探测；同时支持免管理员的用户级安装（/CURRENTUSER）。
ISCC=""
if command -v iscc >/dev/null 2>&1; then
    ISCC="$(command -v iscc)"
else
    LOCALAPPDATA_U=""
    if [ -n "${LOCALAPPDATA:-}" ]; then
        LOCALAPPDATA_U="$(cygpath -u "$LOCALAPPDATA" 2>/dev/null || true)"
    fi
    for cand in "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" \
                "/c/Program Files/Inno Setup 6/ISCC.exe" \
                "${LOCALAPPDATA_U:+$LOCALAPPDATA_U/InnoSetup6/ISCC.exe}" \
                "${LOCALAPPDATA_U:+$LOCALAPPDATA_U/Programs/Inno Setup 6/ISCC.exe}"; do
        if [ -n "$cand" ] && [ -f "$cand" ]; then ISCC="$cand"; break; fi
    done
fi
if [ -n "$ISCC" ] && [ -f "$ISCC" ]; then
    info "Inno Setup 打包…"
    # 不能直接从 Git Bash 调 ISCC：MSYS 会把 /D、/O 这类参数当路径改写，
    # ISCC 收到后报 "You may not specify more than one script filename"。
    # 统一转成 Windows 路径，交给 cmd.exe 执行。
    if command -v cygpath >/dev/null 2>&1; then
        ISCC_W="$(cygpath -w "$ISCC")"
        PAYLOAD_W="$(cygpath -w "$PAYLOAD")"
        DIST_W="$(cygpath -w "$DIST")"
        ISS_W="$(cygpath -w "$HERE/pepease.iss")"
    else
        ISCC_W="$ISCC"; PAYLOAD_W="$PAYLOAD"; DIST_W="$DIST"; ISS_W="$HERE/pepease.iss"
    fi
    # 写成 .bat 再执行：cmd //c "..." 的嵌套引号会被 bash 吃掉（实测报
    # '\"C:\...\iscc.exe\"' 不是内部或外部命令），落盘最稳。
    ISCC_BAT="$DIST/iscc_run.bat"
    {
        printf '@echo off\r\n'
        printf '"%s" /DAppVersion=%s /DPayloadDir="%s" /O"%s" "%s"\r\n' \
            "$ISCC_W" "$VERSION" "$PAYLOAD_W" "$DIST_W" "$ISS_W"
    } > "$ISCC_BAT"
    cmd //c "$(cygpath -w "$ISCC_BAT" 2>/dev/null || echo "$ISCC_BAT")"
    info "安装器：$DIST/PepEase_${VERSION}_Windows.exe"
else
    info "未找到 Inno Setup 6（可选装后重跑获得单文件安装器）"
    info "改出便携 zip（解压即用，运行 肽省心.cmd）…"
    ( cd "$BUILD" && powershell.exe -NoProfile -Command \
        "Compress-Archive -Force -Path payload\\* -DestinationPath 'dist\\PepEase_${VERSION}_Windows_portable.zip'" )
    info "便携包：$DIST/PepEase_${VERSION}_Windows_portable.zip"
fi
info "Windows 安装器完成"
