# -*- coding: utf-8 -*-
"""
gmx 定位 + GPU 能力探测 + mdrun 参数。

【为什么要自己定位 gmx，而不用 conda 的 envs/md/bin/gmx】
conda 装出来的 GROMACS 会把二进制按 SIMD 指令集分目录：
    envs/md/bin.ARM_NEON_ASIMD/gmx     <- Apple 芯片
    envs/md/bin.AVX2_256/gmx / bin.SSE2/gmx  <- x86
bin/gmx 只是个 bash 包装脚本，靠 `uname -m` 猜目录。从 Finder 双击启动的
app 里这个判断会失手，于是 exec 一个不存在的 bin.SSE2/gmx。
这里不猜：按本机架构 + "文件真的在且可执行"来挑。
"""
import glob
import os
import platform
import re
import subprocess

from . import LINUX, WINDOWS, hidden_subprocess_kwargs

# 本机架构 -> 候选 SIMD 目录，按优先级排列
_ORDER = {
    "arm64":   ["ARM_NEON_ASIMD", "ARM_NEON", "SSE2"],
    "aarch64": ["ARM_NEON_ASIMD", "ARM_NEON", "SSE2"],
    "ppc64le": ["IBM_VSX", "SSE2"],
    "x86_64":  ["AVX2_256", "AVX_256", "SSE2"],
    "amd64":   ["AVX2_256", "AVX_256", "SSE2"],
}

# GPU 全卸载参数：对小体系（2 万原子级）能拿到最好的吞吐。
# nstlist 必须 >= 20 才能配合 -update gpu（mdp 里已经是 20）。
GPU_MDRUN_FLAGS = ["-nb", "gpu", "-pme", "gpu", "-pmefft", "gpu",
                   "-bonded", "gpu", "-update", "gpu"]


def env_root(root):
    """GROMACS 环境目录。

    解析链：安装布局 <代码根>/runtime/envs/md → 源码布局 <代码根>/01_setup/envs/md
    → v1.x 旧工作区 <工作区>/01_setup/envs/md（老项目导入后就地可跑）。
    """
    from . import env_dir          # 局部导入避免循环依赖
    return env_dir(root)


def _exe_candidates(name, mpi=False):
    """一个 SIMD 目录里的可执行文件候选名。

    Windows 原生构建产 .exe；MPI 构建（MS-MPI）产 gmx_mpi[.exe]。
    """
    names = ([name + "_mpi", name] if mpi else [name])
    out = []
    for n in names:
        out += [n + ".exe", n] if os.name == "nt" else [n, n + ".exe"]
    return out


_GPU_CACHE = None


def nvidia_present_cached():
    """便宜的 NVIDIA 探测（带缓存）：只为挑 CUDA 构建，不做完整 GPU 校验。

    has_gpu() 才是权威校验（gmx -version 的 CUDA 支持 + nvidia-smi 复核）；
    这里只回答"这台机器有没有 NVIDIA 驱动在"，足够决定要不要优先选
    bin.CUDA_* 目录。CUDA 构建在无 GPU 机器上也能跑 CPU（自动回退）。
    """
    global _GPU_CACHE
    if _GPU_CACHE is None:
        _GPU_CACHE = nvidia_smi_exe() is not None
    return _GPU_CACHE


def _pick_in_dir(base, subdir_name, mpi=False):
    """在 bin.<subdir> 里挑可执行的 gmx；没有返回 None。"""
    d = os.path.join(base, "bin." + subdir_name)
    if not os.path.isdir(d):
        return None
    for exe in _exe_candidates("gmx", mpi=mpi):
        p = os.path.join(d, exe)
        if os.access(p, os.X_OK):
            return p
    return None


def simd_dir(root, mpi=False):
    """返回本机该用的 SIMD 子目录名（如 ARM_NEON_ASIMD）；挑不到返回 None。

    有 NVIDIA 驱动时优先挑 bin.CUDA_<SIMD>（v2.0 Windows 自建 CUDA 构建
    就按这个约定放置）；同一 SIMD 名下 CUDA 目录优先、CPU 目录兜底。

    mpi=True（REMD 需要 -multidir）时优先挑 bin.MPI_CUDA_<SIMD> /
    bin.MPI_<SIMD>（MS-MPI 构建）；没有 MPI 构建则回退普通构建，
    由 remd.mpi_support 给出明确报错而不是静默出错。
    """
    base = env_root(root)
    mach = platform.machine().lower()
    cands = _ORDER.get(mach, []) + ["AVX2_256", "AVX_256", "ARM_NEON_ASIMD", "SSE2"]
    prefer_cuda = nvidia_present_cached()
    if mpi:
        for name in cands:
            for prefix in (("MPI_CUDA_", "MPI_") if prefer_cuda else ("MPI_",)):
                if _pick_in_dir(base, prefix + name, mpi=True):
                    return prefix + name
    for pass_cuda in ((True, False) if prefer_cuda else (False,)):
        for name in cands:
            if _pick_in_dir(base, ("CUDA_" + name) if pass_cuda else name):
                return ("CUDA_" + name) if pass_cuda else name
    return None


