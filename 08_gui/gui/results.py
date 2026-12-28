# -*- coding: utf-8 -*-
"""结果查看：把 05_analysis / 06_figures / 07_report 里已经产出的东西，
整理成界面能直接看的三样东西 —— 关键数字、交付物清单、报告预览。

以前这三个目录只能自己去访达里翻；现在第 ⑧ 页直接看得到、点得开。
"""
import glob
import html
import os
import re
import subprocess
import sys
import time

import pandas as pd

from . import md_bridge, paths

SS_ORDER = [("H", "α-螺旋"), ("G", "3(10)-螺旋"), ("I", "π-螺旋"), ("E", "β-折叠"),
            ("B", "β-桥"), ("T", "转角"), ("S", "弯曲"), ("C", "卷曲")]

# 交付物清单里认得的后缀 -> 类别名
KIND = {".md": "分析报告", ".csv": "数据表", ".png": "图片",
        ".pdb": "结构帧", ".xtc": "轨迹", ".gro": "结构", ".pml": "脚本",
        ".sh": "脚本", ".json": "元数据"}


def root():
    return md_bridge.root()


def data_dir():
    return paths.data_dir()


def figures_dir():
    return paths.figures_dir()


def report_dir():
    return paths.report_dir()


# ------------------------------------------------------------------ 关键数字
def read_meta(tag):
    import json
    p = os.path.join(data_dir(), f"{tag}_meta.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def y_residue_column(df):
    """在逐残基 SASA 表里找到关键酪氨酸那一列。
    优先精确匹配 Y702（ITIM-2 位点），否则退回第一个 Y 开头的残基列。"""
    cols = [c for c in df.columns if c != "time_ps"]
    if "Y702" in cols:
        return "Y702"
    ys = [c for c in cols if c.startswith("Y") and any(ch.isdigit() for ch in c)]
    return ys[0] if ys else None


def _csv(tag, suffix):
    p = os.path.join(data_dir(), f"{tag}_{suffix}.csv")
    if not os.path.exists(p):
        return None
    try:
        return pd.read_csv(p)
    except Exception:
        return None


def tag_metrics(tag):
    """一条轨迹的关键数字。缺哪项就留空，不编。"""
    m = {"tag": tag, "frames": read_meta(tag).get("frames")}
    df = _csv(tag, "rmsd")
    if df is not None and "rmsd_A" in df:
        m["rmsd_mean"], m["rmsd_std"] = float(df["rmsd_A"].mean()), float(df["rmsd_A"].std())
        m["rmsd_last"] = float(df["rmsd_A"].iloc[-1])
        m["frames"] = m["frames"] or len(df)
    df = _csv(tag, "rg")
    if df is not None and "rg_A" in df:
        m["rg_mean"], m["rg_std"] = float(df["rg_A"].mean()), float(df["rg_A"].std())
    df = _csv(tag, "sasa_total")
    if df is not None:
        col = [c for c in df.columns if "sasa" in c.lower()]
        if col:
            m["sasa_mean"], m["sasa_std"] = float(df[col[0]].mean()), float(df[col[0]].std())
    # Y702 的溶剂可及面积 —— PPT 第 2 页点名的核心指标
    # （"探讨酪氨酸残基在力作用下溶剂暴漏情况"）
    df = _csv(tag, "sasa_perres")
    if df is not None:
        ycol = y_residue_column(df)
        if ycol:
            m["y_col"] = ycol
            m["y_sasa_mean"] = float(df[ycol].mean())
            m["y_sasa_std"] = float(df[ycol].std())
            m["y_sasa_last"] = float(df[ycol].iloc[-1])
    df = _csv(tag, "rmsf")
    if df is not None and "rmsf_A" in df:
        i = int(df["rmsf_A"].idxmax())
        m["rmsf_max"] = float(df["rmsf_A"].iloc[i])
        m["rmsf_res"] = f"{df['resname'].iloc[i]}{int(df['resid'].iloc[i])}"
    df = _csv(tag, "dssp_summary")
    if df is not None:
        row = df.iloc[0].to_dict()
        get = lambda k: float(row.get(k, 0.0) or 0.0)
        m["helix"] = get("H") + get("G") + get("I")
        m["sheet"] = get("E") + get("B")
        m["coil"] = get("T") + get("S") + get("C")
    df = _csv(tag, "distances")
    if df is not None:
        cols = [c for c in df.columns if c != "time_ps"]
        m["pairs"] = len(cols)
        m["dist_brief"] = "；".join(f"{c} {df[c].mean():.1f}±{df[c].std():.1f}" for c in cols)
    return m


def summary_rows(tags, max_pairs=2):
    rows = []
    for t in tags or []:
        m = tag_metrics(t)
        f = lambda k, p=2: ("—" if m.get(k) is None else f"{m[k]:.{p}f}")
        pm = lambda k: ("—" if m.get(k) is None else f"{m[k]:.2f} ± {m[k.replace('mean','std')]:.2f}")
        rows.append({
            "tag": t,
            "frames": m.get("frames") or "—",
            "y702_sasa": ("—" if m.get("y_sasa_mean") is None
                          else f"{m['y_sasa_mean']:.0f} ± {m['y_sasa_std']:.0f}"),
            "rmsd": pm("rmsd_mean"),
            "rg": pm("rg_mean"),
            "sasa": ("—" if m.get("sasa_mean") is None
                     else f"{m['sasa_mean']:.0f} ± {m['sasa_std']:.0f}"),
            "rmsf_max": ("—" if m.get("rmsf_max") is None
                         else f"{m['rmsf_res']} {m['rmsf_max']:.1f} Å"),
            "ss": ("—" if m.get("helix") is None
                   else f"螺 {m['helix']:.1f}% / 折 {m['sheet']:.1f}% / 卷 {m['coil']:.1f}%"),
        })
    return rows


# ------------------------------------------------------------------ 交付物清单
def deliverables():
    """扫描三个产出目录，返回 [{'kind','name','path','size','mtime'}]。"""
    out = []
    groups = [(report_dir(), ("*.md",)), (figures_dir(), ("*.png", "*.pdb")),
              (data_dir(), ("*.csv", "*.json"))]
    for d, pats in groups:
        for pat in pats:
            for p in glob.glob(os.path.join(d, pat)):
                if os.path.basename(p).startswith("#") or os.path.basename(p).startswith("."):
                    continue
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                out.append({
                    "kind": KIND.get(os.path.splitext(p)[1].lower(), "其它"),
                    "name": os.path.basename(p),
                    "path": p,
                    "size": st.st_size,
                    "mtime": time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime)),
                })
    order = {"分析报告": 0, "图片": 1, "数据表": 2, "结构帧": 3, "其它": 9}
    out.sort(key=lambda r: (order.get(r["kind"], 9), r["name"]))
    return out


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024.0


