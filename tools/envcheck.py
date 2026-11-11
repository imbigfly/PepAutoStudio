#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""执行环境自检（本机 / WSL2 共用）。

用法：
    python tools/envcheck.py --root <工作区> --json          # 本机
    # 在 WSL 里由引擎 Python 调用：
    ~/.pepease/runtime/envs/md/bin/python tools/envcheck.py \
        --root /mnt/d/DNA-TEST-LOCAL --json --require-mpi --gmx .../gmx_mpi

输出（--json）：
    ok / kind / distro / python / python_version / env_prefix / gmx /
    gmx_version / mpi / mpi_detail / cuda / nvidia / workspace_writable /
    packages / issues / warnings

退出码：ok=0；有 issue=1（GUI 以 JSON 的 issues 为准）。
"""
import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from mdplatform import execenv  # noqa: E402
from mdplatform import gmx as gmxmod  # noqa: E402


def _spec(name):
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _which(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return ""


def _gmx_version(gmx, env=None):
    try:
        p = subprocess.run([gmx, "--version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env,
                           timeout=30)
        return (p.stdout or "") + (p.stderr or "")
    except Exception as ex:
        return "运行 gmx --version 失败：%s" % ex


def _parse_gmx(text):
    info = {"version": "", "mpi": "", "gpu": "", "has_external_mpi": None}
    for line in (text or "").splitlines():
        low = line.lower()
        if "gromacs version:" in low and not info["version"]:
            info["version"] = line.split(":", 1)[1].strip()
        elif "mpi library:" in low and not info["mpi"]:
            info["mpi"] = line.split(":", 1)[1].strip()
        elif "gpu support:" in low and not info["gpu"]:
            info["gpu"] = line.split(":", 1)[1].strip()
    lib = (info["mpi"] or "").strip()
    if lib:
        low = lib.lower()
        info["has_external_mpi"] = not (
            "thread_mpi" in low or "built in" in low or "built-in" in low)
    return info


def check(root, gmx_path="", env_prefix="", require_mpi=False,
          distro="", timeout=30):
    root = os.path.realpath(root)
    kind = os.environ.get("PEPEASE_EXEC_ENV", "").strip().lower() or "native"
    python = sys.executable
    issues, warnings = [], []
    packages = {}

    # ---- Python / 环境前缀 ----
    ver = sys.version_info
    if ver < (3, 9):
        issues.append("Python 版本过低（%s），需要 3.9+。" % platform.python_version())

    env_prefix = env_prefix or os.environ.get("PEPEASE_ENV_PREFIX", "").strip()
    if kind == "wsl" and not env_prefix:
        issues.append("没有解析到 WSL 引擎环境（PEPEASE_ENV_PREFIX 为空）。")
    for name, required, label in (
            ("yaml", True, "PyYAML"),
            ("psutil", True, "psutil"),
            ("numpy", False, "numpy"),
            ("scipy", False, "scipy"),
            ("pandas", False, "pandas"),
            ("matplotlib", False, "matplotlib"),
            ("MDAnalysis", False, "MDAnalysis"),
            ("mdtraj", False, "mdtraj"),
            ("openpyxl", False, "openpyxl")):
        ok = _spec(name)
        packages[name] = ok
        if not ok:
            (issues if required else warnings).append(
                "Python 包缺失：%s（%s）" % (name, label))

    dssp = _which("mkdssp", "dssp")
    pymol = _which("pymol")
    if not dssp:
        warnings.append("没有找到 mkdssp/dssp：二级结构会走 mdtraj 兜底，"
                        "结果口径与 DSSP 八类不同。")
    if not pymol:
        warnings.append("没有找到 pymol：自动出图会跳过（模拟与数据不受影响）。")
    packages["dssp_bin"] = dssp
    packages["pymol_bin"] = pymol

    # ---- GROMACS / MPI ----
    gmx = (gmx_path or os.environ.get("PEPEASE_GMX", "").strip()
           or os.environ.get("ITIM2_GMX", "").strip())
    if not gmx:
        try:
            gmx = gmxmod.gmx_bin(root, required=False, mpi=require_mpi) or ""
        except Exception as ex:
            warnings.append("自动定位 gmx 失败：%s" % ex)
            gmx = ""
    if not gmx or not os.path.exists(gmx):
        issues.append("找不到 gmx 可执行文件%s。"
                      % (("：%s" % gmx) if gmx else ""))
        gmx_text, gmx_info = "", {}
    else:
        gmx_text = _gmx_version(gmx)
        gmx_info = _parse_gmx(gmx_text)
        if not gmx_info.get("version"):
            issues.append("gmx --version 没有报告版本：%s" % gmx)
        if require_mpi:
            if gmx_info.get("has_external_mpi") is False:
                issues.append(
                    "当前 GROMACS 是内置 thread_mpi（%s），不能跑 REMD 的 -multidir。"
                    "需要外部 MPI 构建（md_mpi 环境）。" % (gmx_info.get("mpi") or "?"))
            elif gmx_info.get("has_external_mpi") is None:
                issues.append("gmx --version 没有报告 MPI library，无法确认 REMD 能力。")

    mpirun = ""
    if gmx:
        for name in ("mpirun", "mpiexec"):
            p = os.path.join(os.path.dirname(os.path.abspath(gmx)), name)
            if os.path.exists(p):
                mpirun = p
                break
    if not mpirun:
        mpirun = _which("mpirun", "mpiexec")
    if require_mpi and not mpirun:
        issues.append("找不到 mpirun/mpiexec：REMD 无法启动多副本。")
    if require_mpi and mpirun:
        try:
            v = subprocess.run([mpirun, "--version"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=15)
            if v.returncode != 0:
                warnings.append("mpirun --version 返回 %s；仍会尝试启动。"
                                % v.returncode)
        except Exception as ex:
            warnings.append("mpirun 无法执行：%s" % ex)

    # ---- GPU ----
    nvidia = _which("nvidia-smi")
    nvidia_name = ""
    if nvidia:
        try:
            p = subprocess.run(
                [nvidia, "--query-gpu=name,driver_version",
                 "--format=csv,noheader"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=20)
            nvidia_name = (p.stdout or "").strip().splitlines()[0] \
                if (p.stdout or "").strip() else ""
        except Exception:
            nvidia_name = ""
    cuda = bool(gmx_info.get("gpu") and "cuda" in
                (gmx_info.get("gpu") or "").lower())
    if not nvidia:
        warnings.append("WSL 里看不到 nvidia-smi：REMD 将以纯 CPU 运行（会慢很多）。")
    elif not cuda:
        warnings.append("gmx 构建没有 CUDA 支持：REMD 将以纯 CPU 运行。")

    # ---- 工作区 ----
    md = os.path.join(root, "04_md")
    workspace_ok = os.path.isdir(md)
    if not workspace_ok:
        issues.append("工作区里没有 04_md/：%s" % root)
    else:
        probe = os.path.join(md, ".envcheck.%d" % os.getpid())
        try:
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
        except OSError as ex:
            workspace_ok = False
            issues.append("工作区 04_md 不可写（WSL 无法落盘）：%s" % ex)

    return {
        "ok": not issues,
        "kind": kind,
        "distro": distro or os.environ.get("PEPEASE_WSL_DISTRO", ""),
        "python": python,
        "python_version": platform.python_version(),
        "env_prefix": env_prefix,
        "gmx": gmx,
        "gmx_version": gmx_info.get("version", ""),
        "mpi": gmx_info.get("mpi", ""),
        "mpi_ok": bool(gmx_info.get("has_external_mpi")),
        "mpi_launcher": mpirun,
        "cuda": cuda,
        "gpu_support": gmx_info.get("gpu", ""),
        "nvidia": nvidia_name,
        "workspace": root,
        "workspace_writable": workspace_ok,
        "packages": packages,
        "issues": issues,
        "warnings": warnings,
        "gmx_version_text": gmx_text,
    }


def main():
    ap = argparse.ArgumentParser(description="肽省心执行环境自检")
    ap.add_argument("--root", required=True)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--gmx", default="")
    ap.add_argument("--env-prefix", default="")
    ap.add_argument("--distro", default="")
    ap.add_argument("--require-mpi", action="store_true",
                    help="REMD：要求外部 MPI + mpirun")
    a = ap.parse_args()
    try:
        res = check(a.root, gmx_path=a.gmx, env_prefix=a.env_prefix,
                    require_mpi=a.require_mpi, distro=a.distro)
    except Exception as ex:
        res = {"ok": False, "issues": ["自检异常：%s" % ex], "warnings": []}
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print("执行环境自检：%s" % ("通过" if res.get("ok") else "未通过"))
        for k in ("kind", "distro", "python", "env_prefix", "gmx",
                  "gmx_version", "mpi", "cuda", "workspace"):
            if res.get(k):
                print("  %-14s %s" % (k + ":", res[k]))
        for x in res.get("issues") or []:
            print("  [错误] " + x)
        for x in res.get("warnings") or []:
            print("  [提醒] " + x)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