def mpi_bin_dir():
    """MS-MPI 的 mpiexec 所在目录（Windows；未装返回 None）。

    REMD 需要外部 MPI 启动器。MS-MPI 官方安装位置：
    C:\\Program Files\\Microsoft MPI\\Bin。也认 MSMPI_BIN 环境变量。
    """
    cands = []
    if os.environ.get("MSMPI_BIN"):
        cands.append(os.environ["MSMPI_BIN"])
    cands += [r"C:\Program Files\Microsoft MPI\Bin",
              r"C:\Program Files (x86)\Microsoft MPI\Bin"]
    for d in cands:
        if os.path.isfile(os.path.join(d, "mpiexec.exe")):
            return d
    return None


def _env_gmx_override():
    """显式指定的 gmx（PEPEASE_GMX / 旧的 ITIM2_GMX）。

    WSL 适配层会把 PEPEASE_GMX 指向 md_mpi/bin/gmx_mpi；原生用户也可以
    用 ITIM2_GMX 覆盖。路径不存在时忽略，避免把环境变量笔误变成硬失败。
    """
    for name in ("PEPEASE_GMX", "ITIM2_GMX"):
        p = os.environ.get(name, "").strip()
        if p and os.path.exists(p):
            return p
    return ""


def gmx_bin(root, path_override="", required=True, mpi=False):
    """返回真实 gmx 的绝对路径（不是 bin/gmx 那个包装脚本）。

    path_override 非空时直接用它 —— Windows 原生自编译或自定义安装走这条。
    mpi=True 时优先 MPI 构建（REMD 的 -multidir 前提），没有则回退普通构建。
    """
    if path_override:
        p = os.path.expanduser(path_override)
        if not os.path.exists(p):
            raise RuntimeError("runtime.gmx_path 指向的文件不存在：%s" % p)
        return p
    override = _env_gmx_override()
    if override:
        return override
    base = env_root(root)
    name = simd_dir(root, mpi=mpi)
    if name:
        p = _pick_in_dir(base, name, mpi=("MPI_" in name))
        if p:
            return p
    for pat in ("bin.*/gmx", "bin.*/gmx.exe", "bin.*/gmx_mpi", "bin.*/gmx_mpi.exe"):
        for p in sorted(glob.glob(os.path.join(base, pat))):
            if os.access(p, os.X_OK):
                return p
    # 有些 conda 构建只有 bin/gmx 或 bin/gmx_mpi（没有 SIMD 子目录）。
    # MPI 环境常常只提供 gmx_mpi，普通分析（trjconv）也应该能用它。
    for exe in ("gmx_mpi", "gmx_mpi.exe", "gmx", "gmx.exe"):
        p = os.path.join(base, "bin", exe)
        if os.path.exists(p) and os.access(p, os.X_OK):
            return p
    # Windows 原生布局（conda 没有 win-64 版 gromacs，这里只是兜底）
    for p in (os.path.join(base, "Library", "bin", "gmx.exe"),
              os.path.join(base, "Scripts", "gmx.exe"),
              os.path.join(base, "bin", "gmx.exe")):
        if os.path.exists(p):
            return p
    if not required:
        return None
    raise RuntimeError(
        "在 %s 下找不到可执行的 gmx（bin.* 目录都不存在或没有执行权限）。"
        "请先跑 01_setup/install.sh 安装项目环境，或在 config.yaml 的 "
        "runtime.gmx_path 里指定 gmx 的绝对路径。" % base)


def env_with_gmx(root, env=None, path_override="", mpi=False):
    """在给定环境变量里把 gmx 所在目录插到 PATH 最前面。

    这样连被包装脚本间接调用的子命令也能拿到对的 gmx；
    GPU 版还要把 CUDA 运行时的 lib 目录带上（conda 装在 env 里，同目录）。
    mpi=True 时把 MS-MPI 的 mpiexec 目录也带上（REMD 启动器）。
    """
    e = dict(os.environ if env is None else env)
    override = (path_override or "").strip() or _env_gmx_override()
    if override:
        d = os.path.dirname(os.path.abspath(os.path.expanduser(override)))
    else:
        base = env_root(root)
        name = simd_dir(root, mpi=mpi)
        if name:
            d = os.path.join(base, "bin." + name)
        else:
            # 只有 bin/gmx 或 bin/gmx_mpi 的 conda MPI 环境：
            # 让 mpirun / pymol / mkdssp 也能从同一目录找到。
            cand = os.path.join(base, "bin")
            d = cand if os.path.isdir(cand) else None
    extra = []
    if d and os.path.isdir(d):
        extra.append(d)
    if mpi:
        mpi_dir = mpi_bin_dir()
        if mpi_dir:
            extra.append(mpi_dir)
    if extra:
        parts = [p for p in e.get("PATH", "").split(os.pathsep)
                 if p and p not in extra]
        e["PATH"] = os.pathsep.join(extra + parts)
        if d:
            e["GMXBIN"] = d
    return e


