#!/usr/bin/env bash
# ============================================================
# 后台托管 MD 调度器（跨平台薄壳）
#   macOS      -> mdplatform/procman.py 用 launchd
#   WSL2/Linux -> mdplatform/procman.py 用 setsid 脱离终端
# 真实实现都在 tools/mdruns.py / tools/mdstatus.py。
#
# 用法:
#   bash 04_md/daemon.sh start     # 启动（已完成的自动跳过；重复执行=续跑）
#   bash 04_md/daemon.sh status    # 查看是否在运行 + 进度
#   bash 04_md/daemon.sh stop      # 停止（先让 mdrun 把检查点写完整）
# ============================================================
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
. "$HERE/_pyenv.sh"

case "${1:-status}" in
  start)
    run_py "$MDROOT/tools/mdruns.py" start
    ;;
  status)
    echo "最近日志:"; tail -3 "$MDROOT/logs/launch.out" 2>/dev/null || echo "  (无)"
    echo
    run_py "$MDROOT/tools/mdstatus.py" --root "$MDROOT"
    ;;
  stop)
    run_py "$MDROOT/tools/mdruns.py" stop
    ;;
  *)
    echo "用法: $0 {start|status|stop}"; exit 1 ;;
esac
