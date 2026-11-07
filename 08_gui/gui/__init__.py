# -*- coding: utf-8 -*-
"""肽省心 · 多肽分子模拟全流程工作台"""

APP_NAME = "肽省心"
APP_NAME_EN = "PepEase"
APP_CATEGORY = "多肽分子模拟全流程工作台"
APP_SLOGAN = "从一条序列，到一份可交付的分子模拟报告。"

__version__ = "2.0.0"

# v2.0 起绑定 PySide6。必须在任何 gui 子模块（titlefix/charts/...）导入前设置：
# matplotlib 的 qt 后端（backend_qtagg）靠 QT_API 选择绑定，而环境里同时存在
# PyQt5（pymol-open-source 的运行时依赖，PyMOL 以独立子进程使用），不显式指定
# 会随机选错绑定，造成同进程加载两套 Qt 而崩溃。
import os as _os
_os.environ.setdefault("QT_API", "pyside6")

from . import titlefix as _titlefix

_titlefix.install()
