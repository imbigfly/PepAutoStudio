# -*- coding: utf-8 -*-
"""
平台抽象层 —— 让同一套代码在 macOS 与 WSL2/Linux 上都能跑。

只把"跟操作系统打交道"的事收在这里，其余（建模、跑 MD、分析、出图）全部共用：

    gmx.py       从哪找 gmx、有没有 GPU、mdrun 要不要加 GPU 卸载参数
    procman.py   后台托管：macOS 用 launchd，Linux/WSL 用 setsid 脱离终端
    procsig.py   暂停/继续/停止：Unix 用 SIGSTOP/SIGCONT/SIGTERM

平台信息统一由 Profile 描述；08_gui/config.yaml 的 runtime.* 可以覆盖。
"""
import os
import platform
import subprocess

MACOS, LINUX, WINDOWS = "macos", "linux", "windows"

SYSTEM_CN = {MACOS: "macOS", LINUX: "Linux / WSL2", WINDOWS: "Windows"}


def system_kind():
    s = platform.system().lower()
    if s == "darwin":
        return MACOS
    if s == "windows":
        return WINDOWS
    return LINUX


def physical_cores():
    """物理核数（不是超线程后的逻辑核数）。

    GROMACS 的 CPU 线程数给"物理核数"最划算：M3 上实测 8 线程反而不如 4 线程，
    因为超线程/能效核会互相抢资源。
    """
    kind = system_kind()
    try:
        if kind == MACOS:
            out = subprocess.run(["sysctl", "-n", "hw.physicalcpu"],
                                 capture_output=True, text=True,
                                 encoding="utf-8", errors="replace",
                                 timeout=5).stdout
            n = int(out.strip())
            if n > 0:
                return n
        elif kind == LINUX:
            pairs = set()
            with open("/proc/cpuinfo", encoding="utf-8",
                      errors="replace") as f:
                pid = cid = None
                for line in f:
                    if line.startswith("physical id"):
                        pid = line.split(":")[1].strip()
                    elif line.startswith("core id"):
                        cid = line.split(":")[1].strip()
                    elif not line.strip():
                        if pid is not None and cid is not None:
                            pairs.add((pid, cid))
                        pid = cid = None
            if pairs:
                return len(pairs)
    except Exception:
        pass
    n = os.cpu_count() or 1
    return max(1, n // 2) if n > 2 else n


def logical_cores():
    try:
        return len(os.sched_getaffinity(0))          # Linux
    except AttributeError:
        return os.cpu_count() or 1



class Profile(object):
    """一个平台档案。字段都能被 config.yaml 的 runtime.* 覆盖。"""

    def __init__(self, system=None, gmx_path="", device="自动（有 GPU 就用）",
                 gpu_id=0, mdrun_flags="", ntomp=0, parallel=0):
        self.system = system or system_kind()
        self.gmx_path = (gmx_path or "").strip()
        self.device = device or "自动（有 GPU 就用）"
        self.gpu_id = int(gpu_id or 0)
        self.mdrun_flags = (mdrun_flags or "").strip()
        self.ntomp = int(ntomp or 0)
        self.parallel = int(parallel or 0)

    # ---- 平台判定 ----
    @property
    def is_macos(self):
        return self.system == MACOS

    @property
    def is_linux(self):
        return self.system == LINUX

    @property
    def is_windows(self):
        return self.system == WINDOWS

    @property
    def system_cn(self):
        return SYSTEM_CN.get(self.system, self.system)

    # ---- 设备意图 ----
    @property
    def want_gpu(self):
        """用户是否明确要求用 GPU。'自动' 不算明确要求。"""
        return self.device.strip().startswith("强制 GPU")

    @property
    def forbid_gpu(self):
        return self.device.strip().startswith("强制 CPU")

    @property
    def auto_device(self):
        return not (self.want_gpu or self.forbid_gpu)

    def plan(self, n_tasks, has_gpu, meta_parallel=0, meta_ntomp=0):
        """定下"同时跑几条"与"每条几个线程"。

        两者的默认值是互相牵连的，所以一起算，避免出现
        "8 线程 × 2 条并发" 这种自己跟自己抢 CPU 的组合。

        - 有 GPU：1 条独占。GPU 只有一块，两条并发只会互相抢显存带宽，
          谁也不快；线程数给满物理核，让 CPU 侧（键合/通信）不拖后腿。
        - 纯 CPU：2 条 × (物理核/2)。M3 上实测 2×4 = 58.8 ns/day，
          比 1×8 (38.7) 快一半——能效核帮不上 GROMACS，反而互相拖。

        优先级：runtime.* 里的显式设置 > 界面预设（run_meta 的 parallel/nthreads）
        > 按平台自动。
        唯一的硬约束：一块 GPU 只能喂饱一条轨迹，所以有 GPU 时并发默认压到 1，
        除非用户在 runtime.parallel 里明确要求更多。
        """
        cores = physical_cores()
        gpu = bool(has_gpu) and not self.forbid_gpu
        if self.parallel > 0:
            par = self.parallel
        elif gpu:
            par = 1
        else:
            par = meta_parallel or max(1, min(2, cores // 4))
        par = max(1, min(par, max(1, n_tasks)))
        if self.ntomp > 0:
            nt = self.ntomp
        elif gpu:
            nt = cores
        else:
            nt = meta_ntomp or max(1, cores // par)
        nt = max(1, nt)
        return {"parallel": par, "ntomp": nt, "gpu": gpu}

    def describe(self):
        return ("平台=%s  CPU=%d 物理核/%d 逻辑核  gmx=%s  设备=%s  线程=%d  并发=%d"
                % (self.system_cn, physical_cores(), logical_cores(),
                   self.gmx_path or "自动定位", self.device,
                   self.ntomp or 0, self.parallel or 0))


def load_profile(runtime_cfg=None, system=None):
    """从 config.yaml 的 runtime.* 字典建 Profile（缺项用默认值）。"""
    d = dict(runtime_cfg or {})
    keep = ("gmx_path", "device", "gpu_id", "mdrun_flags", "ntomp", "parallel")
    kw = {k: d[k] for k in keep if k in d and d[k] is not None}
    return Profile(system=system, **kw)


def describe(runtime_cfg=None):
    return load_profile(runtime_cfg).describe()
