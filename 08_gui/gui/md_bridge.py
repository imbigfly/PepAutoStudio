# -*- coding: utf-8 -*-
"""
界面 <-> 执行层 的桥接模块。

分工：
  界面    负责【配置参数】与【展示状态】
  执行层（04_md/*.sh + launchd）负责【真正跑计算】——支持断点续跑与脱离界面

本模块把两者粘起来：
  sync_config()    把 config.yaml 同步成 04_md/config.sh + run_meta.json
  start()          后台启动（launchd，关掉界面也继续跑）
  pause()/resume() 冻结/解冻进程
  stop()           写下检查点后停止（可续跑）
  status()         读取 tools/mdstatus.py 的 JSON
"""
import json
import os
import subprocess
import sys

from . import runtime


def root():
    # realpath: 项目真实目录在家目录, 桌面位置是软链接; 统一用物理路径,
    # 保证交给后台调度器的路径不经过 macOS TCC 保护的「桌面」目录。
    return runtime.workspace_root()


def _run(args, timeout=120):
    p = subprocess.run(args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def sync_config(config_path):
    """config.yaml -> 04_md/config.sh + run_meta.json"""
    r = root()
    try:
        py = runtime.python_or_error()
    except RuntimeError as ex:
        return 2, str(ex)
    return _run([py, os.path.join(runtime.tools_dir(), "mdconfig.py"),
                 "--config", config_path, "--root", r])


def _cli(*args, timeout=120):
    """调用引擎统一入口 tools/cli.py（三平台一致，无 bash 依赖）。

    v1.x 这里是 `bash 04_md/*.sh`——Windows 原生没有 bash，v2.0 全部改为
    直接调 Python CLI；04_md 下的薄壳脚本保留为兼容层，内部同样转发。
    """
    r = root()
    try:
        py = runtime.python_or_error()
    except RuntimeError as ex:
        return 2, str(ex)
    return _run([py, os.path.join(runtime.tools_dir(), "cli.py"),
                 "--root", r, *args], timeout=timeout)


def start():
    return _cli("daemon", "start")


def stop():
    return _cli("daemon", "stop")


def pause():
    return _cli("pause")


def resume():
    return _cli("resume")


def status():
    """返回状态字典；失败返回 None。"""
    r = root()
    try:
        py = runtime.python_or_error()
    except RuntimeError:
        return None
    code, out = _run([py, os.path.join(runtime.tools_dir(), "mdstatus.py"),
                      "--root", r, "--json"])
    if code != 0:
        return None
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                return None
    return None


def read_meta():
    p = os.path.join(root(), "04_md", "run_meta.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None
