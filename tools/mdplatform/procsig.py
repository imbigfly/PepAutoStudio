# -*- coding: utf-8 -*-
"""
进程信号：暂停 / 继续 / 停止。

Unix（macOS / Linux / WSL）直接映射到 SIGSTOP / SIGCONT / SIGTERM。
Windows 没有 SIGSTOP 这种"冻结"语义，这里如实返回"不支持"，
由调用方降级成"停止并写检查点，下次续跑"——不要假装能暂停。
"""
import os
import signal
import subprocess

from . import WINDOWS, system_kind

GMX_COMM = ("gmx", "gmx_mpi", "gmx_d", "gmx_mpi_d", "gmx.exe", "gmx_mpi.exe")


def mdrun_procs():
    """正在跑的 mdrun 进程 -> [(pid, stat)]。

    stat 首字母 'T' = 处于 SIGSTOP 冻结（即"暂停"状态）。

    按可执行文件名判断，不拿命令行做模糊匹配：否则任何命令行里恰好含
    "gmx mdrun" 字样的进程（例如你正在敲的 `pgrep -fl "gmx mdrun"`）
    都会被误判成"有计算在跑"。
    """
    if system_kind() == WINDOWS:
        return _windows_procs()
    try:
        out = subprocess.run(["ps", "-Ao", "pid=,stat=,comm="],
                             capture_output=True, text=True,
                             encoding="utf-8", errors="replace",
                             timeout=10).stdout
    except Exception:
        return []
    res = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, stat, comm = parts
        if os.path.basename(comm.strip()) in GMX_COMM:
            res.append((pid.strip(), stat.strip()))
    return res


def _windows_procs():
    """Windows 原生（我们不用，但别让状态页直接崩）。"""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq gmx.exe", "/NH"],
                             capture_output=True, text=True,
                             encoding="utf-8", errors="replace",
                             timeout=15).stdout
    except Exception:
        return []
    res = []
    for line in out.splitlines():
        cols = [c for c in line.split() if c]
        if len(cols) >= 2 and cols[0].lower().startswith("gmx"):
            res.append((cols[1], "R"))
    return res


def _send(pids, sig, verb):
    if system_kind() == WINDOWS:
        return [], ["Windows 原生不支持 %s（没有 SIGSTOP 语义）。"
                    "请改用「停止 → 从检查点续跑」。" % verb]
    ok, bad = [], []
    for p in pids:
        try:
            os.kill(int(p), sig)
            ok.append(str(p))
        except (ProcessLookupError, PermissionError, OSError) as ex:
            bad.append("%s: %s" % (p, ex))
    return ok, bad


def pause(pids=None):
    """冻结（SIGSTOP）。返回 (已暂停的 pid, 失败说明)。"""
    pids = pids or [p for p, _ in mdrun_procs()]
    if not pids:
        return [], ["没有正在运行的 mdrun"]
    return _send(pids, signal.SIGSTOP, "暂停")


def resume(pids=None):
    """解冻（SIGCONT）。"""
    pids = pids or [p for p, _ in mdrun_procs()]
    if not pids:
        return [], ["没有找到被暂停的 mdrun"]
    return _send(pids, signal.SIGCONT, "继续")


def terminate(pids=None):
    """礼貌停止（SIGTERM），让 GROMACS 把检查点写完整。"""
    pids = pids or [p for p, _ in mdrun_procs()]
    if not pids:
        return [], ["没有正在运行的 mdrun"]
    return _send(pids, signal.SIGTERM, "停止")


def kill(pids):
    return _send(pids, signal.SIGKILL, "强制结束")


def frozen_count():
    """被冻结的 mdrun 个数。"""
    return sum(1 for _, s in mdrun_procs() if s.startswith("T"))
