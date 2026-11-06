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


def temp_tag(t):
    """REMD 温度目录名：298.15 -> T298p15；380 -> T380。"""
    return "T" + ("%g" % float(t)).replace(".", "p")


def parse_temp_tag(name):
    """T298p15 -> 298.15；不是温度目录返回 None。"""
    if not name.startswith("T"):
        return None
    try:
        return float(name[1:].replace("p", "."))
    except ValueError:
        return None


def iter_runs(md_dir, slugs=None, include_temperature=True):
    """列出所有生产轨迹。

    返回 [{rep, slug, dir, prefix, layout, temp?}]，按 (rep, slug, temp) 排序。
    prefix 是"不带扩展名的文件前缀"：新布局是 <dir>/prod，旧布局是 <dir>/prod_<slug>。
    REMD 的温度副本位于 rep<N>/<slug>/T<温度>/prod.*，会作为独立轨迹列出。
    """
    out, seen = [], set()
    if not os.path.isdir(md_dir):
        return out
    exts = (".tpr", ".cpt", ".xtc", ".log", ".done")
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
            tdirs = []
            if include_temperature:
                for tsub in sorted(os.listdir(d)):
                    td = os.path.join(d, tsub)
                    temp = parse_temp_tag(tsub)
                    if temp is None or not os.path.isdir(td):
                        continue
                    tp = os.path.join(td, "prod")
                    if any(os.path.exists(tp + ext) for ext in exts):
                        tdirs.append((temp, td, tp))
            # REMD 一旦有了温度目录，slug 根目录下的 prod.* 就是切换前的旧轨迹；
            # 不再当成独立轨迹参与分析/报告，避免同一条件被算两遍。
            if any(os.path.exists(p + ext) for ext in exts) and not tdirs:
                if (rep, sub, None) not in seen:
                    seen.add((rep, sub, None))
                    out.append({"rep": rep, "slug": sub, "dir": d,
                                "prefix": p, "layout": "nested", "temp": None})
            for temp, td, tp in tdirs:
                if (rep, sub, temp) in seen:
                    continue
                seen.add((rep, sub, temp))
                out.append({"rep": rep, "slug": sub, "dir": td,
                            "prefix": tp, "layout": "remd",
                            "temp": temp})
        # ---- 旧布局：rep<N>/prod_<slug>.* ----
        for tpr in sorted(glob.glob(os.path.join(base, "prod_*.tpr"))):
            slug = os.path.basename(tpr)[len("prod_"):-len(".tpr")]
            if (rep, slug, None) in seen:
                continue
            seen.add((rep, slug, None))
            out.append({"rep": rep, "slug": slug, "dir": base,
                        "prefix": os.path.join(base, "prod_" + slug),
                        "layout": "legacy", "temp": None})
    if slugs:
        out = [r for r in out if r["slug"] in set(slugs)]
    return out


def tag_of(run):
    """05_analysis/data 里用的标签，例如 rep1_p1 / rep1_p1_T298p15。"""
    tag = "rep%d_%s" % (run["rep"], run["slug"])
    if run.get("temp") is not None:
        tag += "_" + temp_tag(run["temp"])
    return tag


def find_rep_dirs(md_dir):
    """所有 rep<N> 目录（含只做到预平衡、还没开始生产的）。"""
    res = []
    for entry in sorted(os.listdir(md_dir)) if os.path.isdir(md_dir) else []:
        rep = _rep_num(entry)
        if rep is not None and os.path.isdir(os.path.join(md_dir, entry)):
            res.append((rep, os.path.join(md_dir, entry)))
    return res
