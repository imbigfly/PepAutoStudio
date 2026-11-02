#!/bin/bash
# macOS 双击入口：默认升级 ~/ITIM2_MD。也可以在终端里传入项目路径。
set -e
cd "$(dirname "$0")"
bash upgrade.sh "$@"
echo
read -n 1 -s -r -p "按任意键关闭窗口…"
echo
