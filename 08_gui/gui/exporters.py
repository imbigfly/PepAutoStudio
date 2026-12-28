# -*- coding: utf-8 -*-
"""「结果与报告」页三个按钮背后的实际动作。

- export_distances_csv()  把 05_analysis/data/*_distances.csv 汇总成一个 CSV
- render_figures()        用 PyMOL 无界面渲染结构标注图 (PNG)
- analysis_command()      返回「运行分析」要执行的命令（由界面用 QProcess 跑）

所有路径都基于项目真实根目录（家目录），不走桌面软链接，避免 macOS TCC 拦截。
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

import pandas as pd

from . import md_bridge, paths, runtime
from mdplatform import hidden_subprocess_kwargs


def root():
    return md_bridge.root()


def data_dir():
    return paths.data_dir()


def figures_dir():
    return paths.figures_dir()


def _env():
    e = dict(os.environ)
    try:
        tools = runtime.tools_dir()
        if tools not in sys.path:
            sys.path.insert(0, tools)
        from mdplatform import mamba_prefix
        e["MAMBA_ROOT_PREFIX"] = mamba_prefix(root())
    except Exception:
        e.setdefault("MAMBA_ROOT_PREFIX", os.path.join(root(), "01_setup", "mamba"))
    return e


def mamba(*cmd):
    """兼容旧调用：优先用 mdplatform 解析的环境（安装布局也正确）。"""
    r = root()
    try:
        tools = runtime.tools_dir()
        if tools not in sys.path:
            sys.path.insert(0, tools)
        from mdplatform import env_dir, micromamba_bin
        mb = micromamba_bin(r)
        env = env_dir(r)
        if mb:
            return [mb, "run", "-p", env] + list(cmd)
        return [os.path.join(env, "bin", "python")] + list(cmd)[1:]
    except Exception:
        return [os.path.join(r, "01_setup", "bin", "micromamba"), "run", "-p",
                os.path.join(r, "01_setup", "envs", "md")] + list(cmd)


def gmx_exe():
    """真实 gmx 二进制（不是 envs/md/bin/gmx 那个会按 uname 猜 SIMD 目录的包装脚本）。

    详见 tools/gmxpick.py 的说明：包装脚本在某些启动环境里会误选 x86 的
    bin.SSE2，导致 "cannot execute"。
    """
    r = root()
    tools = runtime.tools_dir()
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import gmxpick
    return gmxpick.gmx_bin(r)


def _env_gmx():
    """_env() 基础上再来一层：把正确的 SIMD 目录插到 PATH 最前面。"""
    r = root()
    tools = runtime.tools_dir()
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import gmxpick
    return gmxpick.env_with_gmx(r, _env())


# ----------------------------------------------------------------- 分析数据
def analysis_tags():
    """已产出分析数据的轨迹标签（按 *_dssp_summary.csv 识别）。

    排除逐链文件（<tag>_chain1_dssp_summary.csv），否则会被误认成一条新轨迹。
    """
    tags = []
    for f in sorted(glob.glob(os.path.join(data_dir(), "*_dssp_summary.csv"))):
        tag = os.path.basename(f)[:-len("_dssp_summary.csv")]
        if re.search(r"_chain\d+$", tag):
            continue
        tags.append(tag)
    return tags


def iter_runs():
    """所有生产轨迹（新旧布局都认）-> [{rep, slug, tag, xtc, tpr, dir}]。

    目录布局由 tools/mdlayout.py 统一决定：新布局 04_md/rep<N>/<slug>/prod.*，
    旧的 04_md/rep<N>/prod_<slug>.* 也继续兼容。
    """
    tools = runtime.tools_dir()
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import mdlayout
    out = []
    for r in mdlayout.iter_runs(os.path.join(paths.base(), "04_md")):
        out.append({"rep": "rep%d" % r["rep"], "slug": r["slug"],
                    "tag": mdlayout.tag_of(r), "dir": r["dir"],
                    "xtc": r["prefix"] + ".xtc", "tpr": r["prefix"] + ".tpr"})
    return out


def has_production():
    """是否已经有生产轨迹（新布局 rep<N>/<slug>/prod.xtc 或旧布局都算）。"""
    for r in iter_runs():
        if os.path.exists(r["xtc"]):
            return True
    return False


def _py():
    """用「当前正在跑界面的这个解释器」去跑辅助脚本。

    绝不能写裸 `python3`：它在 PATH 里很可能指向系统 Python（如 3.14），
    而 MDAnalysis/MDTraj 只装在项目的 01_setup/envs/md 里。用错解释器时
    分析会以 ModuleNotFoundError 静默失败，界面上只看到"点了没反应"。
    """
    return runtime.python_or_error()


def analysis_command(force=False):
    """构造「运行分析 / 一键收尾」的命令行（按 run_meta 选择本机/WSL 引擎）。

    统一走 analysis_finalize.py：轨迹分析 → CD 口径 → 生产段 QC →
    力扫描 → 批次清单。只跑 mdanalysis 会让后续报告继续读旧的
    qc_production.json，这是客户反馈报告报错的根因。
    """
    args = ["--root", root()]
    if force:
        args.append("--force")
    return md_bridge.wrap_command("analysis_finalize.py", args)


def build_system_command(force=False):
    """体系构建（界面「重建体系」按钮）——v2.0 统一入口 tools/build_system.py。

    v1.x 走的是 04_md/build_system.sh；安装布局下工作区里没有 04_md 脚本，
    直接调 Python 引擎脚本，源码/安装两种布局一致。
    """
    r = root()
    args = ["--config", runtime.config_path(), "--root", r]
    if force:
        args.append("--force")
    return md_bridge.wrap_command("build_system.py", args)


def qc_command():
    """平衡质量检查（gmx energy 读 03_system/npt.edr）。"""
    return md_bridge.wrap_command(
        "qc_balance.py", ["--root", root(), "--json"])


def run_qc():
    """同步跑一次质量检查，返回 dict；失败返回 {'ok': False, 'error': ...}。"""
    p = subprocess.run(qc_command(), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600,
                       env=runtime.child_env(), **hidden_subprocess_kwargs())
    out = (p.stdout or "").strip()
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(out[out.index("{"):out.rindex("}") + 1])
            except ValueError:
                break
    return {"ok": False, "error": (p.stderr or out or "质量检查没有输出")[-400:]}


def demo_command():
    """生产轨迹还没跑时，用 NVT/NPT 平衡段的轨迹做一次流程演示，
    让用户在正式开跑前就能确认「轨迹 → 数据 → 图 → 报告」整条链路是通的。
    同样经过收尾流水线，避免演示报告沿用旧的生产段 QC。"""
    r = root()
    return md_bridge.wrap_command("analysis_finalize.py", [
        "--root", r,
        "--trj", os.path.join(r, "03_system", "npt.xtc"),
        "--tpr", os.path.join(r, "03_system", "npt.tpr"),
        "--tag", "demo_equil", "--discard-ns", "0", "--stride", "10",
        "--force"])


def export_distances_csv(out_path):
    """汇总所有 *_distances.csv -> 一个带 tag 列的 CSV。返回 (路径, 条数, 行数)。"""
    import csv

    files = sorted(glob.glob(os.path.join(data_dir(), "*_distances.csv")))
    if not files:
        raise FileNotFoundError(
            "05_analysis/data 里还没有距离数据。请先点「运行分析（轨迹 → 数据）」。")

    cols, rows = [], []
    for f in files:
        tag = os.path.basename(f)[:-len("_distances.csv")]
        with open(f, newline="", encoding="utf-8") as fh:
            rd = csv.DictReader(fh)
            for c in rd.fieldnames or []:
                if c not in cols:
                    cols.append(c)
            for rec in rd:
                rows.append({"tag": tag, **rec})

    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["tag"] + cols)
        w.writeheader()
        for rec in rows:
            w.writerow(rec)
    return out_path, len(files), len(rows)


# ----------------------------------------------------------------- 结构出图
def available_frames():
    """06_figures 下已存在的结构帧 pdb。"""
    return sorted(glob.glob(os.path.join(figures_dir(), "*.pdb")))


def _trjconv_last_frame(tpr, xtc, out_pdb, log=print):
    """取轨迹最后一帧，只保留肽段（组 1 = Protein），去周期性。"""
    cmd = [gmx_exe(), "trjconv", "-s", tpr, "-f", xtc, "-o", out_pdb,
           "-pbc", "mol", "-center", "-dump", "-1"]
    p = subprocess.run(cmd, input="1\n1\n", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=_env_gmx(),
                       **hidden_subprocess_kwargs())
    if p.returncode != 0 or not os.path.exists(out_pdb):
        log((p.stdout or "")[-800:])
        log((p.stderr or "")[-800:])
        raise RuntimeError(f"trjconv 提取末帧失败：{os.path.basename(xtc)}")


def extract_frames(log=print):
    """从各条生产轨迹提取代表构象（末帧）。返回帧 pdb 路径列表。"""
    got = []
    for r in iter_runs():
        if not (os.path.exists(r["xtc"]) and os.path.exists(r["tpr"])):
            continue
        out = os.path.join(figures_dir(), r["tag"] + "_last.pdb")
        fresh = False
        if os.path.exists(out):
            try:
                src_m = max(os.path.getmtime(r["xtc"]), os.path.getmtime(r["tpr"]))
                fresh = os.path.getmtime(out) >= src_m
            except OSError:
                fresh = False
        if fresh:
            got.append(out)
            continue
        if os.path.exists(out):
            log(f"[刷新] {r['tag']} 结构帧早于轨迹，重新提取")
        log(f"[提取] {r['rep']}/{r['slug']} 末帧 ...")
        try:
            _trjconv_last_frame(r["tpr"], r["xtc"], out, log=log)
            got.append(out)
        except Exception as ex:
            log(f"[跳过] {r['rep']}/{r['slug']}: {ex}")
    return got


def equilibrated_frame(log=print):
    """生产轨迹还没跑时，用已平衡好的结构（NPT 末帧）出图，方便先看效果。

    注意：gmx trjconv 的 -pbc mol 必须配 .tpr 才能工作，
    只给 .gro 会直接报 "requires a .tpr file"。
    """
    tpr = os.path.join(root(), "03_system", "npt.tpr")
    gro = os.path.join(root(), "03_system", "npt.gro")
    if not (os.path.exists(tpr) and os.path.exists(gro)):
        return None
    out = os.path.join(figures_dir(), "equilibrated_last.pdb")
    # 组 1 = Protein（187 原子），同时用于 -center 与输出选择
    cmd = [gmx_exe(), "trjconv", "-s", tpr, "-f", gro, "-o", out,
           "-pbc", "mol", "-center"]
    p = subprocess.run(cmd, input="1\n1\n", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=_env_gmx(),
                       **hidden_subprocess_kwargs())
    if p.returncode != 0 or not os.path.exists(out):
        log((p.stdout or "")[-600:])
        log((p.stderr or "")[-600:])
        return None
    log(f"[回退] 尚无生产轨迹，改用平衡末帧结构：{os.path.basename(out)}")
    return out


def prepare_frames(log=print):
    """决定这次出图用哪些结构帧，顺序：
       1) 已有的生产轨迹代表帧（06_figures/*.pdb）
       2) 现场从各条生产轨迹（04_md/rep<N>/<压强>/prod.xtc）提取
       3) 都还没有 —— 回退到已平衡好的 NPT 末帧（先让你看到效果）
    """
    # 不再无条件拿 06_figures 里已有的 pdb（可能是上一批/旧轨迹的图）；
    # extract_frames 会按当前轨迹 tag + mtime 判断哪些帧仍然有效。
    frames = extract_frames(log=log)
    if frames:
        return frames
    one = equilibrated_frame(log=log)
    return [one] if one else []


def render_figure(pdb, png, log=print):
    """调用 PyMOL 无界面渲染一张带 Y702 高亮与关键距离标注的图。"""
    pml = os.path.join(figures_dir(), "make_figures.pml")
    if not os.path.exists(pml):
        raise FileNotFoundError(f"缺少出图脚本：{pml}")
    cmd = mamba("pymol", "-cq", pml, "--", pdb, png, "")
    p = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=_env(), timeout=600,
                       **hidden_subprocess_kwargs())
    if p.returncode != 0 or not os.path.exists(png):
        log((p.stdout or "")[-1200:])
        log((p.stderr or "")[-1200:])
        raise RuntimeError(f"PyMOL 出图失败：{os.path.basename(pdb)}")
    return png


# ----------------------------------------------------------------- v1.1 导出
# (sheet 名, 文件后缀, 说明)
EXPORT_SHEETS = [
    ("RMSD", "rmsd", "骨架 RMSD 时间序列"),
    ("RMSF", "rmsf", "每残基 RMSF"),
    ("Rg", "rg", "回转半径"),
    ("SASA", "sasa_total", "总 SASA"),
    ("SASA_每残基", "sasa_perres", "每残基 SASA（含 Y702）"),
    ("距离", "distances", "关键原子对距离"),
    ("二级结构", "dssp_summary", "DSSP 八类平均占比"),
    ("二级结构_逐帧", "dssp_perframe", "DSSP 逐帧占比"),
    ("氢键_逐帧", "hbond_perframe", "每帧氢键数"),
    ("氢键_残基对", "hbond_pairs", "氢键占有率与寿命"),
    ("氢键_每残基", "hbond_perres", "每残基氢键占有率"),
    ("盐桥_逐帧", "saltbridge_perframe", "每帧盐桥数"),
    ("盐桥_残基对", "saltbridge_pairs", "盐桥占有率"),
    ("聚类", "cluster_summary", "GROMOS 聚类"),
    ("每残基位移", "displacement_perres", "相对首帧平均位移"),
    ("表面静电", "electrostatics_perres", "Debye-Hückel 近似"),
    ("力扫描_逐帧", "force_events", "端到端距离 / 螺旋含量 / 事件"),
    ("多拷贝_逐链汇总", "chains_summary", "逐链 RMSD/Rg/SASA 均值±SD"),
    ("β_口径", "beta_summary", "E / B / B+E 三种 β 口径"),
    ("链间接触_逐帧", "interchain_contacts", "链间 Cα 接触对数与簇大小"),
    ("链间接触_汇总", "interchain_summary", "链间接触统计"),
]


def _all_tags(tags=None):
    return list(tags or analysis_tags())


def _stack(tags, suffix):
    """把同一类指标的多条轨迹叠成一个 DataFrame（加 tag 列）。"""
    import pandas as pd
    frames = []
    for t in tags:
        p = os.path.join(data_dir(), "%s_%s.csv" % (t, suffix))
        if not os.path.exists(p):
            continue
        try:
            df = pd.read_csv(p)
        except Exception:
            continue
        df.insert(0, "tag", t)
        frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else None


def _params_flat():
    import yaml
    cfg = {}
    if paths.is_historical():
        # 历史批次用归档时写进 manifest 的参数快照，不能拿当前工作区配置冒充
        try:
            with open(os.path.join(paths.base(), "manifest.json"),
                      encoding="utf-8") as f:
                cfg = (json.load(f) or {}).get("config") or {}
        except Exception:
            cfg = {}
    else:
        p = os.path.join(root(), "08_gui", "config.yaml")
        try:
            with open(p, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
        except Exception:
            cfg = {}
    rows = []
    for k, v in cfg.items():
        if k in ("pressure_conditions", "dist_pairs"):
            continue
        rows.append({"参数": k, "值": v})
    for i, c in enumerate(cfg.get("pressure_conditions") or [], 1):
        rows.append({"参数": "条件%d" % i,
                     "值": json.dumps(c, ensure_ascii=False)})
    return rows


def _fit_columns(ws, max_width=48):
    for col in ws.columns:
        width = max((len(str(c.value)) if c.value is not None else 0) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(12, width + 2), max_width)


def export_excel(out_path, tags=None):
    """一个工作簿多 sheet。缺数据的表也保留并写“未计算”，不静默消失。"""
    try:
        import openpyxl
        from openpyxl.styles import Font
        from openpyxl.utils.dataframe import dataframe_to_rows
    except Exception as ex:
        raise RuntimeError("缺少 openpyxl，无法导出 Excel。请先运行升级/安装脚本，"
                           "或在项目环境执行：micromamba install -p 01_setup/envs/md openpyxl。"
                           "（%s）" % ex)
    import pandas as pd
    from . import results
    tags = _all_tags(tags)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # 总览
    ws = wb.create_sheet("总览")
    rows = results.summary_rows(tags)
    keys = ["tag", "frames", "y702_sasa", "rmsd", "rg", "sasa", "rmsf_max", "ss"]
    heads = ["轨迹", "帧数", "Y702 SASA (Å²)", "RMSD (Å)", "Rg (Å)",
             "总 SASA (Å²)", "最大柔性残基", "二级结构"]
    ws.append(heads)
    for r in rows:
        ws.append([r.get(k, "—") for k in keys])
    ws.freeze_panes = "A2"

    # 参数
    ws = wb.create_sheet("参数")
    ws.append(["参数", "值"])
    for r in _params_flat():
        ws.append([r["参数"], str(r["值"])])
    ws.freeze_panes = "A2"

    for title, suffix, _desc in EXPORT_SHEETS:
        ws = wb.create_sheet(title[:31])
        df = _stack(tags, suffix)
        if df is None:
            ws.append(["(本批次未计算 %s)" % title])
            continue
        for row in dataframe_to_rows(df, index=False, header=True):
            ws.append(row)
        ws.freeze_panes = "A2"
        for c in ws[1]:
            c.font = Font(bold=True)

    for ws in wb.worksheets:
        _fit_columns(ws)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb.save(out_path)
    return out_path, len(wb.worksheets)


def _md_table(df, max_rows=40):
    if df is None or len(df) == 0:
        return "_（未计算）_\n"
    d = df.head(max_rows)
    cols = [str(c) for c in d.columns]
    out = ["| " + " | ".join(cols) + " |",
           "|" + "---|" * len(cols)]
    for _, r in d.iterrows():
        vals = []
        for v in r:
            if isinstance(v, float):
                vals.append("—" if pd.isna(v) else ("%.4g" % v))
            else:
                vals.append(str(v))
        out.append("| " + " | ".join(vals) + " |")
    if len(df) > max_rows:
        out.append("\n_（仅显示前 %d 行，完整数据见 CSV / Excel）_" % max_rows)
    return "\n".join(out) + "\n"


def export_markdown_tables(out_path, tags=None):
    from . import results
    tags = _all_tags(tags)
    L = ["# 肽省心 结果数据表\n",
         "*导出时间：%s*\n" % time.strftime("%Y-%m-%d %H:%M:%S"),
         "本文件由界面导出；数值与 05_analysis/data 下的 CSV 一致。\n"]
    L.append("## 总览\n")
    L.append(_md_table(pd.DataFrame(results.summary_rows(tags))))
    for title, suffix, desc in EXPORT_SHEETS:
        L.append("\n## %s\n\n%s\n" % (title, desc))
        L.append(_md_table(_stack(tags, suffix)))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return out_path


def export_bundle(out_path, tags=None):
    """完整结果包：数据 + 图 + 报告 + 参数 + manifest。不含大轨迹。"""
    import zipfile
    tags = _all_tags(tags)
    base = paths.base()
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for sub, pats in (("05_analysis/data", ("*.csv", "*.json", "*.pdb")),
                          ("06_figures", ("*.png", "*.pdb", "*.pml")),
                          ("07_report", ("*.md",))):
            d = os.path.join(base, sub)
            for pat in pats:
                for p in glob.glob(os.path.join(d, pat)):
                    z.write(p, os.path.join(sub, os.path.basename(p)))
        packed = [os.path.join(base, "04_md", "run_meta.json"),
                  os.path.join(base, "04_md", "analysis.json"),
                  os.path.join(base, "manifest.json")]
        if not paths.is_historical():
            packed.append(os.path.join(root(), "08_gui", "config.yaml"))
        for p in packed:
            if os.path.exists(p):
                z.write(p, os.path.basename(p))
        # 自动生成一份 Excel 一起带走（用独立临时文件，避免并发/残留旧表）
        try:
            import tempfile
            fd, tmp = tempfile.mkstemp(prefix="itim2_bundle_", suffix=".xlsx")
            os.close(fd)
            try:
                export_excel(tmp, tags)
                z.write(tmp, "ITIM2_结果表.xlsx")
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        except Exception:
            pass
    return out_path
