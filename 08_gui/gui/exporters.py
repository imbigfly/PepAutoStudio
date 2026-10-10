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
import subprocess
import sys

from . import md_bridge


def root():
    return md_bridge.root()


def data_dir():
    d = os.path.join(root(), "05_analysis", "data")
    os.makedirs(d, exist_ok=True)
    return d


def figures_dir():
    d = os.path.join(root(), "06_figures")
    os.makedirs(d, exist_ok=True)
    return d


def _env():
    e = dict(os.environ)
    e["MAMBA_ROOT_PREFIX"] = os.path.join(root(), "01_setup", "mamba")
    return e


def mamba(*cmd):
    r = root()
    return [os.path.join(r, "01_setup", "bin", "micromamba"), "run", "-p",
            os.path.join(r, "01_setup", "envs", "md")] + list(cmd)


def gmx_exe():
    """真实 gmx 二进制（不是 envs/md/bin/gmx 那个会按 uname 猜 SIMD 目录的包装脚本）。

    详见 tools/gmxpick.py 的说明：包装脚本在某些启动环境里会误选 x86 的
    bin.SSE2，导致 "cannot execute"。
    """
    r = root()
    tools = os.path.join(r, "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import gmxpick
    return gmxpick.gmx_bin(r)


def _env_gmx():
    """_env() 基础上再来一层：把正确的 SIMD 目录插到 PATH 最前面。"""
    r = root()
    tools = os.path.join(r, "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import gmxpick
    return gmxpick.env_with_gmx(r, _env())


# ----------------------------------------------------------------- 分析数据
def analysis_tags():
    """已产出分析数据的轨迹标签（按 *_dssp_summary.csv 识别）。"""
    tags = []
    for f in sorted(glob.glob(os.path.join(data_dir(), "*_dssp_summary.csv"))):
        tags.append(os.path.basename(f)[:-len("_dssp_summary.csv")])
    return tags


def iter_runs():
    """所有生产轨迹（新旧布局都认）-> [{rep, slug, tag, xtc, tpr, dir}]。

    目录布局由 tools/mdlayout.py 统一决定：新布局 04_md/rep<N>/<slug>/prod.*，
    旧的 04_md/rep<N>/prod_<slug>.* 也继续兼容。
    """
    tools = os.path.join(root(), "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import mdlayout
    out = []
    for r in mdlayout.iter_runs(os.path.join(root(), "04_md")):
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
    return sys.executable or "python3"


def analysis_command(force=False):
    """构造「运行分析」的命令行（用界面自己的解释器调 tools/mdanalysis.py）。"""
    cmd = [_py(), os.path.join(root(), "tools", "mdanalysis.py"),
           "--root", root()]
    if force:
        cmd.append("--force")
    return cmd


def build_system_command(force=False):
    """体系构建（界面「重建体系」按钮）——走 04_md/build_system.sh，
    内部是 tools/build_system.py，幂等：参数没变会直接跳过。"""
    r = root()
    cmd = ["bash", os.path.join(r, "04_md", "build_system.sh")]
    if force:
        cmd.append("--force")
    return cmd


def qc_command():
    """平衡质量检查（gmx energy 读 03_system/npt.edr）。"""
    return [sys.executable, os.path.join(root(), "tools", "qc_balance.py"),
            "--root", root(), "--json"]


def run_qc():
    """同步跑一次质量检查，返回 dict；失败返回 {'ok': False, 'error': ...}。"""
    p = subprocess.run(qc_command(), capture_output=True, text=True, timeout=600)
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
    让用户在正式开跑前就能确认「轨迹 → 数据 → 图 → 报告」整条链路是通的。"""
    r = root()
    return [_py(), os.path.join(r, "tools", "mdanalysis.py"), "--root", r,
            "--trj", os.path.join(r, "03_system", "npt.xtc"),
            "--tpr", os.path.join(r, "03_system", "npt.tpr"),
            "--tag", "demo_equil", "--discard-ns", "0", "--stride", "10",
            "--force"]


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
                       env=_env_gmx())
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
        if os.path.exists(out):
            got.append(out)
            continue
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
                       env=_env_gmx())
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
    frames = [f for f in available_frames()
              if os.path.basename(f) != "equilibrated_last.pdb"]
    if frames:
        return frames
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
    p = subprocess.run(cmd, capture_output=True, text=True, env=_env(), timeout=600)
    if p.returncode != 0 or not os.path.exists(png):
        log((p.stdout or "")[-1200:])
        log((p.stderr or "")[-1200:])
        raise RuntimeError(f"PyMOL 出图失败：{os.path.basename(pdb)}")
    return png
