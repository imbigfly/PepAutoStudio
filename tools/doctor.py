#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""pepease doctor —— 产品内置自检（verify.sh 的 Python 化，三平台一致）。

检查项：
  A. Python 与关键包（PySide6 / matplotlib / pandas / MDAnalysis / mdtraj /
     psutil / PyYAML / openpyxl）
  B. GROMACS：定位 → 版本 → GPU 支持 → nvidia-smi 复核
  C. 可选组件（DSSP / PyMOL / openpyxl / APBS）：缺失时给降级说明，不算失败
  D. 力场：conda 环境里的 amber14sb.ff + 项目自带 amber99sb-ildn-idp
  E. 工作区：04_md/mdp 模板、run_meta.json / config.yaml 状态
  F. 代码层完整性：引擎模块可导入 + cli 可用

退出码：0 全过；1 有失败项（可选项缺失不算）。
用法：python tools/cli.py doctor [--root 工作区根] [--json]
"""
import glob
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

from mdplatform import env_dir, fflib, code_root          # noqa: E402

PASS, WARN, FAIL = "✓", "!", "✗"
_results = []


def add(level, name, detail=""):
    _results.append({"level": level, "name": name, "detail": detail})
    mark = {"ok": PASS, "warn": WARN, "fail": FAIL}[level]
    line = "  %s %s" % (mark, name)
    if detail:
        line += "  %s" % detail
    print(line)


def check_packages():
    print("[1/6] Python 依赖")
    ok_all = True
    for mod, name in (("PySide6.QtCore", "PySide6"), ("matplotlib", "matplotlib"),
                      ("pandas", "pandas"), ("numpy", "numpy"),
                      ("MDAnalysis", "MDAnalysis"), ("mdtraj", "mdtraj"),
                      ("psutil", "psutil"), ("yaml", "PyYAML")):
        try:
            m = __import__(mod, fromlist=["__version__"])
            v = getattr(m, "__version__", "") or "?"
            add("ok", name, v)
        except Exception as ex:
            add("fail", name, "导入失败：%s" % ex)
            ok_all = False
    try:
        import openpyxl                                   # noqa: F401
        add("ok", "openpyxl（Excel 导出）")
    except Exception:
        add("warn", "openpyxl（Excel 导出）", "未安装；Excel 导出不可用，"
            "其余功能不受影响。安装：pip install openpyxl")
    return ok_all


def check_gromacs():
    print("[2/6] GROMACS")
    from mdplatform.gmx import gmx_bin, gmx_version, has_gpu, env_with_gmx
    try:
        gmx = gmx_bin(os.getcwd(), required=True)
    except Exception as ex:
        add("fail", "gmx 定位", str(ex))
        return False
    add("ok", "gmx 定位", gmx)
    rc, text = gmx_version(gmx, env=env_with_gmx(os.getcwd()))
    if rc != 0:
        add("fail", "gmx -version", text.strip()[:120])
        return False
    import re
    m = re.search(r"^\s*GROMACS version:\s*(.+?)\s*$", text, re.M)
    add("ok", "版本", m.group(1) if m else "未知")
    ok, detail = has_gpu(os.getcwd(), env=env_with_gmx(os.getcwd()))
    if ok:
        add("ok", "GPU 加速", detail)
    else:
        add("warn", "GPU 加速", "%s（CPU 模式可用）" % detail)
    return True


def check_optional():
    print("[3/6] 可选组件")
    try:
        import subprocess
        from mdplatform import env_dir
        dssp = None
        for c in (os.path.join(env_dir(), "bin", "mkdssp"),
                  os.path.join(env_dir(), "bin", "dssp")):
            if os.access(c, os.X_OK):
                dssp = c
                break
        if dssp:
            add("ok", "DSSP（二级结构）", os.path.basename(dssp))
        else:
            add("warn", "DSSP（二级结构）",
                "未找到；分析将用 mdtraj 内置 DSSP 兜底")
    except Exception as ex:
        add("warn", "DSSP（二级结构）", "检测失败：%s" % ex)
    try:
        from mdplatform import micromamba_bin
        env = env_dir()
        pymol = None
        for c in (os.path.join(env, "bin", "pymol"),
                  os.path.join(env, "pymol.exe")):
            if os.path.isfile(c):
                pymol = c
                break
        if pymol:
            add("ok", "PyMOL（结构图）")
        else:
            add("warn", "PyMOL（结构图）",
                "未找到；结构示意图跳过，曲线图与报告不受影响")
    except Exception as ex:
        add("warn", "PyMOL（结构图）", "检测失败：%s" % ex)
    if os.name != "nt" and sys.platform != "darwin" and \
            not os.path.isdir(os.path.join(env_dir(), "envs", "..", "apbs")):
        add("warn", "APBS（静电势图）", "未安装（仅 Linux 提供）；"
            "静电分析自动降级 Debye-Hückel")


def check_forcefields():
    print("[4/6] 力场")
    # 力场目录跟着 GROMACS 安装位置走：conda 构建在 <env>/share/gromacs/top，
    # Windows 自建构建在 <build 目录>/share/gromacs/top（Data prefix）。
    tops = [os.path.join(env_dir(), "share", "gromacs", "top")]
    try:
        from mdplatform.gmx import gmx_bin, gmx_version, env_with_gmx
        gmx = gmx_bin(os.getcwd(), required=False)
        if gmx:
            rc, text = gmx_version(gmx, env=env_with_gmx(os.getcwd()))
            for line in text.splitlines():
                if "Data prefix:" in line:
                    prefix = line.split("Data prefix:", 1)[1].strip()
                    tops.insert(0, os.path.join(prefix, "share", "gromacs", "top"))
                    break
    except Exception:
        pass
    amber = []
    for t in tops:
        amber += glob.glob(os.path.join(t, "amber14sb.ff"))
    if amber:
        add("ok", "amber14sb.ff（GROMACS 力场库）", amber[0])
    else:
        add("fail", "amber14sb.ff（GROMACS 力场库）",
            "未找到——GROMACS 安装不完整（找过：%s）" % "；".join(tops))
    idp = os.path.join(fflib(), "amber99sb-ildn-idp.ff")
    if os.path.isdir(idp):
        add("ok", "amber99sb-ildn-idp.ff（项目自带 IDP 力场）",
            os.path.relpath(idp, code_root()))
    else:
        add("fail", "amber99sb-ildn-idp.ff（项目自带 IDP 力场）", "缺失")


def check_workspace(root):
    print("[5/6] 工作区（%s）" % root)
    md = os.path.join(root, "04_md")
    if not os.path.isdir(md):
        add("warn", "04_md", "尚不存在——首次在界面点「开始运行」会自动创建")
        return
    for f in ("mdp/em.mdp", "mdp/nvt.mdp", "mdp/npt.mdp", "mdp/prod_template.mdp"):
        p = os.path.join(md, *f.split("/"))
        if os.path.isfile(p):
            add("ok", f)
        else:
            add("warn", f, "缺失（由界面「开始运行」自动生成）")
    meta = os.path.join(md, "run_meta.json")
    if os.path.isfile(meta):
        try:
            with open(meta, encoding="utf-8") as fh:
                d = json.load(fh) or {}
            n = d.get("n_tasks", "?")
            v = d.get("version", d.get("condition_schema", "?"))
            add("ok", "run_meta.json", "schema v%s · %s 条轨迹任务" % (v, n))
        except Exception as ex:
            add("fail", "run_meta.json", "损坏：%s" % ex)
    else:
        add("warn", "run_meta.json", "尚无——点「开始运行」后生成")


def check_code_layer():
    print("[6/6] 代码层完整性")
    mods = ("mdconfig", "mdruns", "mdstatus", "mdanalysis", "build_system",
            "legacy_import", "cli", "mdplatform.gmx", "mdplatform.procman",
            "mdplatform.procsig")
    ok = True
    for m in mods:
        try:
            __import__(m)
            add("ok", m)
        except Exception as ex:
            add("fail", m, "导入失败：%s" % ex)
            ok = False
    return ok


def main():
    import argparse
    from cli import resolve_root
    ap = argparse.ArgumentParser(prog="pepease doctor")
    ap.add_argument("--root", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = resolve_root(a.root)

    print("=" * 64)
    print("肽省心 · 环境自检（pepease doctor）")
    print("=" * 64)
    os.chdir(root)                       # gmx 定位/工作区检查以工作区为基准
    ok = check_packages()
    ok = check_gromacs() and ok
    check_optional()
    check_forcefields()
    check_workspace(root)
    ok = check_code_layer() and ok

    n_fail = sum(1 for r in _results if r["level"] == "fail")
    n_warn = sum(1 for r in _results if r["level"] == "warn")
    print("=" * 64)
    if n_fail == 0:
        print("  \033[32m全部通过\033[0m（提醒 %d 项）。这台机器可以跑模拟。" % n_warn)
    else:
        print("  \033[31m%d 项失败\033[0m（提醒 %d 项）——先解决失败项。" % (n_fail, n_warn))
    print("=" * 64)
    if a.json:
        print(json.dumps({"ok": n_fail == 0, "results": _results},
                         ensure_ascii=False))
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
