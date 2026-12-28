#!/usr/bin/env bash
# =====================================================================
# make_installers.sh —— v2.0 三平台离线安装器构建（在对应平台上执行）
#
#   macOS:   PepEase.app（自包含 runtime）→ 肽省心_<版本>_macOS.dmg
#   Windows: payload + Inno Setup（有 ISCC 出 .exe，否则出便携 zip）
#   Linux:   PepEase-linux-<arch>.tar.gz + .desktop（AppImage 可选）
#
# 通用流程：conda-pack 现有 01_setup/envs/md → 解包进产品载荷 →
# 拷代码层（tools / 08_gui 用户界面部分）→ 写 BUILD_INFO → 出安装器。
#
# 用法：
#   bash 09_deploy/make_installers.sh [--skip-runtime] [--no-dmg]
#     --skip-runtime  复用 build/installer/payload 里已有的 runtime（调试代码层）
# =====================================================================
set -euo pipefail
# 内嵌 Python 会 print 中文；Windows 控制台/管道默认 cp1252，必须强制 UTF-8
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
BUILD="$ROOT/build/installer"
PAYLOAD="$BUILD/payload"
SKIP_RUNTIME=0
MAKE_DMG=1
[ "${1:-}" = "--skip-runtime" ] && SKIP_RUNTIME=1
[ "${2:-}" = "--no-dmg" ] && MAKE_DMG=0

PY="$ROOT/01_setup/envs/md/bin/python"
[ -x "$PY" ] || PY="$ROOT/01_setup/envs/md/python.exe"
[ -x "$PY" ] || PY="python3"

info() { printf '\033[36m[安装器]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[失败]\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 版本号
VERSION="$("$PY" - "$ROOT/08_gui" <<'PYEOF'
import sys, os
sys.path.insert(0, sys.argv[1])
from gui import __version__ as v
print(v)
PYEOF
)"
[ -n "$VERSION" ] || VERSION="2.0.0"
info "版本 $VERSION  平台 $(uname -s)/$(uname -m)"

# ---------------------------------------------------------------- 1. runtime
if [ "$SKIP_RUNTIME" = 1 ] && [ -d "$PAYLOAD/runtime/envs/md" ]; then
    info "复用已有 runtime（--skip-runtime）"
else
    info "conda-pack 打包运行时（约 3-8 分钟）…"
    rm -rf "$BUILD/runtime.tar.gz" "$PAYLOAD/runtime"
    mkdir -p "$PAYLOAD/runtime/envs/md"
    # conda-pack 在环境里临时装 pack 工具，不动环境本体
    "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
        python -m pip install -q conda-pack 2>/dev/null || \
        "$PY" -m pip install -q conda-pack
    # 优先用环境内的 conda-pack 可执行文件（Windows 是 Scripts\conda-pack.exe）；
    # `python -m conda-pack` 不是合法模块名，不能当兜底。
    PACK="$ROOT/01_setup/envs/md/bin/conda-pack"
    [ -x "$PACK" ] || PACK="$ROOT/01_setup/envs/md/Scripts/conda-pack.exe"
    if [ -x "$PACK" ]; then
        "$PACK" -p "$ROOT/01_setup/envs/md" \
            -o "$BUILD/runtime.tar.gz" --n-threads -1 >/dev/null
    else
        "$ROOT/01_setup/bin/micromamba" run -p "$ROOT/01_setup/envs/md" \
            conda-pack -p "$ROOT/01_setup/envs/md" \
            -o "$BUILD/runtime.tar.gz" --n-threads -1 >/dev/null
    fi
    info "解包 runtime → payload/runtime/envs/md …"
    tar -xzf "$BUILD/runtime.tar.gz" -C "$PAYLOAD/runtime/envs/md"
    rm -f "$BUILD/runtime.tar.gz"
fi

# ---------------------------------------------------------------- 2. 代码载荷
info "组装代码载荷（tools / 08_gui / 元信息）…"
mkdir -p "$PAYLOAD"
rm -rf "$PAYLOAD/tools" "$PAYLOAD/08_gui"
cp -R "$ROOT/tools" "$PAYLOAD/tools"
find "$PAYLOAD/tools" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true

