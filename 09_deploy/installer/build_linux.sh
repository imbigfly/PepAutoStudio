#!/usr/bin/env bash
# =====================================================================
# build_linux.sh —— Linux 便携包（tar.gz + .desktop），在 Linux 上执行
#   $1 = payload 目录   $2 = 版本
# =====================================================================
set -euo pipefail
PAYLOAD="$(cd "$1" && pwd -P)"
VERSION="$2"
HERE="$(cd "$(dirname "$0")" && pwd -P)"
BUILD="$(cd "$HERE/../.." && pwd -P)/build/installer"
DIST="$BUILD/dist"
ARCH="$(uname -m)"
mkdir -p "$DIST"

info() { printf '\033[36m[Linux]\033[0m %s\n' "$*"; }

# ---- 启动器 ----
cat > "$PAYLOAD/pepease" <<LAUNCH
#!/bin/bash
SELF="\$(cd "\$(dirname "\$0")" && pwd -P)"
PROD="\$SELF"
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 QT_API=pyside6
export PYTHONPATH="\$PROD/08_gui"
export ITIM2_ROOT="\$PROD"
PY="\$PROD/runtime/envs/md/bin/python"
MARKER="\$PROD/runtime/envs/md/.pepease-unpacked"
if [ ! -e "\$MARKER" ]; then
    sed '1d' "\$PROD/runtime/envs/md/bin/conda-unpack" 2>/dev/null | "\$PY" \\
        && touch "\$MARKER"
fi
exec "\$PY" "\$PROD/08_gui/app.py" "\$@"
LAUNCH
chmod +x "$PAYLOAD/pepease"

# ---- .desktop ----
cat > "$PAYLOAD/pepease.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=肽省心
Name[en]=PepEase
Comment=多肽分子模拟全流程工作台
Exec=$HOME/PepEase/pepease
Icon=$HOME/PepEase/08_gui/build_icon/AppIcon.png
Terminal=false
Categories=Science;Education;
DESK

# ---- 冒烟 ----
info "冒烟：runtime python import 检查…"
PYTHONPATH="$PAYLOAD/08_gui" "$PAYLOAD/runtime/envs/md/bin/python" - <<'SMOKE'
import sys
sys.path.insert(0, ".")
for m in ("numpy", "pandas", "matplotlib", "MDAnalysis", "mdtraj", "yaml",
          "PySide6.QtCore", "psutil"):
    __import__(m)
print("[Linux] runtime 冒烟通过")
SMOKE

OUT="$DIST/PepEase_${VERSION}_linux_${ARCH}.tar.gz"
info "打包 $OUT …"
( cd "$BUILD" && tar --transform 's,^payload,PepEase,' -czf "dist/$(basename "$OUT")" payload )
cat > "$DIST/安装说明_Linux.txt" <<'NOTE'
肽省心 Linux 安装：
  1. 解压：  tar -xzf PepEase_*_linux_*.tar.gz -C ~
  2. 启动：  ~/PepEase/pepease        （或把 pepease.desktop 放进 ~/.local/share/applications/）
用户工作区在 ~/Documents/PepEase（首次启动自动创建）。
v1.x 项目迁移：界面 → 关于 → 「导入旧版项目…」。
NOTE
info "Linux 便携包完成：$OUT"