def gmx_version(gmx, env=None, timeout=30):
    """跑 `gmx -version`，返回 (rc, 输出文本)。"""
    try:
        p = subprocess.run([gmx, "-version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           env=env, timeout=timeout,
                           **hidden_subprocess_kwargs())
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as ex:
        return 1, "运行 %s -version 失败：%s" % (gmx, ex)


def _parse_gpu_support(text):
    """从 `gmx -version` 输出里取 GPU support 那一行。"""
    m = re.search(r"^\s*GPU support:\s*(.+?)\s*$", text, re.M)
    return m.group(1).strip() if m else ""


def nvidia_smi_exe():
    """找 nvidia-smi 可执行文件；找不到返回 None。"""
    from shutil import which
    for cand in ("nvidia-smi", "/usr/bin/nvidia-smi", "/usr/lib/wsl/lib/nvidia-smi",
                 "/usr/local/cuda/bin/nvidia-smi"):
        if os.path.isabs(cand):
            if os.path.exists(cand):
                return cand
        else:
            exe = which(cand)
            if exe:
                return exe
    return None


def nvidia_smi():
    """返回 (可用, 说明)。用 nvidia-smi 复核——conda 的 CUDA 构建靠驱动提供的
    __cuda 虚拟包，装了 CUDA 版但驱动不对时，这里能提前发现。"""
    exe = nvidia_smi_exe()
    if not exe:
        return False, "找不到 nvidia-smi（没有 NVIDIA 显卡，或驱动没装）"
    try:
        p = subprocess.run([exe, "--query-gpu=name,driver_version,memory.total",
                            "--format=csv,noheader"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=20, **hidden_subprocess_kwargs())
        out = (p.stdout or "").strip()
        if p.returncode == 0 and out:
            return True, out.splitlines()[0]
        return False, (p.stderr or out or "nvidia-smi 执行失败").strip()[:200]
    except Exception as ex:
        return False, "nvidia-smi 执行异常：%s" % ex


def has_gpu(root, profile=None, gmx=None, env=None):
    """返回 (bool, 说明文字)。

    三重确认，避免"以为有 GPU 结果 mdrun 报错":
      1) gmx 自己的 GPU support 行里要有 CUDA/OpenCL
      2) nvidia-smi 能看到卡
      3) profile 里没有明确要求强制 CPU
    """
    gmx = gmx or gmx_bin(root, getattr(profile, "gmx_path", ""), required=False)
    if not gmx:
        return False, "还没有 gmx，无法判断"
    rc, out = gmx_version(gmx, env=env)
    sup = _parse_gpu_support(out)
    if rc != 0:
        return False, "gmx -version 失败：%s" % out.strip()[:160]
    if not sup:
        return False, "gmx -version 里没有 GPU support 行"
    if sup.upper() in ("NONE", "DISABLED"):
        return False, "这个 gmx 编译时没有启用 GPU（GPU support: %s）" % sup
    if "CUDA" not in sup.upper():
        # OpenCL 理论上也能用，但本项目只按 CUDA 调参
        return False, "GPU support = %s（非 CUDA，未按 GPU 调参）" % sup
    ok, detail = nvidia_smi()
    if not ok:
        return False, "gmx 支持 CUDA，但 %s" % detail
    return True, "GPU support: %s；%s" % (sup, detail)


def gpu_usage(gpu_id=0):
    """当前 GPU 利用率与显存占用 -> dict 或 None（没有 NVIDIA 卡时）。"""
    exe = nvidia_smi_exe()
    if not exe:
        return None
    try:
        p = subprocess.run(
            [exe, "-i", str(int(gpu_id or 0)),
             "--query-gpu=name,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10, **hidden_subprocess_kwargs())
        out = (p.stdout or "").strip().splitlines()
        if p.returncode != 0 or not out:
            return None
        cols = [c.strip() for c in out[0].split(",")]
        if len(cols) < 4:
            return None
        return {"name": cols[0], "util_pct": float(cols[1]),
                "mem_used_mb": float(cols[2]), "mem_total_mb": float(cols[3])}
    except Exception:
        return None


def mdrun_flags(profile, gpu_ready):
    """mdrun 的 GPU 卸载参数。"""
    if getattr(profile, "mdrun_flags", ""):
        return profile.mdrun_flags.split()
    if gpu_ready and not profile.forbid_gpu:
        return list(GPU_MDRUN_FLAGS) + ["-gpu_id", str(profile.gpu_id)]
    return []


def gpu_status(root, profile=None):
    """给界面/状态页用的小结。"""
    from . import system_kind
    gmx = gmx_bin(root, getattr(profile, "gmx_path", ""), required=False)
    if not gmx:
        return {"available": False, "gmx": None, "device": "—",
                "detail": "未安装 gmx"}
    env = env_with_gmx(root, None, getattr(profile, "gmx_path", "") or "")
    ok, detail = has_gpu(root, profile, gmx=gmx, env=env)
    dev = "—"
    usage = None
    if ok:
        usage = gpu_usage(getattr(profile, "gpu_id", 0))
        _, dev = nvidia_smi()
        if usage:
            dev = usage["name"]
    return {"available": bool(ok), "gmx": gmx, "device": dev,
            "usage": usage, "detail": detail, "system": system_kind()}
