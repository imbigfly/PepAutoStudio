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


def hidden_subprocess_kwargs():
    """Windows GUI 启动控制台子进程时隐藏黑窗口。

    安装版的界面是 pythonw.exe（没有控制台）。此时再启动 python.exe /
    wsl.exe / gmx.exe 这类控制台程序，Windows 会给每个子进程新建一个
    cmd/终端窗口——状态轮询每 5 秒一次，用户就会看到"疯狂弹窗"。
    CREATE_NO_WINDOW + STARTF_USESHOWWINDOW 让子进程完全无窗口运行。
    其他平台返回空 dict，调用方直接 ** 展开即可。
    """
    if os.name != "nt":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    si = subprocess.STARTUPINFO()
    si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
    si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {"creationflags": flags, "startupinfo": si}


# ---------------------------------------------------------------- 代码层/运行时定位
# v2.0 起产品分「安装目录（只读：代码+runtime）」与「用户工作区（数据）」两层。
# 源码开发布局下两层重合（都在仓库根）；安装布局下 runtime 在安装目录的
# runtime/ 子目录。引擎侧一律经这里的解析器取代码层路径，不要拿工作区根拼。

def code_root():
    """产品代码层根目录（tools/ 的上一层）。

    源码布局 = 仓库根；安装布局 = 安装目录（runtime/、tools/、gui/ 的父目录）。
    注意是三层 dirname：__file__（tools/mdplatform/__init__.py）→ mdplatform →
    tools → 代码根。少一层会得到 tools/，开发模式下靠工作区兜底掩盖、
    换到导入工作区/安装布局立刻坏——这是 E2E 导入测试抓出来的。
    """
    return os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.realpath(__file__))))


def runtime_root(root=None):
    """运行时根目录：runtime/envs/md 优先（安装布局），01_setup 回退（源码布局）。

    root 参数是用户工作区根，仅用于最后兜底：v1.x 旧工作区把 conda 环境
    放在工作区里（<root>/01_setup/envs/md），老项目导入后仍能就地找到。
    """
    code = code_root()
    for base in (os.path.join(code, "runtime"), os.path.join(code, "01_setup")):
        if os.path.isdir(os.path.join(base, "envs", "md")):
            return base
    if root:
        legacy = os.path.join(root, "01_setup")
        if os.path.isdir(os.path.join(legacy, "envs", "md")):
            return legacy
    return os.path.join(code, "01_setup")


def env_dir(root=None):
    """conda 环境目录（envs/md）。

    PEPEASE_ENV_PREFIX 是执行环境适配层（execenv）注入的显式覆盖：
    WSL 里引擎环境可能不在代码层 runtime/envs/md 下，必须让所有子进程
    （mdruns / mdanalysis / mdstatus）看到同一个前缀。
    """
    override = os.environ.get("PEPEASE_ENV_PREFIX", "").strip()
    if override:
        return override
    return os.path.join(runtime_root(root), "envs", "md")


def mamba_prefix(root=None):
    """MAMBA_ROOT_PREFIX（conda 包缓存根）。"""
    override = os.environ.get("PEPEASE_MAMBA_ROOT", "").strip()
    if override:
        return override
    return os.path.join(runtime_root(root), "mamba")


def micromamba_bin(root=None):
    """项目自带 micromamba 可执行文件（可能不存在，调用方需判空）。"""
    override = os.environ.get("PEPEASE_MICROMAMBA", "").strip()
    if override and os.path.isfile(override):
        return override
    p = os.path.join(runtime_root(root), "bin", "micromamba")
    return p if os.path.isfile(p) else None


def fflib():
    """项目自带力场库（amber99sb-ildn-idp.ff 所在目录），供 GMXLIB 用。"""
    return os.path.join(code_root(), "tools", "forcefields")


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
                 gpu_id=0, mdrun_flags="", ntomp=0, parallel=0,
                 exec_env="native", wsl_distro="", wsl_env_prefix="",
                 wsl_gmx_path=""):
        self.system = system or system_kind()
        self.gmx_path = (gmx_path or "").strip()
        self.device = device or "自动（有 GPU 就用）"
        self.gpu_id = int(gpu_id or 0)
        self.mdrun_flags = (mdrun_flags or "").strip()
        self.ntomp = int(ntomp or 0)
        self.parallel = int(parallel or 0)
        # 执行环境：native / wsl。run_meta 里记录本次实际执行环境，
        # 状态/日志/报告都据此判断，不依赖当前 GUI 所在平台。
        self.exec_env = (exec_env or "native").strip().lower()
        self.wsl_distro = (wsl_distro or "").strip()
        self.wsl_env_prefix = (wsl_env_prefix or "").strip()
        self.wsl_gmx_path = (wsl_gmx_path or "").strip()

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
        # 受限登录会话（cgroup cpuset）可能只有 2 个 CPU：物理核数要按
        # sched_getaffinity 的可用 CPU 封顶，否则 -ntomp 32 会严重过度订阅。
        cores = max(1, min(physical_cores(), logical_cores()))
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
        env = "WSL" if self.exec_env == "wsl" else "本机"
        return ("平台=%s  执行环境=%s%s  CPU=%d 物理核/%d 逻辑核  gmx=%s  "
                "设备=%s  线程=%d  并发=%d"
                % (self.system_cn, env,
                   ("（%s）" % self.wsl_distro) if self.wsl_distro else "",
                   physical_cores(), logical_cores(),
                   self.gmx_path or "自动定位", self.device,
                   self.ntomp or 0, self.parallel or 0))


def load_profile(runtime_cfg=None, system=None):
    """从 config.yaml 的 runtime.* 字典建 Profile（缺项用默认值）。"""
    d = dict(runtime_cfg or {})
    keep = ("gmx_path", "device", "gpu_id", "mdrun_flags", "ntomp", "parallel",
            "exec_env", "wsl_distro", "wsl_env_prefix", "wsl_gmx_path")
    kw = {k: d[k] for k in keep if k in d and d[k] is not None}
    return Profile(system=system, **kw)


def describe(runtime_cfg=None):
    return load_profile(runtime_cfg).describe()
