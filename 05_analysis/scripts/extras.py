# -*- coding: utf-8 -*-
"""v1.1 结构解读指标：氢键 / 盐桥 / 聚类 / 表面静电 / 力扫描事件。

全部返回独立的 CSV/JSON，不改变原有 RMSD/RMSF/SASA/DSSP 产物。
缺失依赖时抛错，由 analyze.py 捕获并写 *_meta 的 skipped 列表。
"""
import json
import os
import shutil
import sys

import numpy as np
import pandas as pd

AA3 = {"ALA":"A","ARG":"R","ASN":"N","ASP":"D","CYS":"C","GLN":"Q","GLU":"E",
       "GLY":"G","HIS":"H","ILE":"I","LEU":"L","LYS":"K","MET":"M","PHE":"F",
       "PRO":"P","SER":"S","THR":"T","TRP":"W","TYR":"Y","VAL":"V"}
CHARGE = {"ARG": 1.0, "LYS": 1.0, "ASP": -1.0, "GLU": -1.0, "HIS": 0.1}
BACKBONE = {"N", "H", "HN", "HA", "CA", "C", "O", "OXT", "H1", "H2", "H3"}


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _find_tool(*names):
    """在当前 PATH、当前 Python 环境的 bin、项目独立 apbs 环境里找可执行文件。

    GUI 由 .app / run_gui.sh 启动时通常已把 envs/md/bin 放进 PATH；但命令行
    直接调用 analyze.py 时 PATH 往往没有它，所以这里显式补查 sys.executable
    所在目录和 01_setup/envs/*/bin，避免“装了却报未找到”。
    """
    cands = []
    exe_dir = os.path.dirname(os.path.realpath(sys.executable))
    cands.append(exe_dir)
    # <项目>/01_setup/envs/md/bin/python -> <项目>/01_setup/envs
    envs = os.path.dirname(os.path.dirname(exe_dir))
    if os.path.basename(envs) == "envs" and os.path.isdir(envs):
        for name in sorted(os.listdir(envs)):
            cands.append(os.path.join(envs, name, "bin"))
    for d in cands:
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _figdir(out):
    """图/着色脚本输出目录：项目内 05_analysis/data/... -> 06_figures；
    其他临时路径则放在输出目录旁的 figures/，避免越权写到 /private/06_figures。"""
    d = os.path.dirname(os.path.abspath(out))
    probe = d
    while True:
        if os.path.basename(probe) in ("05_analysis", "04_md", "08_gui"):
            root = os.path.dirname(probe)
            return os.path.join(root, "06_figures")
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return os.path.join(d, "figures")


