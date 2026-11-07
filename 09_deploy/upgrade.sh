#!/usr/bin/env bash
# =============================================================================
#  肽省心（PepEase）独立升级脚本（WSL2 / macOS 通用）
#
#  作用：只替换程序代码（tools / 08_gui / 09_deploy / 04_md/finalize.sh），
#        不动 config.yaml、01_setup 环境、03_system、04_md 轨迹、05_analysis 结果。
#
#  用法：
#      bash upgrade.sh                    # 默认升级 ~/ITIM2_MD
#      bash upgrade.sh /home/me/ITIM2_MD  # 指定项目目录
# =============================================================================
set -euo pipefail

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

HERE="$(cd "$(dirname "$0")" && pwd -P)"
PAYLOAD="$HERE/payload"
PROJECT="${1:-${ITIM2_DIR:-$HOME/ITIM2_MD}}"

say()  { printf '%s\n' "$*"; }
step() { printf '\n---- %s ----\n' "$*"; }
fail() { printf '\n[错误] %s\n' "$*" >&2; exit 1; }

say "=============================================="
say " 肽省心（PepEase）独立升级包"
say "=============================================="
say "升级包目录 : $HERE"
say "项目目录   : $PROJECT"

[ -d "$PAYLOAD" ] || fail "升级包不完整：找不到 payload 目录。请重新解压整个升级包。"
[ -f "$PROJECT/08_gui/app.py" ] || fail \
    "在 $PROJECT 没有找到 08_gui/app.py。\n请确认项目安装在 ~/ITIM2_MD，或用：bash upgrade.sh /你的/项目目录"

PYBIN="python3"
# v2.0 安装布局的 runtime 优先，v1.x 源码布局的 01_setup 回退
[ -x "$PROJECT/runtime/envs/md/bin/python" ] && PYBIN="$PROJECT/runtime/envs/md/bin/python"
[ -x "$PROJECT/01_setup/envs/md/bin/python" ] && PYBIN="$PROJECT/01_setup/envs/md/bin/python"

check_py() {
    "$PYBIN" - "$@" <<'PY'
import ast, os, sys
roots, bad, total = sys.argv[1:], [], 0
for root in roots:
    if not os.path.isdir(root):
        continue
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git")]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            total += 1
            try:
                with open(path, encoding="utf-8") as f:
                    ast.parse(f.read(), filename=path)
            except Exception as ex:
                bad.append("%s: %s" % (path, ex))
if bad:
    print("代码语法检查失败：")
    print("\n".join(bad[:20]))
    sys.exit(1)
print("语法检查通过：%d 个 Python 文件" % total)
PY
}

step "1/6 检查升级包代码"
check_py "$PAYLOAD/tools" "$PAYLOAD/08_gui" || fail "升级包代码有语法错误，未改动目标项目。"

step "2/6 检查当前运行状态"
if pgrep -f "08_gui/app.py" >/dev/null 2>&1; then
    say "[提示] 检测到配置台界面正在运行。升级会替换代码文件；"
    say "       升级完成后请关闭旧界面，再重新双击打开。"
else
    say "界面未运行，可以直接升级。"
fi
if pgrep -f "mdrun" >/dev/null 2>&1; then
    say "[提示] 检测到 mdrun 正在计算。本升级不会中断计算；"
    say "       升级后重新打开界面即可看到新版本，正在跑的任务继续。"
fi

step "3/6 备份当前程序代码"
STAMP="$(date '+%Y%m%d_%H%M%S')"
BACKUP="$PROJECT/_upgrade_backup_$STAMP"
mkdir -p "$BACKUP"
for rel in tools 08_gui/gui 08_gui/app.py 08_gui/run_gui.sh 08_gui/run_engine.sh \
           08_gui/run_selftest.sh 08_gui/selftest.py 08_gui/BUILD_INFO.json \
           05_analysis/scripts 01_setup/install_extras.sh \
           01_setup/install_forcefields.sh 09_deploy 04_md/finalize.sh; do
    if [ -e "$PROJECT/$rel" ]; then
        mkdir -p "$BACKUP/$(dirname "$rel")"
        cp -a "$PROJECT/$rel" "$BACKUP/$rel"
    fi
done
say "已备份到：$BACKUP"

step "4/6 替换程序文件"
cp -a "$PAYLOAD/." "$PROJECT/"
find "$PROJECT/08_gui" "$PROJECT/09_deploy" -name '*.sh' -type f -exec chmod +x {} \; 2>/dev/null || true
chmod +x "$PROJECT/09_deploy/upgrade.sh" 2>/dev/null || true

step "5/6 检查可选依赖（Excel / APBS，可失败不影响主流程）"
if [ -x "$PROJECT/01_setup/install_extras.sh" ]; then
    ITIM_WHEELHOUSE="$HERE/wheelhouse" bash "$PROJECT/01_setup/install_extras.sh" ||         say "[提示] 可选依赖检查未完全成功；不影响轨迹与已有结果。"
else
    say "[提示] 未找到 install_extras.sh，跳过可选依赖检查。"
fi
if [ -f "$PROJECT/01_setup/install_forcefields.sh" ]; then
    bash "$PROJECT/01_setup/install_forcefields.sh" || \
        say "[提示] IDP 力场安装失败；默认 amber14sb 流程不受影响。"
fi

step "6/6 升级后校验"
if ! check_py "$PROJECT/tools" "$PROJECT/08_gui"; then
    say "[错误] 升级后语法校验失败，正在用备份恢复程序文件…"
    cp -a "$BACKUP/." "$PROJECT/"
    fail "已恢复备份。请把上面的错误信息发给维护人员。"
fi

VER="$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' \
       "$PROJECT/08_gui/BUILD_INFO.json" 2>/dev/null | head -1)"
BUILT="$(sed -n 's/.*"built_at"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' \
         "$PROJECT/08_gui/BUILD_INFO.json" 2>/dev/null | head -1)"

say ""
say "=============================================="
say " ✓ 升级完成"
say "=============================================="
say "版本       : ${VER:-未知}"
say "打包时间   : ${BUILT:-未知}"
say "备份目录   : $BACKUP"
say "配置文件   : 未改动（$PROJECT/08_gui/config.yaml）"
say "用户预设   : 未改动（$PROJECT/08_gui/presets.yaml）"
say "计算数据   : 未改动（03_system / 04_md / 05_analysis / 06_figures / 07_report）"
say "运行环境   : 未改动（01_setup）"
say ""
say "下一步：关闭旧界面，重新打开「肽省心」即可。"
