#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
肽省心 多肽 MD 轨迹分析（基于 MDTraj + MDAnalysis）

产出（写到 --out 前缀的一组 CSV）：
  *_rmsd.csv        骨架 RMSD 时间序列 (Å)
  *_rmsf.csv        每残基 RMSF (Å)
  *_rg.csv          回转半径 (Å)
  *_sasa_total.csv  总 SASA (Å²)
  *_sasa_perres.csv 每残基 SASA (Å²)  —— 用于看 Y702 暴露度
  *_distances.csv   关键原子对距离时间序列 (Å)
  *_dssp_summary.csv 二级结构八类平均占比 (%)
  *_dssp_perframe.csv 逐帧二级结构占比 (%)

用法:
  python analyze.py --top 03_system/pep.gro --trj 04_md/rep1/prod_1bar.xtc \
                    --out 05_analysis/data/rep1_1bar --discard-ns 5
"""
import argparse, os
import numpy as np, pandas as pd, mdtraj as md

# 关键原子对（残基编号沿用全长 PECAM-1 的 700-710）
PAIRS = [
    ("Y702-K707",  702, "OH",  707, "NZ"),
    ("Y702-D709",  702, "OH",  709, "CG"),
    ("S703-K707",  703, "OG",  707, "NZ"),
    ("E704-K707",  704, "CD",  707, "NZ"),
    ("T700-R706",  700, "OG1", 706, "CZ"),
    ("V701-R706",  701, "CA",  706, "CA"),
]
AA3 = {"ALA":"A","ARG":"R","ASN":"N","ASP":"D","CYS":"C","GLN":"Q","GLU":"E",
       "GLY":"G","HIS":"H","ILE":"I","LEU":"L","LYS":"K","MET":"M","PHE":"F",
       "PRO":"P","SER":"S","THR":"T","TRP":"W","TYR":"Y","VAL":"V"}


def atom_index(traj, resid, name):
    # 注意：mdtraj 的 resid 是"残基下标(index)"，不是蛋白编号！
    # 本肽段的编号是 700-710，但下标只有 0-10，
    # 写成 resid 702 会选到空集（肽段只有 11 个残基），
    # 六对距离会被静默全部跳过 —— 必须用 resSeq。
    sel = traj.topology.select(f"resSeq {resid} and name {name}")
    if len(sel) == 0:
        sel = traj.topology.select(f"resSeq {resid} and not element H")
        if len(sel):
            a = traj.topology.atom(sel[0])
            print(f"[warn] 残基 {resid} 找不到原子 {name}，改用 {a.name}"
                  f"（近似替代，请在报告中注明）")
    if len(sel) == 0:
        print(f"[warn] 残基 {resid} 完全选不到任何原子，该原子对将被跳过")
    return sel


ITEM_ALIASES = {
    "rmsd": "RMSD", "rmsf": "RMSF", "sasa": "SASA",
    "回转半径": "Rg", "rg": "Rg",
    "原子距离": "DIST", "二级结构": "SS",
    "dist": "DIST", "ss": "SS", "dssp": "SS",
}


def load_pairs(path_or_json):
    """原子对表：接受 JSON 文件路径或 JSON 字符串；空则用内置的 6 对。"""
    import json as _json
    if not path_or_json:
        return PAIRS
    txt = path_or_json
    if os.path.exists(path_or_json):
        with open(path_or_json, encoding="utf-8") as f:
            txt = f.read()
    data = _json.loads(txt)
    if isinstance(data, dict):                       # 支持 04_md/analysis.json 整个文件
        data = data.get("pairs", [])
    out = []
    for p in data:
        try:
            out.append((str(p.get("name") or f"{p['res1']}-{p['res2']}"),
                        int(p["res1"]), str(p["atom1"]).strip(),
                        int(p["res2"]), str(p["atom2"]).strip()))
        except (KeyError, TypeError, ValueError):
            print(f"[warn] 原子对条目非法，已跳过：{p!r}")
    return out or PAIRS


def parse_items(s):
    if not s:
        return {"RMSD", "RMSF", "SASA", "Rg", "DIST", "SS"}
    got = set()
    for tok in str(s).replace("，", ",").split(","):
        tok = tok.strip()
        if not tok:
            continue
        got.add(ITEM_ALIASES.get(tok.lower(), ITEM_ALIASES.get(tok, tok)))
    return got or {"RMSD", "RMSF", "SASA", "Rg", "DIST", "SS"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", required=True, help="拓扑 (.gro/.pdb/.tpr)")
    ap.add_argument("--trj", required=True, help="轨迹 (.xtc)")
    ap.add_argument("--out", required=True, help="输出前缀")
    ap.add_argument("--discard-ns", type=float, default=0.0, help="丢弃前多少 ns 作为平衡段")
    ap.add_argument("--stride", type=int, default=10, help="抽帧步长")
    ap.add_argument("--pairs-json", default="",
                    help="原子对表（JSON 文件路径或 JSON 字符串）；不传则用内置 6 对")
    ap.add_argument("--items", default="",
                    help="只算这些项目，逗号分隔：RMSD,RMSF,SASA,回转半径,原子距离,二级结构")
    ap.add_argument("--ss-method", default="dssp8",
                    help="dssp8 = DSSP 八类原始分类；dssp3 = 简化三类")
    ap.add_argument("--hbond", action="store_true", help="计算肽内氢键")
    ap.add_argument("--saltbridge", action="store_true", help="计算盐桥")
    ap.add_argument("--cluster", action="store_true", help="结构叠合与 GROMOS 聚类")
    ap.add_argument("--electrostatics", action="store_true", help="轻量表面静电")
    ap.add_argument("--force-pn", type=float, default=None,
                    help="该轨迹对应的机械恒力（pN）；给出时计算转变事件")
    ap.add_argument("--apbs-frames", type=int, default=0,
                    help="APBS 代表帧数（0=不做）")
    ap.add_argument("--tag", default="", help="聚类代表结构文件名前缀")
    args = ap.parse_args()
    pairs = load_pairs(args.pairs_json)
    items = parse_items(args.items)
    print(f"[i] 分析项目: {'、'.join(sorted(items))}   原子对 {len(pairs)} 对   "
          f"二级结构算法: {args.ss_method}")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)

    print(f"[i] loading {args.trj}  top={args.top}")
    t = md.load(args.trj, top=args.top)
    # 每帧间隔(ps)直接读轨迹时间戳；无 tpr 时 t.timestep 不可靠
    dt_ps = float(t.time[1] - t.time[0]) if t.n_frames >= 2 else 5.0
    drop = int(round(args.discard_ns * 1000.0 / dt_ps)) if args.discard_ns > 0 else 0
    if drop >= t.n_frames:
        raise SystemExit(f"[错误] 要求丢弃前 {args.discard_ns} ns（{drop} 帧），"
                         f"但轨迹总共只有 {t.n_frames} 帧，请减小 --discard-ns")
    # 关键：mdtraj 的 rmsd/rmsf/compute_rg/shrake_rupley/compute_dssp/compute_distances
    # 都不接受 stride/slice 参数，必须自己先把轨迹切好（原来传 **kw 会直接报 TypeError）。
    sub = t[drop::args.stride]
    print(f"[i] frames={t.n_frames}, dt={dt_ps} ps, 丢弃 {drop} 帧, 步长 {args.stride}"
          f" -> 实际统计 {sub.n_frames} 帧")

    ca = sub.topology.select("name CA")
    made, skipped = [], []
    ss_pf = None
    extras = {}
    u = None
    if any((args.hbond, args.saltbridge, args.cluster, args.electrostatics)):
        try:
            import MDAnalysis as mda
            u = mda.Universe(args.top, args.trj)
        except Exception as ex:
            skipped.append("MDAnalysis 载入失败：%s" % ex)
    tag = args.tag or os.path.basename(args.out)

    # 1) RMSD (相对平衡后的第一帧)
    if "RMSD" in items:
        rmsd = md.rmsd(sub, sub, 0, atom_indices=ca) * 10.0        # nm -> Å
        pd.DataFrame({"time_ps": np.asarray(sub.time), "rmsd_A": rmsd}) \
            .to_csv(args.out + "_rmsd.csv", index=False)
        made.append("rmsd")

    # 2) RMSF
    if "RMSF" in items:
        rmsf = md.rmsf(sub, sub, 0, atom_indices=ca) * 10.0
        # mdtraj 的 Atom 对象没有 resSeq/resname，必须走 .residue
        resids = [sub.topology.atom(i).residue.resSeq for i in ca]
        resnames = [AA3.get(sub.topology.atom(i).residue.name, "X") for i in ca]
        pd.DataFrame({"resid": resids, "resname": resnames, "rmsf_A": rmsf}) \
            .to_csv(args.out + "_rmsf.csv", index=False)
        made.append("rmsf")

    # 3) 回转半径
    if "Rg" in items:
        rg = md.compute_rg(sub) * 10.0
        pd.DataFrame({"time_ps": np.asarray(sub.time), "rg_A": rg}) \
            .to_csv(args.out + "_rg.csv", index=False)
        made.append("rg")

    # 4) 总 SASA + 每残基 SASA
    if "SASA" in items:
        ss = md.shrake_rupley(sub, mode="residue") * 100.0         # nm^2 -> Å^2
        total = ss.sum(axis=1)
        pd.DataFrame({"time_ps": np.asarray(sub.time), "sasa_total_A2": total}) \
            .to_csv(args.out + "_sasa_total.csv", index=False)
        rescols = [f"{AA3.get(r.name,'X')}{r.resSeq}"
                   for r in sub.topology.residues if r.is_protein]
        # 首列放时间，与 rmsd/rg/sasa_total 的时间序列列式保持一致
        # （这样画「Y702 溶剂暴露随时间」时不用再去猜帧间隔）
        df_ss = pd.DataFrame(ss, columns=rescols)
        df_ss.insert(0, "time_ps", np.asarray(sub.time))
        df_ss.to_csv(args.out + "_sasa_perres.csv", index=False)
        made.append("sasa")

    # 5) 关键距离（原子对来自界面第 ⑥ 页的「关注的原子对距离」表）
    pairs_idx, names = [], []
    for name, r1, a1, r2, a2 in (pairs if "DIST" in items else []):
        i1, i2 = atom_index(sub, r1, a1), atom_index(sub, r2, a2)
        if len(i1) and len(i2):
            pairs_idx.append([i1[0], i2[0]]); names.append(name)
        else:
            print(f"[warn] 跳过原子对 {name}（残基 {r1} 或 {r2} 选不到原子）")
    df = None
    if "DIST" in items:
        if not names:
            raise SystemExit("[错误] 一对距离都没算出来："
                             "请检查界面「原子对距离」表里的残基编号与原子名是否正确")
        d = md.compute_distances(sub, pairs_idx, periodic=True) * 10.0
        df = pd.DataFrame(d, columns=names)
        df.insert(0, "time_ps", np.asarray(sub.time))   # 轨迹时间戳，最准
        df.to_csv(args.out + "_distances.csv", index=False)
        made.append("distances")

    # 6) DSSP 二级结构（界面第 ⑥ 页可选八类 / 简化三类）
    simple = str(args.ss_method).lower() in ("dssp3", "3", "simple", "简化三类")
    ss_str = md.compute_dssp(sub, simplified=simple)
    cats = ["H", "E", "C"] if simple else ["H", "G", "I", "E", "B", "T", "S", "C"]
    norm = {" ": "C", "-": "C", "NA": "C"}
    summ = None
    if "SS" in items:
        rows = []
        for fr in ss_str:
            fr = [norm.get(c, c) for c in fr]
            n = max(len(fr), 1)
            rows.append({c: 100.0 * fr.count(c) / n for c in cats})
        pf = pd.DataFrame(rows)
        pf.to_csv(args.out + "_dssp_perframe.csv", index=False)
        ss_pf = pf
        summ = pf.mean().to_frame("percent").T.round(3)
        summ.to_csv(args.out + "_dssp_summary.csv", index=False)
        made.append("dssp_summary")
        print("\n=== DSSP 平均占比 (%) ===")
        print(summ.to_string(index=False))

    if df is not None:
        print("\n=== 关键距离 均值±标准差 (Å) ===")
        print(df[names].agg(["mean", "std"]).round(2).to_string())

    # ---- v1.1 结构解读（任何一项失败都只跳过，不影响主分析）----
    try:
        import extras as _ex
        if args.hbond and u is not None:
            extras["hbond"] = _ex.run_hbond(u, drop, args.stride, dt_ps, args.out)
        if args.saltbridge and u is not None:
            _ex.run_saltbridge(u, drop, args.stride, args.out)
            extras["saltbridge"] = True
        if args.cluster:
            extras["cluster"] = _ex.run_cluster(sub, ca, args.out, tag)
        if ss_pf is not None:
            _ex.run_ss_heatmap(ss_str, sub, args.out)
        if args.electrostatics:
            extras["electrostatics"] = _ex.run_electrostatics(
                sub, ca, args.out, tag,
                sasa_csv=args.out + "_sasa_perres.csv")
        if args.apbs_frames and args.apbs_frames > 0:
            extras["apbs"] = _ex.run_apbs(
                sub, ca, args.out, tag, n_frames=args.apbs_frames,
                cluster_csv=args.out + "_cluster_summary.csv")
        if args.force_pn is not None:
            extras["force"] = _ex.run_force(sub, ca, ss_pf, drop, args.stride,
                                            dt_ps, args.force_pn, args.out)
    except Exception as ex:
        import traceback
        traceback.print_exc()
        skipped.append("结构解读计算失败：%s" % ex)

    # 记录这次到底算了什么（mdanalysis.py 靠它判断要不要重算）
    import json as _json
    with open(args.out + "_meta.json", "w", encoding="utf-8") as f:
        _json.dump({"frames": int(sub.n_frames), "dt_ps": dt_ps, "stride": args.stride,
                    "discard_ns": args.discard_ns, "items": sorted(items),
                    "ss_method": "dssp3" if simple else "dssp8",
                    "pairs": [p[0] for p in (pairs if "DIST" in items else [])],
                    "extras": extras, "skipped": skipped,
                    "force_pN": args.force_pn,
                    "outputs": made, "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S")},
                   f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
