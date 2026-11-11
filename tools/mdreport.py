#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从 05_analysis/data 生成 Markdown 分析报告。

调度器在所有轨迹跑完后会自动调用本脚本；也可以手动执行：

    python tools/mdreport.py --root <项目根>
    python tools/mdreport.py --root <项目根> --out /tmp/report.md
"""
import argparse
import json
import os
import sys
import time


def _add_gui_path(root):
    """把 gui 包所在目录加进 sys.path。

    安装布局下工作区的 08_gui/ 只放 config.yaml，gui 包在安装目录的 08_gui；
    优先用本文件所在的代码层（tools/..），源码布局两者相同。
    """
    code_gui = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "08_gui")
    for cand in (code_gui, os.path.join(root, "08_gui")):
        if os.path.isdir(os.path.join(cand, "gui")):
            if cand not in sys.path:
                sys.path.insert(0, cand)
            return


def _cond_text(c):
    """三种物理量用同一套文字口径，避免报告里出现 ref_p=None。"""
    kind = c.get("kind") or "hydrostatic"
    if kind == "constant_force":
        return "恒力 %.4g pN（%s）" % (float(c.get("force_pN") or 0),
                                      c.get("geometry") or "axial")
    if kind == "semiisotropic":
        return "单轴 xy %.4g / z %.4g bar" % (float(c.get("p_xy") or 1),
                                              float(c.get("p_z") or 1.16))
    return "静水压 %.4g bar" % float(c.get("ref_p") or 1)


def _summary_from_config(root):
    """从界面配置生成报告开头的参数摘要（与 GUI「生成分析报告」同一口径）。"""
    cfg_path = os.path.join(root, "08_gui", "config.yaml")
    if not os.path.exists(cfg_path):
        return None, None
    _add_gui_path(root)
    try:
        from gui.config_io import load, to_engine
        cfg = load(cfg_path)
        eng = to_engine(cfg)
        proj = str(eng["project"]["name"] or "ITIM2_MD").strip() or "ITIM2_MD"
        summary = {
            "项目名称": proj,
            "序列": eng["seq"]["sequence"],
            "力场 / 水模型": f"{eng['forcefield']['ff']} / {eng['forcefield']['water']}",
            "盒子": f"{eng['box']['type']}，边界 {eng['box']['distance']} nm",
            "盐浓度": f"{eng['ions']['conc']} mol/L",
            "温度": f"{eng['equil']['temperature']} K",
            "预平衡": f"NVT {eng['equil']['nvt_time']} ps + NPT {eng['equil']['npt_time']} ps",
            "生产时长": (f"{eng['prod']['time_ns']} ns × "
                         f"{len(eng['pressure_conditions'])} 条件 × "
                         f"{eng['run']['replicas']} 重复"),
            "实验条件": "；".join("%s=%s" % (c.get("tag") or c.get("label") or "条件",
                                             _cond_text(c))
                                  for c in eng["pressure_conditions"]),
            "重复次数": eng["run"]["replicas"],
        }
        return proj, summary
    except Exception as ex:
        print(f"[mdreport] 读取 config.yaml 失败，改用 run_meta.json：{ex}")
        return None, None


def _summary_from_meta(root):
    """config.yaml 不可用时的兜底摘要，保证自动收尾不会因此中断。"""
    p = os.path.join(root, "04_md", "run_meta.json")
    try:
        with open(p, encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        meta = {}
    proj = str(meta.get("project_name") or "ITIM2_MD").strip() or "ITIM2_MD"
    conds = meta.get("conditions") or []
    cond_txt = "；".join("%s=%s" % (c.get("tag") or c.get("slug") or "条件",
                                   _cond_text(c)) for c in conds)
    summary = {
        "项目名称": proj,
        "生产时长": (f"{meta.get('prod_ns', '?')} ns × {len(conds)} 条件 × "
                     f"{meta.get('replicas', '?')} 重复"),
        "实验条件": cond_txt or "—",
        "重复次数": meta.get("replicas", "—"),
    }
    return proj, summary


def build(root, out=None):
    root = os.path.realpath(root)
    adir = os.path.join(root, "05_analysis", "data")
    os.makedirs(adir, exist_ok=True)
    _add_gui_path(root)
    from gui.report import actual_summary, build_report
    # 只认真实 run_meta / manifest。当前 config.yaml 仅作为差异提示，
    # 绝不把“计划要跑 100 ns”写成“实际跑了 100 ns”。
    proj, summary = actual_summary(adir)
    if not out:
        out = os.path.join(
            root, "07_report",
            f"{proj}_分析报告_{time.strftime('%Y%m%d_%H%M%S')}.md")
    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    build_report(adir, summary, out, title=f"{proj} · 分子动力学模拟分析报告")
    print(f"[mdreport] 已生成 {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description="从分析 CSV 生成肽省心 Markdown 报告")
    ap.add_argument("--root", required=True, help="项目根目录")
    ap.add_argument("--out", default=None, help="报告输出路径（默认 07_report/<项目>_分析报告_时间.md）")
    a = ap.parse_args()
    return 0 if build(a.root, a.out) else 1


if __name__ == "__main__":
    sys.exit(main())
