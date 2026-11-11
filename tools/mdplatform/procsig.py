# -*- coding: utf-8 -*-
"""
进程信号：暂停 / 继续 / 停止（v2.0 起三平台统一走 psutil）。

    macOS / Linux  ->  SIGSTOP / SIGCONT / SIGTERM（psutil 底层同此）
    Windows 原生   ->  NtSuspendProcess / NtResumeProcess / TerminateProcess
                       （psutil.Process.suspend/resume/terminate 直接给出）

v1.x 在 Windows 上只能返回"不支持暂停"；psutil 让 Windows 原生获得了与
SIGSTOP 等价的冻结语义——进程原地冻结、内存保留、CPU 归零，配合 GROMACS
检查点（-cpi）即可暂停/继续/优雅停止，三平台行为一致。

约定（沿用 v1.x）：
  - 按可执行文件名识别 mdrun 进程，不做命令行模糊匹配：否则任何命令行里
    恰好含 "gmx mdrun" 字样的进程（例如你正在敲的 grep）都会被误伤。
  - terminate 是"礼貌停止"：给 GROMACS 机会把检查点写完整，下次续跑。
"""
import os

try:
    import psutil
except ImportError:                                   # pragma: no cover
    psutil = None

GMX_NAMES = {"gmx", "gmx_mpi", "gmx_d", "gmx_mpi_d",
             "gmx.exe", "gmx_mpi.exe", "gmx_d.exe", "gmx_mpi_d.exe"}

_STOPPED = {psutil.STATUS_STOPPED, "T"} if psutil else {"T"}


def _require_psutil():
    if psutil is None:
        raise RuntimeError("缺少 psutil（跨平台进程管理依赖）。"
                           "请安装：python -m pip install psutil")


def _proc_in_root(proc, root):
    """进程是否属于指定工作区（按 cwd 判断，命令行兜底）。

    WSL 是共享的：旧项目 ~/ITIM2_MD 跑 REMD 时，全局按 gmx 进程名扫描会把
    它误判成当前项目，pause/stop 甚至可能误伤。mdrun 的 cwd 一定在
    工作区的 04_md/... 下，用它做归属判断最可靠。
    """
    if not root:
        return True
    real_root = os.path.realpath(root)
    try:
        cwd = proc.cwd()
    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
        cwd = ""
    if cwd:
        try:
            cwd_n = os.path.normcase(os.path.realpath(cwd))
            root_n = os.path.normcase(real_root)
            if os.path.commonpath([cwd_n, root_n]) == root_n:
                return True
        except ValueError:
            return False
        return False
    try:
        cmd = os.path.normcase(" ".join(proc.cmdline()))
    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
        return False
    return os.path.normcase(real_root) in cmd


def mdrun_procs(root=None):
    """正在跑的 mdrun 进程 -> [(pid, stat)]。

    root 非空时只返回属于该工作区的进程；stat 首字母 'T' = 处于冻结
    （即"暂停"状态）；POSIX 上是 SIGSTOP，Windows 上是 NtSuspendProcess，
    psutil 统一报告为 STATUS_STOPPED。
    """
    if psutil is None:
        return []
    res = []
    for p in psutil.process_iter(attrs=["pid", "name", "status"]):
        info = p.info or {}
        name = os.path.basename(str(info.get("name") or "")).lower()
        if name not in GMX_NAMES:
            continue
        try:
            if not _proc_in_root(p, root):
                continue
        except Exception:
            continue
        st = str(info.get("status") or "")
        res.append((str(info.get("pid")), "T" if st in _STOPPED else "R"))
    return res


def _act(pids, fn, verb):
    """对一组 pid 执行 psutil 动作，返回 (成功的 pid 列表, 失败说明列表)。"""
    _require_psutil()
    ok, bad = [], []
    for p in pids:
        try:
            fn(psutil.Process(int(p)))
            ok.append(str(p))
        except psutil.NoSuchProcess:
            bad.append("%s: 进程已不存在" % p)
        except psutil.AccessDenied:
            bad.append("%s: 权限不足（Windows 上必要时请用管理员运行）" % p)
        except (ValueError, TypeError) as ex:
            bad.append("%s: %s" % (p, ex))
        except Exception as ex:                       # pragma: no cover
            bad.append("%s: %s" % (p, ex))
    return ok, bad


def pause(pids=None, root=None):
    """冻结 mdrun（等价 SIGSTOP）。返回 (已暂停的 pid, 失败说明)。"""
    pids = pids or [p for p, _ in mdrun_procs(root)]
    if not pids:
        return [], ["没有正在运行的 mdrun"]
    return _act(pids, lambda proc: proc.suspend(), "暂停")


def resume(pids=None, root=None):
    """解冻 mdrun（等价 SIGCONT）。"""
    pids = pids or [p for p, _ in mdrun_procs(root)]
    if not pids:
        return [], ["没有找到被暂停的 mdrun"]
    return _act(pids, lambda proc: proc.resume(), "继续")


def terminate(pids=None, root=None):
    """礼貌停止（等价 SIGTERM），让 GROMACS 把检查点写完整。"""
    pids = pids or [p for p, _ in mdrun_procs(root)]
    if not pids:
        return [], ["没有正在运行的 mdrun"]
    return _act(pids, lambda proc: proc.terminate(), "停止")


def kill(pids):
    """强制结束。"""
    return _act(pids, lambda proc: proc.kill(), "强制结束")


def frozen_count(root=None):
    """被冻结的 mdrun 个数。"""
    return sum(1 for _, s in mdrun_procs(root) if s.startswith("T"))