# WSL REMD 环境安装器（界面「安装/修复 REMD 环境」按代码层路径调用）
mkdir -p "$PAYLOAD/09_deploy/wsl"
cp "$ROOT/09_deploy/wsl/setup_remd_env.sh" "$PAYLOAD/09_deploy/wsl/"
cp "$ROOT/09_deploy/fetch_micromamba.sh" "$PAYLOAD/09_deploy/"

# 分析器脚本（analyze.py 等）属于代码层，运行时按需播种进工作区
if [ -d "$ROOT/05_analysis/scripts" ]; then
    mkdir -p "$PAYLOAD/05_analysis"
    cp -R "$ROOT/05_analysis/scripts" "$PAYLOAD/05_analysis/scripts"
    find "$PAYLOAD/05_analysis" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
fi

# 示例项目：随包一份结构，首启由 ensure_workspace() 播种到用户工作区，
# 默认 config.yaml（02_structure/ITIM2_from_AF.pdb）才能直接开跑。
mkdir -p "$PAYLOAD/sample_project/02_structure"
for f in ITIM2_from_AF.pdb structure_source.json; do
    if [ -f "$ROOT/02_structure/$f" ]; then
        cp "$ROOT/02_structure/$f" "$PAYLOAD/sample_project/02_structure/"
    fi
done

# 出图脚本（代码层）：gui.engine 按 <安装目录>/06_figures/make_figures.pml 找
mkdir -p "$PAYLOAD/06_figures"
for f in make_figures.pml extract_frames.sh; do
    if [ -f "$ROOT/06_figures/$f" ]; then
        cp "$ROOT/06_figures/$f" "$PAYLOAD/06_figures/"
    fi
done

mkdir -p "$PAYLOAD/08_gui"
cp -R "$ROOT/08_gui/gui" "$PAYLOAD/08_gui/gui"
find "$PAYLOAD/08_gui/gui" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
for f in app.py config.yaml README.md; do
    cp "$ROOT/08_gui/$f" "$PAYLOAD/08_gui/" 2>/dev/null || true
done
[ -d "$ROOT/08_gui/assets" ] && cp -R "$ROOT/08_gui/assets" "$PAYLOAD/08_gui/assets"
[ -d "$ROOT/08_gui/build/icon" ] && cp -R "$ROOT/08_gui/build/icon" "$PAYLOAD/08_gui/build_icon"
cp "$HERE/installer/THIRD_PARTY_NOTES.md" "$PAYLOAD/THIRD_PARTY_NOTES.md"
# BUILD_INFO：打包时刻写进载荷（界面标题栏显示 v<版本> · 打包于…）
PYTHONPATH="$ROOT/08_gui" "$PY" - "$PAYLOAD/BUILD_INFO.json" "$VERSION" <<'PYEOF'
import sys, json, time
path, version = sys.argv[1], sys.argv[2]
with open(path, "w", encoding="utf-8") as fh:
    json.dump({"version": version,
               "built_at": time.strftime("%Y-%m-%d %H:%M:%S")},
              fh, ensure_ascii=False, indent=2)
    fh.write("\n")
print("[安装器] BUILD_INFO 已写入（v%s）" % version)
PYEOF

# CI 的 macOS runner 磁盘只有 ~14GB：runtime 已完整解包进 payload，源环境
# 后面不再用到；保留它会让 hdiutil 打 DMG 时空间不足（报 Resource busy）。
if [ "${CI:-}" = "true" ] && [ "$SKIP_RUNTIME" != 1 ]; then
    info "CI 环境：清理已打包的源环境，释放磁盘 …"
    rm -rf "$ROOT/01_setup/envs/md"
fi

# ---------------------------------------------------------------- 3. 平台安装器
OS="$(uname -s)"
case "$OS" in
    Darwin) bash "$HERE/installer/build_macos.sh" "$PAYLOAD" "$VERSION" "$MAKE_DMG" ;;
    Linux)  bash "$HERE/installer/build_linux.sh"  "$PAYLOAD" "$VERSION" ;;
    MINGW*|MSYS*|CYGWIN*)
        bash "$HERE/installer/build_windows.sh" "$PAYLOAD" "$VERSION" ;;
    *) fail "不支持的平台：$OS（请在对应平台执行本脚本）" ;;
esac

info "全部完成。产物在 build/installer/dist/"
