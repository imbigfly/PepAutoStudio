#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""肽省心 · 多肽分子模拟全流程工作台 —— 启动入口"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui import runtime
runtime.bootstrap()
from gui.main_window import run
if __name__ == "__main__":
    run()