# ------------------------------------------------------------------ 报告预览
def reports():
    """报告按修改时间倒序（最新在前），避免列表默认选中最老的旧报告。"""
    paths = glob.glob(os.path.join(report_dir(), "*.md"))
    def _key(p):
        try:
            return (os.path.getmtime(p), os.path.basename(p))
        except OSError:
            return (0.0, os.path.basename(p))
    return sorted(paths, key=_key, reverse=True)


def md_to_html(text):
    """极简 Markdown -> HTML（够看报告：标题/表格/列表/加粗/斜体）。"""
    lines = text.splitlines()
    out, i = [], 0
    inline = lambda s: re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>",
                             re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", html.escape(s)))
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|") and i + 1 < len(lines) and set(lines[i + 1].replace("|", "").strip()) <= set("-: "):
            head = [c.strip() for c in ln.strip("|").split("|")]
            i += 2
            body = []
            while i < len(lines) and lines[i].startswith("|"):
                body.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            out.append("<table border=0 cellspacing=0 cellpadding=5 width='100%'>")
            out.append("<tr>" + "".join(
                f"<th bgcolor='#f3f4f6' align='left'>{inline(h)}</th>" for h in head) + "</tr>")
            for r in body:
                out.append("<tr>" + "".join(
                    f"<td align='left'>{inline(c)}</td>" for c in r) + "</tr>")
            out.append("</table><br>")
            continue
        if ln.startswith("#"):
            lv = len(ln) - len(ln.lstrip("#"))
            out.append(f"<h{min(lv, 4)}>{inline(ln.lstrip('#').strip())}</h{min(lv, 4)}>")
        elif ln.strip().startswith(("- ", "* ")):
            out.append(f"<li>{inline(ln.strip()[2:])}</li>")
        elif not ln.strip():
            out.append("<br>")
        else:
            out.append(f"<p>{inline(ln)}</p>")
        i += 1
    return "".join(out)


# ------------------------------------------------------------------ 打开文件
def open_path(path):
    from .qt_compat import QUrl
    from .qt_compat import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path)))


def reveal_path(path):
    """在文件管理器里定位到该文件（macOS 访达 / Windows 资源管理器）。"""
    p = os.path.abspath(path)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", p])
            return True
        if os.name == "nt":
            # explorer /select：选中而不是只打开目录；路径必须用反斜杠
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            return True
        # Linux：没有统一的"定位"接口，打开所在目录
        if os.path.isdir(p):
            subprocess.Popen(["xdg-open", p])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(p) or "/"])
            return True
    except Exception:
        pass
    return False
