#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""收尾分析流水线（GUI「一键收尾」与调度器 auto-finalize 共用）。

顺序固定为：
  轨迹分析(mdanalysis) → CD 实验口径 → 生产段 QC → 力扫描判定 → 批次清单

为什么要单独抽出来：
  GUI 的「一键收尾」以前只跑 mdanalysis.py 就直接生成报告，报告读取的还是
  上一次残留的 05_analysis/data/qc_production.json；这里把生产段 QC 纳入
  必经步骤，并且任何一步失败都立即停止——失败后绝不继续用旧 QC 生成报告。

用法:
  python tools/analysis_finalize.py --root <工作区>
  python tools/analysis_finalize.py --root <工作区> --force
  python tools/analysis_finalize.py --root <工作区> --trj X.xtc --tpr X.tpr --tag demo
"""
import argparse
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from mdplatform import hidden_subprocess_kwargs  # noqa: E402


def _config_yaml(root):
    for p in (os.path.join(root, "08_gui", "config.yaml"),
              os.path.join(root, "config.yaml")):
        if os.path.isfile(p):
            return p
    return ""


def pipeline_steps(root, force=False, mdanalysis_args=None):
    """返回 [(标题, argv), ...]；顺序与调度器自动收尾保持一致。"""
    py = sys.executable
    steps = []
    cfgp = _config_yaml(root)
    if cfgp:
        # 先把当前 config.yaml 里的分析/出图参数刷新到 04_md/analysis.json；
        # 这一步只改 analysis.json，不碰 run_meta/mdp，可在求解完成后安全执行。
        steps.append((
            "同步分析参数",
            [py, os.path.join(_HERE, "mdconfig.py"),
             "--config", cfgp, "--root", root,
             "--analysis-only", "--quiet"]))
    ana = [py, os.path.join(_HERE, "mdanalysis.py"), "--root", root]
    if mdanalysis_args:
        ana += list(mdanalysis_args)
    elif force:
        ana.append("--force")
    steps += [
        ("轨迹分析", ana),
        ("CD 实验口径", [py, os.path.join(_HERE, "cd_experiment.py"),
                          "--root", root, "--from-run-meta"]),
        ("生产段 QC", [py, os.path.join(_HERE, "qc_production.py"),
                        "--root", root]),
        ("力扫描判定", [py, os.path.join(_HERE, "forcescan.py"),
                        "--root", root]),
        ("批次清单", [py, os.path.join(_HERE, "runstore.py"),
                      "--root", root, "manifest"]),
    ]
    return steps


def _run_step(title, argv, root):
    print("[收尾] %s 开始…" % title, flush=True)
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    p = subprocess.Popen(argv, cwd=root, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace",
                         bufsize=1, **hidden_subprocess_kwargs())
    try:
        if p.stdout:
            for line in p.stdout:
                line = line.rstrip()
                if line:
                    print(line, flush=True)
    finally:
        rc = p.wait()
    if rc == 0:
        print("[收尾] %s 完成" % title, flush=True)
    else:
        print("[收尾] %s 失败（退出码 %d），停止后续步骤" % (title, rc), flush=True)
    return rc


def run(root, force=False, mdanalysis_args=None):
    root = os.path.realpath(root)
    for title, argv in pipeline_steps(root, force=force,
                                      mdanalysis_args=mdanalysis_args):
        if _run_step(title, argv, root) != 0:
            return 1
    print("[收尾] 全部分析与 QC 步骤完成", flush=True)
    return 0


def main():
    ap = argparse.ArgumentParser(description="肽省心收尾分析流水线（含生产段 QC）")
    ap.add_argument("--root", required=True)
    ap.add_argument("--force", action="store_true")
    # --trj 演示模式：透传给 mdanalysis.py（不能只跑 mdanalysis 而不清 QC）
    ap.add_argument("--trj", default=None)
    ap.add_argument("--tpr", default=None)
    ap.add_argument("--tag", default="demo")
    ap.add_argument("--discard-ns", type=float, default=None)
    ap.add_argument("--stride", type=int, default=None)
    a = ap.parse_args()
    extra = []
    if a.trj:
        extra += ["--trj", a.trj]
        if a.tpr:
            extra += ["--tpr", a.tpr]
        extra += ["--tag", a.tag]
    if a.discard_ns is not None:
        extra += ["--discard-ns", str(a.discard_ns)]
    if a.stride is not None:
        extra += ["--stride", str(a.stride)]
    if a.force:
        extra += ["--force"]
    return run(a.root, force=a.force, mdanalysis_args=extra or None)


if __name__ == "__main__":
    sys.exit(main())
