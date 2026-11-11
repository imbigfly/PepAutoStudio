#!/usr/bin/env bash
# =============================================================================
#  肽省心（PepEase）—— 环境与项目自检
#  用法： bash 09_deploy/verify.sh
#  全部通过则说明这台机器可以直接跑模拟。
# =============================================================================
set -uo pipefail

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
SETUP="$ROOT/01_setup"
ENV_PREFIX="$SETUP/envs/md"

export MAMBA_ROOT_PREFIX="$SETUP/mamba"
export QT_PLUGIN_PATH="$ENV_PREFIX/plugins"
export PYTHONPATH="$ROOT/08_gui"

PY="$ENV_PREFIX/bin/python"
if [ ! -x "$PY" ] && [ -x "$ENV_PREFIX/bin.ARM_NEON_ASIMD/python" ]; then
  PY="$ENV_PREFIX/bin.ARM_NEON_ASIMD/python"
fi

# 无图形界面的机器（集群 / 纯 SSH）判定一次，后面复用
HEADLESS=0
if [ "$(uname -s)" = "Linux" ] && [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  HEADLESS=1
fi

pass=0; fail=0
ok()   { printf "  \033[32m✓\033[0m %s\n" "$1"; pass=$((pass+1)); }
bad()  { printf "  \033[31m✗\033[0m %s\n" "$1"; fail=$((fail+1)); }
info() { printf "  \033[36m·\033[0m %s\n" "$1"; }

echo "=============================================="
echo " 肽省心 环境自检"
echo " 项目根目录：$ROOT"
echo "=============================================="
echo

# ---------------------------------------------------------------- 1. Python 环境
echo "[1/6] Python 环境"
if [ -x "$PY" ]; then
  ok "解释器：$($PY -V 2>&1)"
else
  bad "找不到 Python：${PY}（先跑 bash 09_deploy/bootstrap.sh）"
  echo; echo "自检中断。"; exit 1
fi

# ---------------------------------------------------------------- 2. 关键 Python 包
echo
echo "[2/6] Python 依赖"
$PY - <<'PYEOF'
import sys
mods = [("MDAnalysis","MDAnalysis"), ("mdtraj","mdtraj"), ("numpy","numpy"),
        ("scipy","scipy"), ("pandas","pandas"), ("matplotlib","matplotlib"),
        ("yaml","PyYAML"), ("PySide6.QtWidgets","PySide6"), ("pymol","PyMOL")]
bad = 0
for imp, name in mods:
    try:
        m = __import__(imp, fromlist=["__version__"])
        v = getattr(m, "__version__", None) or (m.version.version if hasattr(m,"version") else "?")
        print(f"  \033[32m✓\033[0m {name:<12} {v}")
    except Exception as e:
        print(f"  \033[31m✗\033[0m {name:<12} 导入失败：{e}")
        bad += 1
sys.exit(1 if bad else 0)
PYEOF
if [ $? -eq 0 ]; then pass=$((pass+9)); else fail=$((fail+1)); fi

# ---------------------------------------------------------------- 3. GROMACS
echo
echo "[3/6] GROMACS"
GMX="$ENV_PREFIX/bin/gmx"
[ -x "$GMX" ] || GMX="$ENV_PREFIX/bin.ARM_NEON_ASIMD/gmx"
if [ -x "$GMX" ]; then
  VER="$("$GMX" --version 2>/dev/null | awk '/GROMACS version/{print $3}')"
  ok "gmx 可执行：$GMX"
  ok "版本：${VER:-未知}"
  if "$GMX" --version 2>/dev/null | grep -q "OpenMP support: *enabled"; then
    ok "OpenMP 已启用（多线程加速可用）"
  else
    info "OpenMP 未启用，将只能单线程跑"
  fi
  GPU_LINE="$("$GMX" --version 2>/dev/null | awk '/GPU support/{print $0}' | sed 's/^ *//')"
  if printf '%s' "$GPU_LINE" | grep -qi "cuda"; then
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
      ok "GPU 可用：$GPU_LINE"
      info "显卡：$(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null | head -1)"
      info "mdrun 会自动加：-nb gpu -pme gpu -pmefft gpu -bonded gpu -update gpu"
    else
      info "gmx 支持 CUDA（${GPU_LINE}），但 nvidia-smi 不可用 —— 会退回纯 CPU。"
      info "  WSL 里请确认 Windows 侧 NVIDIA 驱动（≥525）已装，并执行过 wsl --update。"
    fi
  else
    info "${GPU_LINE:-GPU support: 无}（这台机器按纯 CPU 跑）"
  fi
else
  bad "找不到 gmx 可执行文件"
fi

# ---------------------------------------------------------------- 4. DSSP / 辅助
echo
echo "[4/6] 分析辅助工具"
MK="$ENV_PREFIX/bin/mkdssp"
if [ -x "$MK" ]; then
  ok "mkdssp：$("$MK" --version 2>&1 | head -1)"
else
  bad "找不到 mkdssp（二级结构分析要用）"
fi
if "$PY" -c 'import openpyxl' >/dev/null 2>&1; then
  ok "openpyxl 可用（Excel 导出）"
else
  bad "缺少 openpyxl（Excel 导出不可用；运行 bash 01_setup/install_extras.sh）"
fi
if "$PY" -c 'import pdb2pqr' >/dev/null 2>&1; then
  ok "pdb2pqr 可用（APBS 前处理）"
else
  info "pdb2pqr 未安装：APBS 严格静电会降级为 Debye-Hückel（报告会标注）"
fi
APBS_BIN="$(ls "$SETUP"/envs/*/bin/apbs 2>/dev/null | head -1 || true)"
if [ -n "$APBS_BIN" ]; then
  ok "APBS 可用：$APBS_BIN"
else
  info "APBS 未安装：表面静电使用轻量近似（报告会写“APBS 未运行”）"
fi

# ---------------------------------------------------------------- 5. 力场数据
echo
echo "[5/6] 力场数据"
FFD="$(find "$ENV_PREFIX/share/gromacs/top" -maxdepth 1 -name 'amber14sb.ff' 2>/dev/null | head -1)"
if [ -n "$FFD" ]; then
  ok "amber14sb.ff 已就位：$FFD"
else
  bad "缺 amber14sb.ff（方案指定力场；新版本 GROMACS 一般自带）"
fi
if [ -f "$ENV_PREFIX/share/gromacs/top/tip3p.itp" ]; then
  ok "TIP3P 水模型可用"
else
  info "未找到独立的 tip3p.itp（通常已包含在力场目录内）"
fi

# ---------------------------------------------------------------- 6. 项目文件 + 端到端
echo
echo "[6/6] 项目完整性 / 端到端"
NEED=("00_docs" "02_structure" "03_system" "04_md" "05_analysis" "06_figures" \
      "07_report" "08_gui" "08_gui/gui/schema.py" "08_gui/app.py" \
      "08_gui/run_gui.sh" "08_gui/config.yaml" \
      "tools/mdconfig.py" "tools/mdstatus.py" "tools/mdanalysis.py" "tools/mdreport.py" \
      "tools/build_system.py" "tools/audit_params.py" "tools/gmxpick.py" \
      "tools/mdlayout.py" "tools/mdruns.py" "tools/mdplatform/__init__.py" \
      "tools/assemble_copies.py" "tools/remd.py" "tools/signatures.py" \
      "tools/structure_validate.py" "01_setup/install_forcefields.sh" \
      "tools/forcefields/amber99sb-ildn-idp.ff/tip4p-d.itp" \
      "05_analysis/scripts/interchain.py" \
      "tools/mdplatform/gmx.py" "tools/mdplatform/procman.py" "tools/mdplatform/procsig.py" \
      "tools/mdplatform/execenv.py" "tools/envcheck.py" \
      "09_deploy/wsl/setup_remd_env.sh" \
      "04_md/_pyenv.sh" "04_md/launch.sh" "04_md/run_replica.sh" "04_md/daemon.sh" "04_md/finalize.sh" \
      "04_md/status.sh" "04_md/pause.sh" "04_md/resume.sh" "04_md/stop.sh" \
      "09_deploy/fetch_micromamba.sh" "09_deploy/make_windows_kit.sh" \
      "09_deploy/windows/deploy.ps1" "09_deploy/windows/wsl_setup.sh" \
      "09_deploy/windows/一键部署.cmd" "09_deploy/windows/说明.txt" \
      "3_打包Windows部署包.sh")
for p in "${NEED[@]}"; do
  [ -e "$ROOT/$p" ] && ok "存在 $p" || bad "缺失 $p"
done

echo
info "跑一次引擎 dry-run（只翻译参数，不动文件）…"
if ( cd "$ROOT/08_gui" && "$PY" -m gui.engine --config config.yaml --dry-run >/tmp/itim2_dryrun.log 2>&1 ); then
  ok "引擎 dry-run 通过"
else
  bad "引擎 dry-run 失败，日志：/tmp/itim2_dryrun.log"
fi

echo
if [ "$HEADLESS" = "1" ]; then
  info "当前是无图形界面的环境（集群/SSH），跳过 GUI 检查。"
  info "这类机器用命令行模式即可：cd 08_gui && ./run_engine.sh config.yaml"
else
info "离屏构建一次 GUI（验证 PySide6 / Qt 插件是否完好）…"
if ( cd "$ROOT/08_gui" && QT_QPA_PLATFORM=offscreen QT_API=pyside6 "$PY" -c "
import sys; sys.path.insert(0,'.')
from PySide6 import QtWidgets
from gui.theme import QSS
from gui.main_window import MainWindow
app = QtWidgets.QApplication([]); app.setStyleSheet(QSS)
w = MainWindow(); w.resize(1280,860)
print('pages:', w.stack.count())
" >/tmp/itim2_gui_check.log 2>&1 ); then
  ok "GUI 构建成功（$(grep -o 'pages: [0-9]*' /tmp/itim2_gui_check.log)）"
else
  bad "GUI 构建失败，日志：/tmp/itim2_gui_check.log"
fi
fi

echo
echo "=============================================="
if [ "$fail" -eq 0 ]; then
  printf " \033[32m全部通过 (%d 项)\033[0m\n" "$pass"
  echo " 这台机器可以直接跑模拟了。"
  echo
  if [ "$HEADLESS" = "1" ]; then
    echo " 无图形界面，用命令行模式跑："
    echo "   cd \"$ROOT/08_gui\" && ./run_engine.sh config.yaml"
  else
    echo " 打开界面： cd \"$ROOT/08_gui\" && ./run_gui.sh"
  fi
else
  printf " \033[33m通过 %d 项，失败 %d 项\033[0m\n" "$pass" "$fail"
  echo " 请按上面的 ✗ 逐项处理。"
fi
echo "=============================================="
exit $([ "$fail" -eq 0 ] && echo 0 || echo 1)
