#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
挑出"架构正确的那份 gmx 可执行文件"。

⚠️ 这个模块现在是 **mdplatform.gmx 的兼容壳**。
   真正的实现搬到了 tools/mdplatform/gmx.py（跨平台改造的一部分），
   这里只做转发，保留原有函数名，不惊动已有调用方
   （mdanalysis.py / qc_balance.py / build_system.py / 08_gui/gui/exporters.py）。

【当初为什么需要它】
conda 装出来的 GROMACS 会把二进制按 SIMD 指令集分目录放：
    envs/md/bin.ARM_NEON_ASIMD/gmx       <- Apple 芯片
    envs/md/bin.AVX2_256/gmx / bin.SSE2/gmx  <- x86（Windows/Linux）
envs/md/bin/gmx 本身只是一个 bash 包装脚本，靠 `uname -m` 猜该用哪个目录。
从 Finder 双击启动的 app 进程里这个判断会失手，于是去 exec 根本不存在的
bin.SSE2/gmx，报 "cannot execute"。所以这里不猜，直接按本机架构 + "文件真的
存在且可执行"来挑。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mdplatform import gmx as _g          # noqa: E402
from mdplatform import physical_cores     # noqa: E402,F401


def env_root(root):
    return _g.env_root(root)


def simd_dir(root):
    return _g.simd_dir(root)


def gmx_bin(root, path_override="", required=True):
    return _g.gmx_bin(root, path_override, required)


def env_with_gmx(root, env=None, path_override=""):
    return _g.env_with_gmx(root, env, path_override)


def which_machine():
    import platform
    return platform.machine()


def has_gpu(root, profile=None, gmx=None, env=None):
    return _g.has_gpu(root, profile, gmx, env)


def gpu_status(root, profile=None):
    return _g.gpu_status(root, profile)
