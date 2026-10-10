#!/usr/bin/env bash
# ============================================================
#  第 1 步 —— 在【Mac】上运行
#  作用：生成一个「Windows 一键部署包」文件夹 + zip
#  用法：bash 3_打包Windows部署包.sh
#  然后把这个文件夹（或 zip）拷到 Windows，双击里面的 一键部署.cmd
# ============================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
exec bash "$HERE/09_deploy/make_windows_kit.sh" "$@"