def run_hbond(u, drop, stride, dt_ps, out, log=print):
    from MDAnalysis.analysis.hydrogenbonds.hbond_analysis import (
        HydrogenBondAnalysis as HBA)
    # 只统计肽段内部氢键。早期写法没有限定 protein，水/离子的 O、H 也会被算进来，
    # 全体系轨迹上会得到大量无意义的“水-水氢键”。肽-水氢键单独在报告里说明。
    hba = HBA(u, donors_sel="protein and name N* O* S*",
              hydrogens_sel="protein and name H*",
              acceptors_sel="protein and name O* N* S*", d_a_cutoff=3.5,
              d_h_a_angle_cutoff=120, update_selections=False)
    hba.run(start=drop, step=stride, verbose=False)
    hb = hba.results.hbonds
    n_used = len(range(drop, u.trajectory.n_frames, stride))
    idx = lambda fr: int((int(fr) - drop) // stride)
    counts = np.zeros(max(n_used, 1), dtype=int)
    pair_frames, pair_meta = {}, {}
    res_frames = {}
    for row in hb:
        fr, d, h, a = int(row[0]), int(row[1]), int(row[2]), int(row[3])
        j = idx(fr)
        if not (0 <= j < len(counts)):
            continue
        counts[j] += 1
        da = u.atoms[d]
        aa = u.atoms[a]
        r1, r2 = da.residue, aa.residue
        key = (int(r1.resid), int(r2.resid))
        pair_frames.setdefault(key, set()).add(j)
        pair_meta.setdefault(key, (str(da.name), str(aa.name)))
        res_frames.setdefault(int(r1.resid), set()).add(j)
        res_frames.setdefault(int(r2.resid), set()).add(j)

    df = pd.DataFrame({"frame": np.arange(len(counts)),
                       "time_ps": [drop * dt_ps + i * stride * dt_ps
                                   for i in range(len(counts))],
                       "n_hbond": counts})
    df.to_csv(out + "_hbond_perframe.csv", index=False)

    frame_dt = stride * dt_ps
    rows = []
    for (r1, r2), frames in pair_frames.items():
        occ = len(frames) / float(max(n_used, 1))
        # 平均连续存在时长（寿命近似）
        xs = sorted(frames)
        runs, cur = [], 1
        for a, b in zip(xs, xs[1:]):
            if b == a + 1:
                cur += 1
            else:
                runs.append(cur); cur = 1
        if xs:
            runs.append(cur)
        life = (np.mean(runs) * frame_dt / 1000.0) if runs else 0.0
        a1, a2 = pair_meta[(r1, r2)]
        kind = ("bb-bb" if a1 in BACKBONE and a2 in BACKBONE else
                "sc-sc" if a1 not in BACKBONE and a2 not in BACKBONE else "mixed")
        rows.append({"res1": r1, "res2": r2,
                     "pair": "%s%d-%s%d" % (AA3.get(u.residues[u.residues.resids == r1].resnames[0], "X"), r1,
                                            AA3.get(u.residues[u.residues.resids == r2].resnames[0], "X"), r2),
                     "atom1": a1, "atom2": a2, "kind": kind,
                     "occupancy": occ, "mean_lifetime_ns": life})
    res_df = pd.DataFrame(rows).sort_values("occupancy", ascending=False) if rows else pd.DataFrame(
        columns=["res1", "res2", "pair", "atom1", "atom2", "kind", "occupancy", "mean_lifetime_ns"])
    res_df.to_csv(out + "_hbond_pairs.csv", index=False)

    occ_rows = []
    for resid, frames in sorted(res_frames.items()):
        mm = u.residues[u.residues.resids == resid]
        if not len(mm):
            continue
        occ_rows.append({"resid": resid, "resname": AA3.get(mm.resnames[0], "X"),
                         "occupancy": len(frames) / float(max(n_used, 1))})
    pd.DataFrame(occ_rows).to_csv(out + "_hbond_perres.csv", index=False)
    meta = {"method": "MDAnalysis HydrogenBondAnalysis",
            "d_a_cutoff_A": 3.5, "angle_cutoff_deg": 120,
            "frames": int(n_used), "stride": stride, "discard_ns": drop * dt_ps / 1000.0,
            "n_pairs": int(len(res_df)),
            "note": "肽内氢键；未把水/离子计入，避免全体系轨迹出现水-水氢键"}
    _write_json(out + "_hbond_meta.json", meta)
    log("        氢键：%d 对，平均每帧 %.2f 个" % (len(res_df), counts.mean() if len(counts) else 0))
    return meta


def run_saltbridge(u, drop, stride, out, log=print):
    pos_sel = "(resname ARG and name NH1 NH2 NE) or (resname LYS and name NZ)"
    neg_sel = "(resname ASP and name OD1 OD2) or (resname GLU and name OE1 OE2)"
    pos = u.select_atoms(pos_sel)
    neg = u.select_atoms(neg_sel)
    resid_of = lambda a: int(a.residue.resid)
    n_used = len(range(drop, u.trajectory.n_frames, stride))
    counts = np.zeros(max(n_used, 1), dtype=int)
    pair_frames = {}
    frames = list(range(drop, u.trajectory.n_frames, stride))
    for j, fr in enumerate(frames):
        u.trajectory[fr]
        if not len(pos) or not len(neg):
            continue
        from MDAnalysis.analysis.distances import distance_array
        d = distance_array(pos.positions, neg.positions)
        ii, jj = np.where(d <= 4.0)
        counts[j] = len(set((resid_of(pos[i]), resid_of(neg[k])) for i, k in zip(ii, jj)))
        for i, k in zip(ii, jj):
            key = (resid_of(pos[i]), resid_of(neg[k]))
            pair_frames.setdefault(key, set()).add(j)
    pd.DataFrame({"frame": np.arange(len(counts)), "n_saltbridge": counts}) \
        .to_csv(out + "_saltbridge_perframe.csv", index=False)
    rows = []
    for (r1, r2), fs in pair_frames.items():
        m1 = u.residues[u.residues.resids == r1]
        m2 = u.residues[u.residues.resids == r2]
        if not len(m1) or not len(m2):
            continue
        rows.append({"res1": r1, "res2": r2,
                     "pair": "%s%d-%s%d" % (AA3.get(m1.resnames[0], "X"), r1,
                                            AA3.get(m2.resnames[0], "X"), r2),
                     "occupancy": len(fs) / float(max(n_used, 1))})
    df = pd.DataFrame(rows).sort_values("occupancy", ascending=False) if rows else pd.DataFrame(
        columns=["res1", "res2", "pair", "occupancy"])
    df.to_csv(out + "_saltbridge_pairs.csv", index=False)
    _write_json(out + "_saltbridge_meta.json",
                {"method": "Arg/Lys 正电基团 vs Asp/Glu 负电基团",
                 "cutoff_A": 4.0, "frames": int(n_used), "n_pairs": int(len(df))})
    log("        盐桥：%d 对，平均每帧 %.2f 个" % (len(df), counts.mean() if len(counts) else 0))
    return df


def run_cluster(sub, ca, out, tag, cutoff_A=1.5, log=print, residues_per_copy=0):
    """贪心 GROMOS：与已有簇代表结构 RMSD < cutoff 就归入该簇。"""
    n = sub.n_frames
    if n == 0:
        return {}
    mat = np.zeros((n, n), dtype=np.float32)
    for i in range(n):
        mat[i] = __import__("mdtraj").rmsd(sub, sub, i, atom_indices=ca) * 10.0
    reps, assign = [], np.full(n, -1, dtype=int)
    for i in range(n):
        if not reps:
            reps.append(i); assign[i] = 0; continue
        d = mat[i, reps]
        j = int(np.argmin(d))
        if float(d[j]) <= cutoff_A:
            assign[i] = j
        else:
            reps.append(i); assign[i] = len(reps) - 1
    # medoid：簇内平均 RMSD 最小的帧
    medoids = []
    for k, rep in enumerate(reps):
        members = np.where(assign == k)[0]
        if len(members) == 1:
            medoids.append(int(members[0])); continue
        submat = mat[np.ix_(members, members)]
        medoids.append(int(members[int(np.argmin(submat.mean(axis=1)))]))
    cdir = os.path.join(os.path.dirname(out), "clusters")
    os.makedirs(cdir, exist_ok=True)
    rows = []
    for k, (rep, med) in enumerate(zip(reps, medoids)):
        size = int((assign == k).sum())
        pdb = os.path.join(cdir, "%s_cluster%d.pdb" % (tag, k + 1))
        try:
            sub[int(med)].save_pdb(pdb)
        except Exception:
            pdb = ""
        rows.append({"cluster": k + 1, "size": size,
                     "fraction": size / float(n), "representative_frame": int(rep),
                     "medoid_frame": int(med), "pdb": pdb})
    pd.DataFrame(rows).to_csv(out + "_cluster_summary.csv", index=False)
    pd.DataFrame(mat, columns=[str(i) for i in range(n)]) \
        .to_csv(out + "_cluster_rmsd_matrix.csv", index=False)
    # 每残基平均位移（对齐到首帧后）
    aligned = sub[:]
    try:
        aligned.superpose(sub, 0, atom_indices=ca)
        xyz = aligned.xyz * 10.0
    except Exception:
        xyz = sub.xyz * 10.0
    disp = np.linalg.norm(xyz - xyz[0:1], axis=2)
    res = [sub.topology.atom(i).residue for i in ca]
    chains = [i // residues_per_copy + 1 if residues_per_copy and len(res) > residues_per_copy
              else 1 for i in range(len(res))]
    pd.DataFrame({"chain": chains,
                  "resid": [r.resSeq for r in res],
                  "resname": [AA3.get(r.name, "X") for r in res],
                  "mean_displacement_A": disp[:, range(len(ca))].mean(axis=0)}) \
        .to_csv(out + "_displacement_perres.csv", index=False)
    _write_json(out + "_cluster_meta.json",
                {"method": "greedy GROMOS (representative-based)",
                 "cutoff_A": cutoff_A, "frames": n, "n_clusters": len(reps)})
    log("        聚类：%d 簇（cutoff %.1f Å）" % (len(reps), cutoff_A))
    return {"n_clusters": len(reps), "rows": rows}


def run_ss_heatmap(ss_str, sub, out, residues_per_copy=0):
    """逐帧逐残基二级结构矩阵（CSV）。多拷贝时列名带链前缀。"""
    if ss_str is None:
        return
    norm = {" ": "C", "-": "C", "NA": "C"}
    res = [r for r in sub.topology.residues if r.is_protein]
    cols = []
    for i, r in enumerate(res):
        label = "%s%d" % (AA3.get(r.name, "X"), r.resSeq)
        if residues_per_copy and len(res) > residues_per_copy:
            label = "c%d:%s" % (i // residues_per_copy + 1, label)
        cols.append(label)
    rows = []
    for fr in ss_str:
        fr = [norm.get(c, c) for c in fr]
        rows.append(fr[:len(cols)] + [""] * max(0, len(cols) - len(fr)))
    pd.DataFrame(rows, columns=cols).to_csv(out + "_ss_heatmap.csv", index=False)


def run_electrostatics(sub, ca, out, tag, sasa_csv=None, log=print,
                       residues_per_copy=0):
    """形式电荷 + Debye-Hückel 屏蔽电势，映射到 SASA。全体帧平均。"""
    residues = [sub.topology.atom(i).residue for i in ca]
    resids = np.array([r.resSeq for r in residues])
    names = [r.name for r in residues]
    q = np.array([CHARGE.get(n, 0.0) for n in names], dtype=float)
    n_res = len(q)
    if n_res:
        if residues_per_copy and n_res > residues_per_copy:
            for k in range(n_res // residues_per_copy):
                q[k * residues_per_copy] += 1.0
                q[(k + 1) * residues_per_copy - 1] -= 1.0
        else:
            q[0] += 1.0        # 带电 N 端
            q[-1] -= 1.0       # 带电 C 端
    kappa = 0.126          # Å^-1 (1.26 nm^-1)
    eps = 78.54
    k_e = 332.0637         # kcal Å / mol / e^2
    n = sub.n_frames
    pot = np.zeros((n, len(ca)), dtype=float)
    for f in range(n):
        xyz = sub.xyz[f, ca, :] * 10.0
        d = np.linalg.norm(xyz[:, None, :] - xyz[None, :, :], axis=2)
        np.fill_diagonal(d, np.inf)
        with np.errstate(over="ignore", divide="ignore"):
            v = k_e * q[None, :] * np.exp(-kappa * d) / (eps * d)
        pot[f] = v.sum(axis=1)
    mean_pot = pot.mean(axis=0)
    sasa = None
    if sasa_csv and os.path.exists(sasa_csv):
        try:
            df = pd.read_csv(sasa_csv)
            sasa = df.mean(numeric_only=True)
        except Exception:
            sasa = None
    rows = []
    for i, (r, nm) in enumerate(zip(resids, names)):
        base = "%s%d" % (AA3.get(nm, "X"), r)
        chain = (i // residues_per_copy + 1
                 if residues_per_copy and n_res > residues_per_copy else 1)
        col = ("c%d:%s" % (chain, base)
               if residues_per_copy and n_res > residues_per_copy else base)
        rows.append({"chain": chain, "resid": int(r), "resname": AA3.get(nm, "X"),
                     "formal_charge": float(q[i]),
                     "potential_kcal_mol_e": float(mean_pot[i]),
                     "sasa_A2": float(sasa[col]) if sasa is not None and col in sasa else np.nan})
    df = pd.DataFrame(rows)
    df.to_csv(out + "_electrostatics_perres.csv", index=False)
    # 把电势写进 PDB 的 B-factor，生成 PyMOL 着色脚本
    pdb = out + "_electrostatics.pdb"
    pml = None
    try:
        sub[-1].save_pdb(pdb)
        pmap = {int(r): float(v) for r, v in zip(resids, mean_pot)}
        lines = []
        with open(pdb, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith(("ATOM", "HETATM")):
                    try:
                        rid = int(line[22:26])
                    except ValueError:
                        rid = -1
                    b = pmap.get(rid, 0.0)
                    line = line[:60] + "%6.2f" % b + line[66:]
                lines.append(line)
        with open(pdb, "w", encoding="utf-8") as f:
            f.writelines(lines)
        figd = _figdir(out)
        os.makedirs(figd, exist_ok=True)
        pml = os.path.join(figd, "%s_electrostatics.pml" % tag)
        with open(pml, "w", encoding="utf-8") as f:
            f.write("load %s\nspectrum b, blue_white_red, minimum=-5, maximum=5\n"
                    "show surface\nset transparency, 0.3\n" % pdb)
    except Exception as ex:
        log("        静电着色 PDB 生成失败（不影响 CSV）：%s" % ex)
    _write_json(out + "_electrostatics_meta.json",
                {"method": "Debye-Huckel formal-charge approximation",
                 "ionic_strength_M": 0.15, "kappa_per_nm": 1.26,
                 "dielectric": eps, "frames": n,
                 "note": "轻量近似，用于趋势；严格值请用 APBS"})
    log("        表面静电：%d 个残基，范围 %.2f–%.2f kcal/mol/e"
        % (len(df), mean_pot.min(), mean_pot.max()))
    return {"pml": pml, "pdb": pdb}


def run_force(sub, ca, dssp_pf, drop, stride, dt_ps, force_pn, out, log=print,
              residues_per_copy=0):
    """统计可解释的力诱导事件，并保留删失观察时间。

    事件必须持续 ≥1 ns 才计为发生。没有事件的轨迹不是“没有数据”，而是在
    total_ns 内删失（censored）的观察，必须进入生存分析。
    """
    import mdtraj as md

    ca = np.asarray(ca, dtype=int)
    n = len(sub)
    if n == 0:
        raise RuntimeError("力扫轨迹为空")
    t_ps = np.asarray(sub.time, dtype=float) if len(sub.time) else np.arange(n) * stride * dt_ps
    t_ns = t_ps / 1000.0
    total_ns = float(n * dt_ps * stride / 1000.0)
    win = max(1, int(round(1000.0 / (dt_ps * stride))))   # 1 ns 的帧数

    # 端到端距离（只用于几何事件，不代表“压力”）
    # 多拷贝时取每条链内部 N 端–C 端的平均，不能跨链首尾相连。
    if residues_per_copy and len(ca) > residues_per_copy:
        ds = []
        for k in range(len(ca) // residues_per_copy):
            i0 = int(ca[k * residues_per_copy])
            i1 = int(ca[(k + 1) * residues_per_copy - 1])
            ds.append(np.linalg.norm(sub.xyz[:, i0, :] - sub.xyz[:, i1, :],
                                     axis=1) * 10.0)
        d = np.mean(ds, axis=0)
    else:
        i0, i1 = int(ca[0]), int(ca[-1])
        d = np.linalg.norm(sub.xyz[:, i0, :] - sub.xyz[:, i1, :], axis=1) * 10.0
    init = float(np.median(d[:max(3, n // 10)]))
    dist_thr = 1.5 * init

    # 回转半径
    rg = md.compute_rg(sub) * 10.0
    rg0 = float(np.median(rg[:max(3, n // 10)]))
    rg_low, rg_high = 0.7 * rg0, 1.3 * rg0

    # DSSP：即使界面没勾选“二级结构”，力扫描也必须统计 β，否则无法回答用户问题。
    if dssp_pf is None:
        ss_str = md.compute_dssp(sub, simplified=False)
        norm = {" ": "C", "-": "C", "NA": "C"}
        cats = ["H", "G", "I", "E", "B", "T", "S", "C"]
        rows = []
        for fr in ss_str:
            fr = [norm.get(c, c) for c in fr]
            k = max(len(fr), 1)
            rows.append({c: 100.0 * fr.count(c) / k for c in cats})
        dssp_pf = pd.DataFrame(rows)
    cols_h = [c for c in ("H", "G", "I") if c in dssp_pf]
    cols_b = [c for c in ("E", "B") if c in dssp_pf]
    helix = dssp_pf[cols_h].sum(axis=1).to_numpy(dtype=float) if cols_h else np.zeros(n)
    beta = dssp_pf[cols_b].sum(axis=1).to_numpy(dtype=float) if cols_b else np.zeros(n)
    h0 = float(np.median(helix[:max(3, n // 10)]))
    b0 = float(np.median(beta[:max(3, n // 10)]))

    # 天然接触：非局部 Cα 对在初始 10% 帧中 ≥80% 时间 <8 Å。
    # 这里明确是 Cα 接触代理，不冒充重原子接触或结合自由能。
    init_n = max(3, n // 10)
    dmat = np.linalg.norm(sub.xyz[:, ca, None, :] - sub.xyz[:, None, ca, :], axis=-1) * 10.0
    pairs = [(i, j) for i in range(len(ca)) for j in range(i + 3, len(ca))
             if not (residues_per_copy
                     and len(ca) > residues_per_copy
                     and i // residues_per_copy != j // residues_per_copy)]
    if pairs:
        occ = np.asarray([[dmat[k, i, j] < 8.0 for i, j in pairs]
                          for k in range(init_n)], dtype=float).mean(axis=0)
        native_pairs = [p for p, o in zip(pairs, occ) if o >= 0.8]
    else:
        native_pairs = []
    if native_pairs:
        native_frac = np.asarray([[dmat[k, i, j] < 8.0 for i, j in native_pairs]
                                  for k in range(n)], dtype=float).mean(axis=1)
    else:
        native_frac = np.full(n, np.nan)
    native0 = float(np.nanmedian(native_frac[:init_n])) if native_pairs else None

    def flags_for(kind):
        if kind == "end_to_end_1.5x":
            return d > dist_thr
        if kind == "rg_change":
            return (rg < rg_low) | (rg > rg_high)
        if kind == "helix_loss":
            return (helix < 0.5 * h0) if h0 >= 10.0 else np.zeros(n, bool)
        if kind == "beta_gain":
            thr = max(10.0, b0 + 10.0)
            return (beta >= thr) if b0 < 10.0 else np.zeros(n, bool)
        if kind == "beta_loss":
            thr = 0.5 * b0
            return (beta <= thr) if b0 >= 10.0 else np.zeros(n, bool)
        if kind == "native_contact_loss":
            if not native_pairs or native0 is None or not np.isfinite(native0):
                return np.zeros(n, bool)
            return native_frac < 0.5 * native0
        return np.zeros(n, bool)

    def intervals(flags):
        out_iv = []
        run = 0
        start = None
        for i, x in enumerate(flags):
            if x:
                if run == 0:
                    start = i
                run += 1
                continue
            if run >= win:
                out_iv.append((start, i, run))
            run = 0
            start = None
        if run >= win:
            out_iv.append((start, n, run))
        return out_iv

    specs = [
        ("end_to_end_1.5x", dist_thr, init, "A"),
        ("rg_change", 0.3, rg0, "A"),
        ("helix_loss", 0.5 * h0 if h0 >= 10.0 else None, h0, "%"),
        ("beta_gain", max(10.0, b0 + 10.0) if b0 < 10.0 else None, b0, "%"),
        ("beta_loss", 0.5 * b0 if b0 >= 10.0 else None, b0, "%"),
        ("native_contact_loss", 0.5 * native0 if native0 is not None else None,
         native0, "fraction"),
    ]
    all_events = []
    event_types = {}
    flags_dict = {}
    for kind, threshold, initial, unit in specs:
        flags = flags_for(kind)
        flags_dict[kind] = flags
        evs = []
        for a, b, _runlen in intervals(flags):
            evs.append({
                "event_type": kind,
                "event": kind,       # 兼容旧阅读代码
                "start_ns": float(t_ns[a]),
                "end_ns": float(t_ns[b] if b < n else total_ns),
                "duration_ns": float((t_ns[b] if b < n else total_ns) - t_ns[a]),
                "sustained": True,
                "censored": False,
                "threshold": (float(threshold) if threshold is not None else None),
                "initial": (float(initial) if initial is not None else None),
                "unit": unit,
            })
        first = evs[0] if evs else None
        event_types[kind] = {
            "event_type": kind,
            "threshold": (float(threshold) if threshold is not None else None),
            "initial": (float(initial) if initial is not None else None),
            "unit": unit,
            "events": evs,
            "n_events": len(evs),
            "censored": not bool(evs),
            "total_ns": total_ns,
            "time_to_first_event_ns": first["start_ns"] if first else None,
            "survival_observation": {
                "duration_ns": total_ns,
                "event": bool(evs),
                "event_time_ns": first["start_ns"] if first else None,
                "censored": not bool(evs),
            },
        }
        all_events.extend(evs)

    df = pd.DataFrame({
        "time_ps": t_ps,
        "end_to_end_A": d,
        "rg_A": rg,
        "helix_pct": helix,
        "beta_pct": beta,
        "native_contact_fraction": native_frac,
    })
    for kind, flags in flags_dict.items():
        df[kind] = flags
    df.to_csv(out + "_force_events.csv", index=False)

    meta = {
        "schema": 2,
        "force_pN": float(force_pn), "frames": int(n), "total_ns": total_ns,
        "sustain_ns": 1.0,
        "end_to_end_initial_A": init, "end_to_end_threshold_A": dist_thr,
        "rg_initial_A": rg0, "rg_low_A": rg_low, "rg_high_A": rg_high,
        "helix_initial_pct": h0, "beta_initial_pct": b0,
        "native_contact_initial_fraction": native0,
        "native_contact_n_pairs": len(native_pairs),
        "native_contact_note": "非局部 Cα 对 <8 Å，初始 10% 帧中 ≥80% 占有率；仅作接触代理",
        "event_types": event_types,
        "events": all_events,
        "n_events": len(all_events),
        "rate_per_ns": len(all_events) / total_ns if total_ns > 0 else None,
        "censored": len(all_events) == 0,
    }
    _write_json(out + "_force_metrics.json", meta)
    log("        力 %.4g pN：%d 个持续事件 / %.1f ns；β 初始 %.2f%%；事件类型 %s" % (
        force_pn, len(all_events), total_ns, b0,
        ", ".join("%s=%d" % (k, v["n_events"]) for k, v in event_types.items())))
    return meta

def run_apbs(sub, ca, out, tag, n_frames=3, cluster_csv=None, log=print):
    """APBS 代表帧严格静电。工具不可用时写 status，绝不静默替代。"""
    import subprocess
    hide = {"creationflags": 0x08000000} if os.name == "nt" else {}
    import tempfile
    status = {"available": False, "ran": False, "frames": 0,
              "reason": "", "outputs": []}
    pdb2pqr = _find_tool("pdb2pqr", "pdb2pqr30")
    apbs = _find_tool("apbs")
    if not pdb2pqr or not apbs:
        status["reason"] = ("未找到 %s；轻量 Debye-Hückel 结果可用，"
                            "APBS 严格计算未运行" %
                            ("pdb2pqr" if not pdb2pqr else "apbs"))
        _write_json(out + "_apbs_status.json", status)
        log("        APBS 未运行：%s" % status["reason"])
        return status
    if n_frames <= 0:
        status["reason"] = "界面把 APBS 代表帧数设为 0"
        _write_json(out + "_apbs_status.json", status)
        return status
    picks = [0, len(sub) - 1]
    if cluster_csv and os.path.exists(cluster_csv):
        try:
            cs = pd.read_csv(cluster_csv)
            if len(cs):
                picks.append(int(cs.sort_values("size", ascending=False).iloc[0]["medoid_frame"]))
        except Exception:
            pass
    picks = list(dict.fromkeys([p for p in picks if 0 <= p < len(sub)]))[:max(1, n_frames)]
    status["available"] = True
    tmp = tempfile.mkdtemp(prefix="apbs_%s_" % tag)
    rows = []
    try:
        for k, fr in enumerate(picks):
            pdb = os.path.join(tmp, "frame%d.pdb" % k)
            sub[int(fr)].save_pdb(pdb)
            pqr = os.path.join(tmp, "frame%d.pqr" % k)
            inp = os.path.join(tmp, "frame%d.in" % k)
            # APBS 的 "write pot dx <prefix>" 会自行追加 .dx；这里传不带扩展名的
            # 前缀，避免产出 .dx.dx 导致后面 os.path.exists(dx) 误判失败。
            dx_base = os.path.join(os.path.dirname(out),
                                   "%s_apbs_frame%d" % (tag, k + 1))
            dx = dx_base + ".dx"
            p = subprocess.run([pdb2pqr, "--ff=AMBER", "--with-ph=7.0",
                                "--apbs-input", inp, pdb, pqr],
                               capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=300,
                               **hide)
            if p.returncode != 0 or not os.path.exists(pqr):
                raise RuntimeError("pdb2pqr 失败：%s" % (p.stderr or p.stdout)[-500:])
            # 用实际 PQR 范围生成 APBS 输入
            xyz = []
            with open(pqr, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith(("ATOM", "HETATM")):
                        try:
                            xyz.append([float(line[30:38]), float(line[38:46]), float(line[46:54])])
                        except ValueError:
                            pass
            if not xyz:
                raise RuntimeError("PQR 没有原子坐标")
            xyz = np.array(xyz)
            c = xyz.mean(axis=0)
            span = np.maximum(xyz.max(axis=0) - xyz.min(axis=0) + 20.0, 30.0)
            glen = " ".join("%.3f" % v for v in span)
            cent = " ".join("%.3f" % v for v in c)
            with open(inp + ".apbs", "w", encoding="utf-8") as f:
                f.write("""read
    mol pqr %s
end
elec
    mg-auto
    dime 129 129 129
    cglen %s
    fglen %s
    cgcent %s
    fgcent %s
    mol 1
    lpbe
    bcfl sdh
    pdie 2.0
    sdie 78.54
    srfm smol
    chgm spl2
    sdens 10.0
    srad 1.4
    swin 0.3
    temp 298.15
    calcenergy total
    calcforce no
    ion charge 1 conc 0.15 radius 2.0
    ion charge -1 conc 0.15 radius 2.0
    write pot dx %s
end
quit
""" % (pqr, glen, glen, cent, cent, dx_base))
            p = subprocess.run([apbs, inp + ".apbs"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=600, **hide)
            if p.returncode != 0 or not os.path.exists(dx):
                raise RuntimeError("apbs 失败：%s" % (p.stderr or p.stdout)[-600:])
            status["outputs"].append(dx)
            status["frames"] += 1
    except Exception as ex:
        status["reason"] = str(ex)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    status["ran"] = status["frames"] > 0
    _write_json(out + "_apbs_status.json", status)
    if status["ran"]:
        log("        APBS：%d 帧完成" % status["frames"])
    else:
        log("        APBS 未完成：%s" % status["reason"])
    return status
