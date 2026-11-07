# -*- coding: utf-8 -*-
"""界面偏好设置（字体大小等），与模拟参数 config.yaml 完全独立。

保存位置：08_gui/ui_settings.json（与 presets.yaml 同级）。
- 独立升级包不会覆盖它（make_upgrade_kit.sh 已排除）；
- 整体迁移包会和 presets.yaml 一起带走；
- 文件损坏/缺失时全部回落默认值，绝不影响启动。

目前只有一个设置项：
    font_scale   界面字体缩放系数，1.0 = 标准；范围 [MIN_SCALE, MAX_SCALE]
"""
import json
import os
import threading

from . import runtime

DEFAULTS = {"font_scale": 1.0}
MIN_SCALE = 0.85
MAX_SCALE = 1.5

_PATH = None          # 测试可重定向（functest 用临时目录）
_LOCK = threading.Lock()


def settings_path():
    """设置文件路径；测试可用 set_settings_path() 重定向。

    v2.0：界面偏好是用户数据，跟工作区走（安装目录可能只读）；
    源码开发布局下 workspace_root()==source_root，行为不变。
    """
    if _PATH:
        return _PATH
    try:
        base = runtime.workspace_root()
    except Exception:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "08_gui", "ui_settings.json")


def set_settings_path(path):
    global _PATH
    _PATH = path


def clamp_scale(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return DEFAULTS["font_scale"]
    return max(MIN_SCALE, min(MAX_SCALE, v))


def load():
    """读设置；缺文件/坏文件都回落默认值。"""
    data = dict(DEFAULTS)
    try:
        with open(settings_path(), encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            data.update({k: raw[k] for k in DEFAULTS if k in raw})
    except Exception:
        pass
    data["font_scale"] = clamp_scale(data.get("font_scale"))
    return data


def save(patch):
    """合并写回；写失败只打印提示，绝不抛异常影响界面。"""
    with _LOCK:
        data = load()
        data.update(patch)
        data["font_scale"] = clamp_scale(data.get("font_scale"))
        try:
            path = settings_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError as ex:
            print("[settings] 界面设置保存失败：%s" % ex)
    return data


def get_font_scale():
    return load()["font_scale"]


def set_font_scale(scale):
    save({"font_scale": clamp_scale(scale)})
    return clamp_scale(scale)
