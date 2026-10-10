#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ITIM-2 分子模拟配置台 —— 启动入口"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui.main_window import run
if __name__ == "__main__":
    run()
