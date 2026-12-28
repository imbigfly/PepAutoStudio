#!/usr/bin/env bash
# =====================================================================
# build_macos.sh —— 组装自包含 PepEase.app 并打 DMG（仅 macOS 上执行）
#   $1 = payload 目录   $2 = 版本   $3 = 是否打 dmg (1/0)
# =====================================================================
set -euo pipefail
PAYLOAD="$(cd "$1" && pwd -P)"
VERSION="$2"
MAKE_DMG="${3:-1}"
HERE="$(cd "$(dirname "$0")" && pwd -P)"
BUILD="$(cd "$HERE/../.." && pwd -P)/build/installer"
APP="$BUILD/PepEase.app"
DIST="$BUILD/dist"
mkdir -p "$DIST"

info() { printf '\033[36m[macOS]\033[0m %s\n' "$*"; }

# APFS 克隆复制：共享数据块，几乎不占额外磁盘。GitHub runner 空间有限，
# 3.6GB 的 runtime 若按普通方式复制三份（payload/app/stage）会撑爆磁盘。
copy_tree() {
    cp -cR "$1/." "$2/" 2>/dev/null || cp -R "$1/." "$2/"
}

# ---- 骨架 ----
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
mkdir -p "$APP/Contents/Resources/product"
copy_tree "$PAYLOAD" "$APP/Contents/Resources/product"

# ---- 图标 ----
ICON_SRC="$(cd "$HERE/../.." && pwd -P)/08_gui/build/icon/AppIcon.icns"
if [ -f "$ICON_SRC" ]; then
    cp "$ICON_SRC" "$APP/Contents/Resources/AppIcon.icns"
    ICON_REF="<string>AppIcon</string>"
else
    info "未找到 AppIcon.icns，跳过图标"
    ICON_REF="<string></string>"
fi

# ---- 启动器（双击 .app → 产品 runtime python 跑 app.py）----
cat > "$APP/Contents/MacOS/PepEase" <<LAUNCH
#!/bin/bash
# 肽省心 v$VERSION 启动器：全部路径相对 .app 自身，产品随拷随用。
SELF="\$(cd "\$(dirname "\$0")" && pwd -P)"
PROD="\$SELF/../Resources/product"
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 QT_API=pyside6
export PYTHONPATH="\$PROD/08_gui"
export ITIM2_ROOT="\$PROD"
PY="\$PROD/runtime/envs/md/bin/python"

# conda-pack 解包后首次运行：修正前缀（幂等，只跑一次）
MARKER="\$PROD/runtime/envs/md/.pepease-unpacked"
if [ ! -e "\$MARKER" ]; then
    sed '1d' "\$PROD/runtime/envs/md/bin/conda-unpack" 2>/dev/null | "\$PY" \\
        && touch "\$MARKER"
fi

exec "\$PY" "\$PROD/08_gui/app.py" "\$@"
LAUNCH
chmod +x "$APP/Contents/MacOS/PepEase"

# ---- Info.plist ----
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>肽省心</string>
  <key>CFBundleDisplayName</key><string>肽省心</string>
  <key>CFBundleIdentifier</key><string>com.chaoxiiot.pepease</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleExecutable</key><string>PepEase</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key>$ICON_REF
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
</dict></plist>
PLIST

# ---- 首启冒烟：解包出来的 runtime python 必须能 import 关键库 ----
info "冒烟：runtime python import 检查…"
PROD="$APP/Contents/Resources/product"
"$PROD/runtime/envs/md/bin/python" - <<'SMOKE'
import sys
sys.path.insert(0, ".")
for m in ("numpy", "pandas", "matplotlib", "MDAnalysis", "mdtraj", "yaml",
          "PySide6.QtCore", "psutil"):
    __import__(m)
print("[macOS] runtime 冒烟通过：", sys.version.split()[0])
SMOKE

# ---- 可选 ad-hoc 签名（无开发者账号也能消除 Gatekeeper 部分告警）----
if command -v codesign >/dev/null 2>&1; then
    codesign --force --deep --sign - "$APP" 2>/dev/null && \
        info "已做 ad-hoc 签名（正式分发请用 Developer ID 签名+公证）"
fi

# ---- DMG ----
if [ "$MAKE_DMG" = 1 ]; then
    info "打 DMG（约 1-3 分钟）…"
    STAGE="$BUILD/dmg_stage"
    DMG="$DIST/肽省心_${VERSION}_macOS.dmg"
    # 先写 ASCII 临时路径，成功后再改名，避免中文路径与残留文件干扰
    TMP_DMG="$BUILD/PepEase_${VERSION}_macOS.tmp.dmg"
    LOG="$(mktemp "${TMPDIR:-/tmp}/pepease-hdiutil.XXXXXX")"
    rm -rf "$STAGE" "$TMP_DMG" "$DMG"
    mkdir -p "$STAGE"
    # 直接移动 APP 而非复制，省掉一份 3.6GB 副本
    mv "$APP" "$STAGE/PepEase.app"
    ln -s /Applications "$STAGE/Applications"
    printf '把「PepEase」拖进右边 Applications 文件夹即完成安装。\n首次打开若提示未知开发者：右键 → 打开。\n首次启动会自动创建用户工作区（~/Documents/PepEase）。\n老版本（v1.x）项目请在 界面 → 关于 → 「导入旧版项目…」 里一键迁移。\n' \
        > "$STAGE/安装说明.txt"

    # hdiutil 在 macOS runner 上偶发 "Resource busy"（残留挂载卷 / Spotlight /
    # 瞬时 IO 占用），清理同名卷后重试
    ok=0
    for attempt in 1 2 3; do
        for vol in /Volumes/PepEase*; do
            [ -e "$vol" ] || continue
            hdiutil detach "$vol" -force >/dev/null 2>&1 || true
        done
        rm -f "$TMP_DMG"
        if hdiutil create -volname "PepEase $VERSION" -srcfolder "$STAGE" \
            -ov -format UDZO "$TMP_DMG" >"$LOG" 2>&1; then
            mv "$TMP_DMG" "$DMG"
            ok=1
            break
        fi
        info "hdiutil 第 $attempt 次失败：$(tail -2 "$LOG" | tr '\n' ' ')"
        sleep $((attempt * 15))
    done
    rm -f "$LOG" "$TMP_DMG"
    if [ -d "$STAGE/PepEase.app" ]; then mv "$STAGE/PepEase.app" "$APP"; fi
    rm -rf "$STAGE"
    [ "$ok" = 1 ] || { printf '\033[31m[失败]\033[0m hdiutil 连续 3 次创建 DMG 失败\n' >&2; exit 1; }
    info "DMG：$DMG"
fi
info "macOS 安装器完成：$APP"
