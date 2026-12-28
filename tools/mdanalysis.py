#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
轨迹 -> 分析数据（05_analysis/data/*.csv）

每条轨迹两步：
  1) gmx trjconv：去掉水与离子，只留肽段（187 原子）-> <tag>_pep.xtc
     这一步不能省：analyze.py 的回转半径 / SASA / DSSP 都是按"只有肽段"来算的，
     直接把 21,000 原子的含水体系统喂进去，DSSP 占比会被 6,985 个残基稀释成
     毫无意义的数字（"卷曲"会假性接近 100%）。
  2) analyze.py：RMSD / RMSF / 回转半径 / SASA / 关键原子对距离 / DSSP 八类
     -> 05_analysis/data/<tag>_*.csv

用法:
  python tools/mdanalysis.py --root <项目根>                 # 全部轨迹（已算过的跳过）
  python tools/mdanalysis.py --root <项目根> --force         # 强制重算
  python tools/mdanalysis.py --root <项目根> --discard-ns 5 --stride 10
  # 也可单独指定一条（用于验证）：
  python tools/mdanalysis.py --root <项目根> --trj X.xtc --tpr X.tpr --tag demo
"""
import argparse, glob, json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gmxpick          # 挑对架构的 gmx，别走会误判的 bin/gmx 包装脚本
import mdlayout         # 生产轨迹目录布局的唯一真相源（新旧布局都认）
from mdplatform import hidden_subprocess_kwargs

PROTEIN_GROUP = 1          # tpr 默认组里 1 = Protein（187 原子）——实测确认

DEFAULTS = {"discard_ns": 5.0, "stride": 10,
            "ss_method": "DSSP 八类（H G I E B T S C）",
            "items": ["RMSD", "RMSF", "SASA", "回转半径", "原子距离", "二级结构"],
            "pairs": [], "fig": {"tool": "PyMOL", "dpi": 300}}


def load_analysis_cfg(root):
    """读 04_md/analysis.json —— 界面第 ⑥ 页的参数（丢弃平衡段/抽帧步长/
    二级结构算法/分析项目/原子对表）就是通过这个文件生效的。"""
    cfg = dict(DEFAULTS)
    p = os.path.join(root, "04_md", "analysis.json")
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception as ex:
            print(f"[warn] 读取 {p} 失败，改用默认分析参数：{ex}")
    return cfg


def load_conditions(root):
    """slug -> 条件 dict（旧 run_meta 只有 ref_p 也能用）。"""
    try:
        import conditions as condmod
        with open(os.path.join(root, "04_md", "run_meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
        return {c["slug"]: condmod.normalize(c, meta.get("prod_ns", 100.0))
                for c in (meta.get("conditions") or [])}
    except Exception:
        return {}


def ss_flag(name):
    """界面上的中文选项 -> analyze.py 的 --ss-method 取值。"""
    return "dssp3" if "简化" in str(name) else "dssp8"


def env_for(root):
    """子进程的环境变量。

    额外做一件事：把"架构正确的那份 gmx 目录"（bin.ARM_NEON_ASIMD 之类）
    插到 PATH 最前面。conda 的 activate.d 也干这件事，但它内部同样靠
    `uname -m` 猜目录，在从 Finder 启动的 app 里会失手；这里用 Python 的
    platform.machine() 自己挑，稳定。
    """
    e = dict(os.environ)
    from mdplatform import mamba_prefix
    e["MAMBA_ROOT_PREFIX"] = mamba_prefix(root)
    e = gmxpick.env_with_gmx(root, e)
    from mdplatform import fflib
    fflib = fflib()
    if os.path.isdir(fflib):
        old = e.get("GMXLIB")
        e["GMXLIB"] = fflib + ((":" + old) if old else "")
    return e


def gmx(root):
    """真实 gmx 可执行文件（跳过 bin/gmx 包装脚本）。"""
    return gmxpick.gmx_bin(root)


def mamba(root, *cmd):
    """在项目运行时环境里执行命令。

    源码布局用 micromamba run（会帮忙设好 PATH/DLL 搜索路径）。
    安装布局（Windows 原生离线包）不带 micromamba，PATH 上也没有，
    直接调运行时自己的 python；DLL 搜索路径由 sitecustomize 负责，
    GMXLIB/GPU 目录由 env_for() 负责。
    """
    from mdplatform import micromamba_bin, env_dir
    env = env_dir(root)
    mb = micromamba_bin(root)
    if mb and os.path.isfile(mb):
        return [mb, "run", "-p", env] + list(cmd)
    py = None
    for cand in (os.path.join(env, "python.exe"),
                 os.path.join(env, "Scripts", "python.exe"),
                 os.path.join(env, "bin", "python"),
                 os.path.join(env, "bin", "python3")):
        if os.path.isfile(cand):
            py = cand
            break
    if py is None:
        py = sys.executable
    head = list(cmd[:1])
    rest = list(cmd[1:])
    if head and str(head[0]).lower() in ("python", "python.exe",
                                        "python3", "python3.exe"):
        return [py] + rest
    return list(cmd)


def find_runs(root):
    """列出所有生产轨迹（新布局 04_md/rep<N>/<slug>/prod.* 与旧布局都认）。

    返回 [{rep, slug, tag, xtc, tpr}, ...]。目录布局由 tools/mdlayout.py 统一
    决定，分析/状态/报告三处共用同一套规则，避免各写一份 glob 走岔。
    """
    runs = []
    md = os.path.join(root, "04_md")
    for r in mdlayout.iter_runs(md):
        xtc = r["prefix"] + ".xtc"
        tpr = r["prefix"] + ".tpr"
        if not (os.path.exists(xtc) and os.path.exists(tpr)):
            continue
        runs.append({"rep": "rep%d" % r["rep"], "slug": r["slug"],
                     "tag": mdlayout.tag_of(r), "xtc": xtc, "tpr": tpr})
    return runs


def datadir(root):
    d = os.path.join(root, "05_analysis", "data")
    os.makedirs(d, exist_ok=True)
    return d


def load_system_meta(root):
    """读取 03_system/system_meta.json；旧工程没有这个文件时返回空 dict。"""
    p = os.path.join(root, "03_system", "system_meta.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def cleanup_backups(d):
    """GROMACS 覆盖写文件时会留下 `#文件名#` 备份，别让它污染数据目录。"""
    for f in glob.glob(os.path.join(d, "#*#")):
        try:
            os.remove(f)
        except OSError:
            pass


def strip_protein(root, run, force=False, log=print):
    """去水去离子，抽成只含肽段的轨迹。返回 pep.xtc 路径。"""
    out = os.path.join(datadir(root), f"{run['tag']}_pep.xtc")
    if os.path.exists(out) and not force:
        try:
            src_m = max(os.path.getmtime(run["xtc"]), os.path.getmtime(run["tpr"]))
            if os.path.getmtime(out) >= src_m:
                log(f"[skip] {run['tag']} 肽段轨迹已存在且不早于原始轨迹")
                return out
            log(f"[redo] {run['tag']} 肽段轨迹早于原始轨迹，重新提取")
        except OSError:
            pass
    log(f"[strip] {run['tag']} 去水去离子中 ...")
    # 直接用真实二进制，不用 micromamba run gmx：包装脚本会按 uname 猜 SIMD
    # 目录，猜错就 exec 一个不存在的 bin.SSE2/gmx。
    cmd = [gmx(root), "trjconv", "-s", run["tpr"], "-f", run["xtc"],
           "-o", out, "-pbc", "mol", "-center"]
    p = subprocess.run(cmd, input=f"{PROTEIN_GROUP}\n{PROTEIN_GROUP}\n",
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env_for(root),
                       **hidden_subprocess_kwargs())
    if p.returncode != 0 or not os.path.exists(out):
        log(p.stdout[-1500:])
        log(p.stderr[-1500:])
        raise RuntimeError(f"trjconv 失败：{run['tag']}")
    cleanup_backups(os.path.dirname(out))
    log(f"        -> {out}")
    return out


ANALYSIS_SUFFIXES = ["_rmsd.csv", "_rmsf.csv", "_rg.csv", "_sasa_total.csv",
                      "_sasa_perres.csv", "_distances.csv", "_dssp_summary.csv",
                      "_dssp_perframe.csv", "_meta.json",
                      "_chains_summary.csv", "_interchain_contacts.csv",
                      "_interchain_summary.csv", "_beta_summary.csv",
                      "_hbond_perframe.csv", "_hbond_pairs.csv", "_hbond_perres.csv",
                      "_hbond_meta.json", "_saltbridge_perframe.csv",
                      "_saltbridge_pairs.csv", "_saltbridge_meta.json",
                      "_cluster_summary.csv", "_cluster_rmsd_matrix.csv",
                      "_cluster_meta.json", "_displacement_perres.csv",
                      "_ss_heatmap.csv", "_electrostatics_perres.csv",
                      "_electrostatics.pdb", "_electrostatics_meta.json",
                      "_apbs_status.json", "_force_events.csv", "_force_metrics.json"]


def purge_outputs(prefix, log=print):
    """重算前清掉这一条轨迹的旧产物。
    否则界面上取消勾选某个分析项目后，上一次算出来的 CSV 会留在目录里，
    报告和结果页会把它当作本次结果继续展示。"""
    n = 0
    for suf in ANALYSIS_SUFFIXES:
        p = prefix + suf
        if os.path.exists(p):
            try:
                os.remove(p)
                n += 1
            except OSError:
                pass
    if n:
        log(f"[clean] 已清理 {n} 个旧分析产物")


def purge_aggregate_outputs(root, log=print):
    """强制重算全部轨迹前，清掉聚合 QC；它们必须随本次分析一起重建。
    否则旧的 qc_production.json / replicate_statistics.json 会被报告继续读取。"""
    data = datadir(root)
    removed = []
    for name in ("qc_production.json", "qc_production.csv",
                 "replicate_statistics.json"):
        p = os.path.join(data, name)
        if os.path.exists(p):
            try:
                os.remove(p)
                removed.append(name)
            except OSError:
                pass
    if removed:
        log("[clean] 已清理旧聚合 QC：%s" % "、".join(removed))


_ITEM_SUFFIX = {
    "RMSD": "_rmsd.csv", "RMSF": "_rmsf.csv", "SASA": "_sasa_total.csv",
    "回转半径": "_rg.csv", "Rg": "_rg.csv",
    "原子距离": "_distances.csv", "DIST": "_distances.csv",
    "二级结构": "_dssp_summary.csv", "SS": "_dssp_summary.csv",
}


def _required_suffixes(items):
    out = []
    for it in items or []:
        suf = _ITEM_SUFFIX.get(str(it).strip())
        if suf and suf not in out:
            out.append(suf)
    return out


def run_analyze(root, run, pep, acfg, force=False, log=print):
    """调用 analyze.py，产出 <tag>_*.csv。
    "要不要重算"用 <tag>_meta.json 里的参数指纹判断——
    界面上改了分析项目/原子对/步长，已有结果会自动重算，而不是被跳过。"""
    prefix = os.path.join(datadir(root), run["tag"])
    items = acfg.get("items") or DEFAULTS["items"]
    ss = ss_flag(acfg.get("ss_method"))
    pairs = acfg.get("pairs") or []
    cond = load_conditions(root).get(run["slug"], {})
    force_pn = cond.get("force_pN") if cond.get("kind") == "constant_force" else None
    sys_meta = load_system_meta(root)
    copies = max(int(sys_meta.get("copies", 1) or 1), 1)
    residues_per_copy = int(sys_meta.get("residues_per_copy", 0) or 0)
    beta_mode = str(acfg.get("beta_mode", "E") or "E")
    want = {"items": sorted(items), "stride": int(acfg["stride"]),
            "discard_ns": float(acfg["discard_ns"]), "ss_method": ss,
            "pairs": [str(p.get("name", "")) for p in pairs],
            "hbond": bool(acfg.get("hbond", True)),
            "saltbridge": bool(acfg.get("saltbridge", True)),
            "cluster": bool(acfg.get("cluster", True)),
            "electrostatics": bool(acfg.get("electrostatics", True)),
            "apbs_frames": int(acfg.get("apbs_frames", 0) or 0),
            "copies": copies, "residues_per_copy": residues_per_copy,
            "beta_mode": beta_mode,
            "force_pN": force_pn}
    meta_p = prefix + "_meta.json"
    if os.path.exists(meta_p) and not force:
        try:
            with open(meta_p, encoding="utf-8") as f:
                got = json.load(f)
            if all(got.get(k) == want[k] for k in want):
                missing = [suf for suf in _required_suffixes(items)
                           if not os.path.exists(prefix + suf)]
                if not missing:
                    log(f"[skip] {run['tag']} 分析结果已存在且参数未变")
                    return prefix
                log(f"[redo] {run['tag']} 缺少分析输出 {','.join(missing)}，重新计算")
            else:
                log(f"[redo] {run['tag']} 分析参数已变，重新计算")
        except Exception:
            pass

    script = os.path.join(root, "05_analysis", "scripts", "analyze.py")
    # 多拷贝必须用“纯蛋白参考结构”做拓扑；旧工程/单体回退到 pep.gro。
    top_ref = os.path.join(root, "03_system", "protein_ref.pdb")
    top = top_ref if os.path.exists(top_ref) else os.path.join(
        root, "03_system", "pep.gro")
    purge_outputs(prefix, log=log)
    log(f"[analyze] {run['tag']} 计算 {'、'.join(items)} ..."
        + (f"（{copies} 条链）" if copies > 1 else ""))
    cmd = mamba(root, "python", script, "--top", top, "--trj", pep,
                "--out", prefix, "--discard-ns", str(acfg["discard_ns"]),
                "--stride", str(acfg["stride"]), "--ss-method", ss,
                "--items", ",".join(items),
                "--copies", str(copies),
                "--beta-mode", beta_mode,
                "--tag", run["tag"])
    if residues_per_copy > 0:
        cmd += ["--residues-per-copy", str(residues_per_copy)]
    if pairs:
        cmd += ["--pairs-json", json.dumps(pairs, ensure_ascii=False)]
    for k, flag in (("hbond", "--hbond"), ("saltbridge", "--saltbridge"),
                    ("cluster", "--cluster"), ("electrostatics", "--electrostatics")):
        if acfg.get(k, True):
            cmd.append(flag)
    if int(acfg.get("apbs_frames", 0) or 0) > 0:
        cmd += ["--apbs-frames", str(int(acfg.get("apbs_frames")))]
    if force_pn is not None:
        cmd += ["--force-pn", str(force_pn)]
    p = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env_for(root),
                       **hidden_subprocess_kwargs())
    tail = [l for l in p.stdout.splitlines() if l.strip()][-16:]
    for l in tail:
        log("        " + l)
    if p.returncode != 0:
        log((p.stderr or "")[-1500:])
        raise RuntimeError(f"analyze.py 失败：{run['tag']}")
    return prefix


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--trj", help="只分析这一条轨迹")
    ap.add_argument("--tpr", help="上面轨迹对应的 tpr")
    ap.add_argument("--tag", default="demo", help="--trj 模式下使用的标签")
    ap.add_argument("--discard-ns", type=float, default=None,
                    help="不传则用 04_md/analysis.json 里的界面设置")
    ap.add_argument("--stride", type=int, default=None,
                    help="不传则用 04_md/analysis.json 里的界面设置")
    a = ap.parse_args()

    root = os.path.realpath(a.root)
    if a.force and not a.trj:
        purge_aggregate_outputs(root)
    acfg = load_analysis_cfg(root)
    if a.discard_ns is not None:
        acfg["discard_ns"] = a.discard_ns
    if a.stride is not None:
        acfg["stride"] = a.stride
    print(f"[mdanalysis] 分析参数：丢弃前 {acfg['discard_ns']} ns、抽帧步长 {acfg['stride']}、"
          f"二级结构 {ss_flag(acfg.get('ss_method'))}、"
          f"项目 {'、'.join(acfg.get('items') or [])}、"
          f"原子对 {len(acfg.get('pairs') or [])} 对")
    if a.trj:
        runs = [{"rep": "-", "slug": a.tag, "tag": a.tag,
                 "xtc": os.path.abspath(a.trj),
                 "tpr": os.path.abspath(a.tpr or (a.trj[:-4] + ".tpr"))}]
    else:
        runs = find_runs(root)

    if not runs:
        print("[mdanalysis] 没找到任何轨迹（04_md/rep<N>/<压强>/prod.xtc）。")
        print("             正式跑之前这是正常的：生产模拟还没开始。")
        return 1

    print(f"[mdanalysis] 共 {len(runs)} 条轨迹待处理")
    print(f"[mdanalysis] GROMACS：{gmx(root)}")
    ok = 0
    for r in runs:
        try:
            pep = strip_protein(root, r, force=a.force)
            run_analyze(root, r, pep, acfg, force=a.force)
            ok += 1
        except Exception as ex:
            print(f"[FAIL] {r['tag']}: {ex}")
    print(f"[mdanalysis] 完成 {ok}/{len(runs)} 条")
    return 0 if ok == len(runs) else 1


if __name__ == "__main__":
    sys.exit(main())
