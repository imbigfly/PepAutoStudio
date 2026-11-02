# -*- coding: utf-8 -*-
"""界面的「版本号 + 打包时间」—— 唯一来源。

以前版本号在三处各写各的，互相对不上：

    gui/__init__.py        __version__ = "1.0.0"
    gui/main_window.py     标题栏写死 "v1.0"
    mockup.html            设计稿写死 "界面设计稿 v1"
    build_app.sh           Info.plist 写死 "1.0" / "1.0.0"

现在统一从这里取，并且带上时间戳，这样一看就知道手上这份界面是
什么时候打包出来的。

时间的取法：
  1. 优先读 08_gui/BUILD_INFO.json 里的 built_at —— 由生成/打包脚本写入，
     代表「这份东西是什么时候被打包的」；
  2. 没有这个文件时，退回「gui 目录下 .py 的最后修改时间」，
     并且把来源标成 source，避免把「源码改动时间」冒充成「打包时间」。
"""
import json
import os
import time

from . import __version__ as VERSION
from . import runtime

FMT = "%Y-%m-%d %H:%M:%S"

GUI_DIR = runtime.gui_dir()
INFO_PATH = (runtime.resource_path("08_gui", "BUILD_INFO.json")
             if runtime.is_frozen() else os.path.join(GUI_DIR, "BUILD_INFO.json"))


def _source_mtime():
    """gui/ 下所有 .py 的最新修改时间（没有 BUILD_INFO.json 时的兜底）。"""
    newest = 0.0
    for root, _dirs, files in os.walk(os.path.join(GUI_DIR, "gui")):
        for name in files:
            if name.endswith(".py"):
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(root, name)))
                except OSError:
                    pass
    if not newest:
        newest = os.path.getmtime(os.path.abspath(__file__))
    return newest


def build_info():
    """-> (版本号, 时间字符串, 来源)   来源 ∈ {'packaged', 'source'}"""
    version = VERSION
    stamp = ""
    try:
        with open(INFO_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        version = str(data.get("version") or version)
        stamp = str(data.get("built_at") or "").strip()
    except (OSError, ValueError):
        pass
    if stamp:
        return version, stamp, "packaged"
    return version, time.strftime(FMT, time.localtime(_source_mtime())), "source"


def version_label(prefix="v", word_packaged="打包于", word_source="源码"):
    """标题栏用的一行字。

    例：v1.0.0 · 打包于 2026-10-10 12:40:12
        v1.0.0 · 源码 2026-10-10 12:40:12   （还没打过包时的兜底写法）
    """
    version, stamp, source = build_info()
    word = word_packaged if source == "packaged" else word_source
    return "%s%s · %s %s" % (prefix, version, word, stamp)


def write_build_info(version=None, when=None):
    """由生成/打包脚本调用：把此刻记成「打包时间」。"""
    version = version or VERSION
    when = when or time.strftime(FMT)
    with open(INFO_PATH, "w", encoding="utf-8") as fh:
        json.dump({"version": version, "built_at": when}, fh,
                  ensure_ascii=False, indent=2)
        fh.write("\n")
    return version, when
