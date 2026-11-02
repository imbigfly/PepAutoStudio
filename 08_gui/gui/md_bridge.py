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
    # 保证交给 launchd 的路径不经过 macOS TCC 保护的「桌面」目录。
    return runtime.project_root()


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
    return _run([py, os.path.join(r, "tools", "mdconfig.py"),
                 "--config", config_path, "--root", r])


def _bash(script, *args):
    r = root()
    return _run(["bash", os.path.join(r, "04_md", script), *args])


def start():
    return _bash("daemon.sh", "start")


def stop():
    return _bash("daemon.sh", "stop")


def pause():
    return _bash("pause.sh")


def resume():
    return _bash("resume.sh")


def status():
    """返回状态字典；失败返回 None。"""
    r = root()
    try:
        py = runtime.python_or_error()
    except RuntimeError:
        return None
    code, out = _run([py, os.path.join(r, "tools", "mdstatus.py"),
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
