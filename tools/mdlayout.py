# -*- coding: utf-8 -*-
"""
生产轨迹的目录布局 —— 单一真相源。

【为什么要改布局】
原来 4 条轨迹里，同一个重复的 2 个压强条件（rep1/p1、rep1/p1p16）共用
04_md/rep1/ 这一个工作目录，于是抢同一份 nvt.tpr / nvt.log，GROMACS 直接报：

    Failed to lock: nvt.log. Already running simulation?

结果 4 条里只有 1 条真正跑起来。现在每个压强条件各自一个目录：

    新布局  04_md/rep1/p1/prod.xtc          ← 每个条件一个目录
            04_md/rep1/p1p16/prod.xtc
    旧布局  04_md/rep1/prod_p1.xtc          ← 兼容（历史归档数据还能分析）

分析/状态/报告都通过本模块列轨迹，别再各自 glob，避免两边走岔。
"""
import glob
import os

ARCHIVE_PREFIX = "_archive"


def _rep_num(name):
    if not name.startswith("rep"):
        return None
    tail = name[3:]
    return int(tail) if tail.isdigit() else None


def run_dir(md_dir, rep, slug):
    """新布局下某条轨迹的工作目录。"""
    return os.path.join(md_dir, "rep%d" % rep, str(slug))


def rep_dir(md_dir, rep):
    """某个重复的目录（NVT/NPT 预平衡在这里，各压强条件共用）。"""
    return os.path.join(md_dir, "rep%d" % rep)


def prod_prefix(run_dir_):
    """工作目录里生产文件的前缀（不带扩展名）。"""
    return os.path.join(run_dir_, "prod")


def iter_runs(md_dir, slugs=None):
    """列出所有生产轨迹。

    返回 [{rep, slug, dir, prefix, layout}]，按 (rep, slug) 排序。
    prefix 是"不带扩展名的文件前缀"：新布局是 <dir>/prod，旧布局是 <dir>/prod_<slug>。
    """
    out, seen = [], set()
    if not os.path.isdir(md_dir):
        return out
    for entry in sorted(os.listdir(md_dir)):
        if entry.startswith(ARCHIVE_PREFIX):
            continue
        rep = _rep_num(entry)
        if rep is None:
            continue
        base = os.path.join(md_dir, entry)
        if not os.path.isdir(base):
            continue
        # ---- 新布局：rep<N>/<slug>/prod.* ----
        for sub in sorted(os.listdir(base)):
            d = os.path.join(base, sub)
            if not os.path.isdir(d) or sub.startswith(ARCHIVE_PREFIX):
                continue
            p = os.path.join(d, "prod")
            if any(os.path.exists(p + ext) for ext in (".tpr", ".cpt", ".xtc", ".log", ".done")):
                if (rep, sub) not in seen:
                    seen.add((rep, sub))
                    out.append({"rep": rep, "slug": sub, "dir": d,
                                "prefix": p, "layout": "nested"})
        # ---- 旧布局：rep<N>/prod_<slug>.* ----
        for tpr in sorted(glob.glob(os.path.join(base, "prod_*.tpr"))):
            slug = os.path.basename(tpr)[len("prod_"):-len(".tpr")]
            if (rep, slug) in seen:
                continue
            seen.add((rep, slug))
            out.append({"rep": rep, "slug": slug, "dir": base,
                        "prefix": os.path.join(base, "prod_" + slug),
                        "layout": "legacy"})
    if slugs:
        out = [r for r in out if r["slug"] in set(slugs)]
    return out


def tag_of(run):
    """05_analysis/data 里用的标签，例如 rep1_p1。新旧布局一致。"""
    return "rep%d_%s" % (run["rep"], run["slug"])


def find_rep_dirs(md_dir):
    """所有 rep<N> 目录（含只做到预平衡、还没开始生产的）。"""
    res = []
    for entry in sorted(os.listdir(md_dir)) if os.path.isdir(md_dir) else []:
        rep = _rep_num(entry)
        if rep is not None and os.path.isdir(os.path.join(md_dir, entry)):
            res.append((rep, os.path.join(md_dir, entry)))
    return res
