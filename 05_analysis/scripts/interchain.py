# -*- coding: utf-8 -*-
"""多拷贝体系的链间接触分析。

判据：两条链的任意 Cα–Cα 距离 < cutoff（默认 0.8 nm）即视为接触。
这是“链间是否靠近”的快速代理，不等同于氢键/β-片层；报告里会写清判据。
"""
import numpy as np
import pandas as pd
import mdtraj as md


def _components(n, edges):
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j in edges:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri
    sizes = {}
    for i in range(n):
        r = find(i)
        sizes[r] = sizes.get(r, 0) + 1
    return max(sizes.values()) if sizes else 0


def run_interchain(sub, ca_chains, out, cutoff_nm=0.8):
    """写 <out>_interchain_contacts.csv 与 <out>_interchain_summary.csv。"""
    n_chains = len(ca_chains)
    if n_chains < 2:
        return {}
    pairs = []
    pair_chain = []
    for i in range(n_chains):
        for j in range(i + 1, n_chains):
            for a in ca_chains[i]:
                for b in ca_chains[j]:
                    pairs.append((a, b))
                    pair_chain.append((i, j))
    if not pairs:
        return {}
    d = md.compute_distances(sub, pairs, periodic=True)  # nm, frames × pairs
    pair_chain = np.array(pair_chain)
    rows = []
    for f in range(d.shape[0]):
        vals = d[f]
        min_d = np.full((n_chains, n_chains), np.inf)
        edges = []
        for (i, j) in {(int(a), int(b)) for a, b in pair_chain}:
            m = pair_chain[:, 0] == i
            m &= pair_chain[:, 1] == j
            if not m.any():
                continue
            v = float(vals[m].min())
            min_d[i, j] = min_d[j, i] = v
            if v < cutoff_nm:
                edges.append((i, j))
        n_contact = len(edges)
        touching = set()
        for i, j in edges:
            touching.add(i)
            touching.add(j)
        finite = min_d[np.isfinite(min_d)]
        rows.append({
            "time_ps": float(sub.time[f]),
            "n_contacts": n_contact,
            "n_contacting_chains": len(touching),
            "largest_cluster": _components(n_chains, edges),
            "min_chain_distance_nm": (float(finite.min())
                                      if len(finite) else float("nan")),
        })
    df = pd.DataFrame(rows)
    df.to_csv(out + "_interchain_contacts.csv", index=False)
    summary = pd.DataFrame([{
        "metric": "n_contacts",
        "mean": df["n_contacts"].mean(),
        "std": df["n_contacts"].std(),
        "min": df["n_contacts"].min(),
        "max": df["n_contacts"].max(),
    }, {
        "metric": "n_contacting_chains",
        "mean": df["n_contacting_chains"].mean(),
        "std": df["n_contacting_chains"].std(),
        "min": df["n_contacting_chains"].min(),
        "max": df["n_contacting_chains"].max(),
    }, {
        "metric": "largest_cluster",
        "mean": df["largest_cluster"].mean(),
        "std": df["largest_cluster"].std(),
        "min": df["largest_cluster"].min(),
        "max": df["largest_cluster"].max(),
    }]).round(3)
    summary["cutoff_nm"] = cutoff_nm
    summary["note"] = "Cα–Cα < cutoff 视为链间接触；不是氢键或 β-片层判据"
    summary.to_csv(out + "_interchain_summary.csv", index=False)
    return {"frames": int(len(df)), "cutoff_nm": cutoff_nm,
            "mean_contacts": float(df["n_contacts"].mean()),
            "max_contacts": int(df["n_contacts"].max()),
            "max_cluster": int(df["largest_cluster"].max())}
