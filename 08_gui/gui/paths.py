# -*- coding: utf-8 -*-
"""结果目录解析：当前工作区 vs 历史批次。

界面里切换“当前批次 / 历史批次”时只改这里，results/exporters/report 全部跟着走。
"""
import os

from . import md_bridge
from . import runtime

_ACTIVE = None          # None = 当前工作区；否则为 runs/<run_id> 的绝对路径


def root():
    return md_bridge.root()


def set_batch(run_id=None, base_path=None):
    global _ACTIVE
    if base_path:
        _ACTIVE = os.path.abspath(base_path)
    elif run_id:
        _ACTIVE = os.path.join(root(), "runs", run_id)
    else:
        _ACTIVE = None
    return _ACTIVE


def active_id():
    if not _ACTIVE:
        return ""
    return os.path.basename(os.path.normpath(_ACTIVE))


def active_base():
    return _ACTIVE


def base():
    return _ACTIVE or root()


def data_dir():
    d = os.path.join(base(), "05_analysis", "data")
    os.makedirs(d, exist_ok=True)
    return d


def figures_dir():
    d = os.path.join(base(), "06_figures")
    os.makedirs(d, exist_ok=True)
    return d


def report_dir():
    d = os.path.join(base(), "07_report")
    os.makedirs(d, exist_ok=True)
    return d


def list_batches():
    tools = runtime.tools_dir()
    import sys
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import runstore
    return runstore.list_batches(root())


def is_historical():
    return bool(_ACTIVE)
