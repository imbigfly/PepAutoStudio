#!/bin/bash
# ITIM-2 分子模拟配置台 —— 打包成 macOS .app（可双击启动）
#
# 为什么用"包装式" .app 而不是 py2app/PyInstaller：
#   本项目的科学计算环境在 01_setup/envs/md（micromamba，约 1.5 GB，
#   含 GROMACS/MDAnalysis/PyMOL 等），把它整个塞进 .app 只会让包畸形且难维护。
#   这里生成的 .app 是一个轻量启动器：双击即用，环境仍指向项目自己的 envs/md，
#   所以界面里跑的任务和命令行跑的结果**完全一致**。
#
# 用法:
#   ./build_app.sh              # 生成/重建 ITIM-2 分子模拟配置台.app
#   ./build_app.sh --install    # 额外在 /Applications 放一个快捷方式
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$HERE/.." && pwd -P)"
APP="$HERE/ITIM-2 分子模拟配置台.app"
MAMBA="$ROOT/01_setup/bin/micromamba"
ENV="$ROOT/01_setup/envs/md"

echo "项目根目录 : $ROOT"
echo "目标 app   : $APP"

# ---------- 1) 图标 ----------
if [ -x "$MAMBA" ] && [ -d "$ENV" ]; then
    PY=("$MAMBA" run -p "$ENV" python)
else
    PY=(python3)
fi
if [ ! -f "$HERE/build/icon/AppIcon.icns" ]; then
    echo "[1/5] 生成图标…"
    mkdir -p "$HERE/build/icon"
    "${PY[@]}" "$HERE/make_icon.py" "$HERE/build/icon" >/dev/null
    iconutil -c icns "$HERE/build/icon/AppIcon.iconset" -o "$HERE/build/icon/AppIcon.icns"
else
    echo "[1/5] 图标已存在，跳过（要重做就删掉 build/icon/AppIcon.icns）"
fi

# ---------- 2) 目录骨架 ----------
echo "[2/5] 建立包结构…"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# ---------- 3) Info.plist ----------
echo "[3/5] 写 Info.plist…"
# 版本号与打包时间的唯一来源（gui/build_stamp.py），顺便把这次打包时间记下来
VER="$("${PY[@]}" -c "
import sys; sys.path.insert(0, '$HERE')
from gui.build_stamp import build_info
print(build_info()[0])" 2>/dev/null || echo 1.0.0)"
VER_SHORT="$(printf '%s' "$VER" | cut -d. -f1-2)"
STAMP="$("${PY[@]}" -c "
import sys; sys.path.insert(0, '$HERE')
from gui.build_stamp import write_build_info
print(write_build_info()[1])" 2>/dev/null || date '+%Y-%m-%d %H:%M:%S')"
echo "       版本 ${VER}（短号 ${VER_SHORT}） · 打包于 ${STAMP}"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDisplayName</key>
	<string>ITIM-2 分子模拟配置台</string>
	<key>CFBundleName</key>
	<string>ITIM-2 分子模拟配置台</string>
	<key>CFBundleExecutable</key>
	<string>launch</string>
	<key>CFBundleIconFile</key>
	<string>AppIcon</string>
	<key>CFBundleIdentifier</key>
	<string>com.itim2.mdgui</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleShortVersionString</key>
	<string>${VER_SHORT}</string>
	<key>CFBundleVersion</key>
	<string>${VER}</string>
	<key>LSApplicationCategoryType</key>
	<string>public.app-category.education</string>
	<key>LSMinimumSystemVersion</key>
	<string>12.0</string>
	<key>NSHighResolutionCapable</key>
	<true/>
	<key>NSPrincipalClass</key>
	<string>NSApplication</string>
	<key>LSBackgroundOnly</key>
	<false/>
</dict>
</plist>
PLIST
cp "$HERE/build/icon/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"

# ---------- 4) 启动器 ----------
echo "[4/5] 写启动器…"
cat > "$APP/Contents/MacOS/launch" <<'LAUNCH'
#!/bin/bash
# 由 08_gui/build_app.sh 生成，请勿手改。
# 启动顺序：先按 .app 的真实位置推断项目根（所以整个文件夹可以随便挪），
# 推不出来再退回打包时记录的绝对路径。
BUNDLE="$(cd "$(dirname "$0")/../.." && pwd -P)"
GUI_DIR="$(dirname "$BUNDLE")"
ROOT="$(dirname "$GUI_DIR")"

if [ ! -x "$GUI_DIR/run_gui.sh" ]; then
    GUI_DIR="__FALLBACK_ROOT__/08_gui"
    ROOT="__FALLBACK_ROOT__"
fi

# Finder 双击启动时 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin，补齐
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

if [ ! -x "$GUI_DIR/run_gui.sh" ]; then
    /usr/bin/osascript -e 'display alert "ITIM-2 分子模拟配置台" message "找不到项目目录：\n__FALLBACK_ROOT__\n\n整个项目文件夹被移动或改名了。请把本 app 放回 08_gui/ 里，或重新运行 08_gui/build_app.sh。" as critical' >/dev/null 2>&1
    exit 1
fi

mkdir -p "$ROOT/logs"
if [ -t 1 ]; then
    exec "$GUI_DIR/run_gui.sh" "$@"
else
    # 双击启动看不到终端输出，落到日志里，启动失败时有据可查
    exec "$GUI_DIR/run_gui.sh" "$@" >>"$ROOT/logs/gui.log" 2>&1
fi
LAUNCH
sed -i '' "s|__FALLBACK_ROOT__|$ROOT|g" "$APP/Contents/MacOS/launch"
chmod +x "$APP/Contents/MacOS/launch"

# ---------- 5) 注册 ----------
echo "[5/5] 刷新系统登记…"
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true
codesign --force -s - "$APP" >/dev/null 2>&1 || echo "  （ad-hoc 签名跳过，不影响使用）"

# ---------- 可选：/Applications 快捷方式 ----------
if [ "${1:-}" = "--install" ]; then
    LINK="/Applications/ITIM-2 分子模拟配置台.app"
    if [ -e "$LINK" ] && [ ! -L "$LINK" ]; then
        echo "⚠️  $LINK 已存在且不是快捷方式，未覆盖"
    else
        ln -sfn "$APP" "$LINK"
        echo "已在 /Applications 建立快捷方式 → $APP"
    fi
fi

echo
echo "完成：$APP"
echo "双击即可启动；终端里也可以  open \"$APP\""
