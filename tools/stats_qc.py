# -*- coding: utf-8 -*-
"""时间序列统计与跨重复汇总。

关键原则：
  * 1–2 条重复只报个体值/均值±范围，不伪造 95% CI 或 p 值；
  * ≥3 条重复才用 t 分布给均值 CI；
  * 时间序列同时报自相关时间、有效样本量和 block averaging，避免把
    “相关帧”当成独立样本。
"""
import json
import math
import os
from typing import Dict, List, Optional

import numpy as np


def _finite(x) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    return a[np.isfinite(a)]


def autocorrelation_time(series, max_lag_fraction: float = 0.5) -> float:
    """Initial-positive-sequence 估计积分自相关时间（单位：样本间隔）。"""
    x = _finite(series)
    n = len(x)
    if n < 8:
        return float("nan")
    x = x - x.mean()
    var = float(np.dot(x, x)) / n
    if var <= 0:
        return 0.0
    max_lag = max(1, int(n * max_lag_fraction))
    rho_sum = 0.0
    prev = 1.0
    for lag in range(1, max_lag):
        r = float(np.dot(x[:-lag], x[lag:])) / ((n - lag) * var)
        if not np.isfinite(r) or r <= 0:
            break
        pair = r + prev
        if pair <= 0:
            break
        rho_sum += pair
        prev = r
    return max(0.5, 0.5 + rho_sum)


def autocorrelation_stats(series, dt_ps: float = 1.0) -> Dict[str, float]:
    x = _finite(series)
    n = len(x)
    tau = autocorrelation_time(x)
    ess = float(n / (2.0 * tau)) if tau and np.isfinite(tau) and tau > 0 else float(n)
    return {"n": int(n), "tau_frames": float(tau) if np.isfinite(tau) else None,
            "tau_ps": float(tau * dt_ps) if np.isfinite(tau) else None,
            "effective_sample_size": float(min(ess, n))}


def block_average(series, n_blocks: int = 10) -> Dict[str, float]:
    x = _finite(series)
    n = len(x)
    if n < 4:
        return {"n_blocks": 0, "block_sem": None, "naive_sem": None, "sem_inflation": None}
    nb = max(2, min(int(n_blocks), n // 2))
    chunks = np.array_split(x, nb)
    means = np.array([c.mean() for c in chunks if len(c)])
    naive = float(np.std(x, ddof=1) / math.sqrt(n)) if n > 1 else float("nan")
    block_sem = float(np.std(means, ddof=1) / math.sqrt(len(means))) if len(means) > 1 else float("nan")
    infl = block_sem / naive if naive and np.isfinite(naive) else None
    return {"n_blocks": int(len(means)), "block_sem": block_sem,
            "naive_sem": naive, "sem_inflation": infl}


def linear_drift(series, dt_ps: float = 1.0) -> Dict[str, Optional[float]]:
    x = _finite(series)
    if len(x) < 3:
        return {"slope_per_ns": None, "relative_drift_pct": None}
    t_ns = np.arange(len(x), dtype=float) * dt_ps / 1000.0
    slope = float(np.polyfit(t_ns, x, 1)[0])
    mean = float(np.mean(x))
    total = slope * (t_ns[-1] - t_ns[0]) if len(t_ns) else 0.0
    rel = 100.0 * total / mean if mean else None
    return {"slope_per_ns": slope, "relative_drift_pct": rel}


def summarize_values(values) -> Dict[str, object]:
    x = _finite(values)
    n = len(x)
    out = {"n": int(n), "mean": float(x.mean()) if n else None,
           "sd": float(x.std(ddof=1)) if n > 1 else None,
           "min": float(x.min()) if n else None, "max": float(x.max()) if n else None,
           "values": [float(v) for v in x]}
    if n >= 2:
        out["sem"] = float(x.std(ddof=1) / math.sqrt(n))
        out["range"] = float(x.max() - x.min())
    else:
        out["sem"] = None
        out["range"] = None
    if n >= 3:
        try:
            from scipy import stats
            half = float(stats.t.ppf(0.975, n - 1) * x.std(ddof=1) / math.sqrt(n))
            out["ci95"] = [float(x.mean() - half), float(x.mean() + half)]
            out["ci95_half_width"] = half
            out["inference"] = "t-distribution 95% CI"
        except Exception:
            out["ci95"] = None
            out["inference"] = "scipy 不可用"
    else:
        out["ci95"] = None
        out["inference"] = ("仅 1 条重复，不作统计推断" if n == 1
                            else "只有 2 条重复，只报均值±SD/范围，不作 95% CI")
    return out


def _read_csv(path):
    try:
        import pandas as pd
        return pd.read_csv(path)
    except Exception:
        return None


def _series_mean(path: str, column_candidates: List[str]):
    df = _read_csv(path)
    if df is None or not len(df):
        return None
    for c in column_candidates:
        if c in df.columns:
            x = _finite(df[c].to_numpy(dtype=float))
            return float(x.mean()) if len(x) else None
    return None


def tag_metrics(data_dir: str, tag: str) -> Dict[str, Optional[float]]:
    m = {}
    m["y702_sasa_A2"] = _series_mean(
        os.path.join(data_dir, tag + "_sasa_perres.csv"),
        ["Y702_mean", "Y702"])
    m["rmsd_A"] = _series_mean(os.path.join(data_dir, tag + "_rmsd.csv"), ["rmsd_A"])
    m["rg_A"] = _series_mean(os.path.join(data_dir, tag + "_rg.csv"), ["rg_A"])
    df = _read_csv(os.path.join(data_dir, tag + "_dssp_summary.csv"))
    if df is not None and len(df):
        row = df.iloc[0].to_dict()
        get = lambda k: float(row.get(k, 0.0) or 0.0)
        m["helix_pct"] = get("H") + get("G") + get("I")
        m["beta_pct"] = get("E") + get("B")
        m["coil_pct"] = get("T") + get("S") + get("C")
    else:
        m["helix_pct"] = m["beta_pct"] = m["coil_pct"] = None
    return m


def build_replicate_statistics(data_dir: str, run_meta: Dict) -> Dict:
    """按条件汇总重复；不把不同条件混在一起。"""
    import glob
    import re
    conds = {c.get("slug"): c for c in (run_meta.get("conditions") or [])}
    by_slug: Dict[str, List[Dict]] = {}
    has_temperature = False
    remd_on = bool((run_meta.get("remd") or {}).get("enabled"))
    for p in glob.glob(os.path.join(data_dir, "rep*_dssp_summary.csv")):
        tag = os.path.basename(p)[:-len("_dssp_summary.csv")]
        mt = re.match(r"^rep(\d+)_(.+)$", tag)
        if not mt:
            continue
        rep, raw_slug = int(mt.group(1)), mt.group(2)
        temp = None
        slug = raw_slug
        mt_temp = re.search(r"_T(\d+p?\d*)$", raw_slug)
        if mt_temp:
            slug = raw_slug[:mt_temp.start()]
            try:
                temp = float(mt_temp.group(1).replace("p", "."))
            except ValueError:
                temp = None
        if slug not in conds:
            continue
        # REMD 批次只统计温度副本；旧的非 REMD 分析不混进来。
        if remd_on and temp is None:
            continue
        group_key = raw_slug if temp is not None else slug
        met = tag_metrics(data_dir, tag)
        met.update({"tag": tag, "rep": rep, "slug": slug,
                    "temperature_K": temp})
        by_slug.setdefault(group_key, []).append(met)
        if temp is not None:
            has_temperature = True
    out = {"schema": 1, "conditions": {}, "n_conditions": len(by_slug)}
    if has_temperature:
        out["remd_note"] = ("温度副本不是独立重复；下表按温度分别汇总，"
                            "不跨温度计算 95% CI / p 值。")
    for slug_key, rows in sorted(by_slug.items()):
        rows.sort(key=lambda r: r["rep"])
        cond = conds.get(rows[0].get("slug")) or {}
        temp = rows[0].get("temperature_K")
        label = cond.get("tag") or rows[0].get("slug") or slug_key
        if temp is not None:
            label = "%s @ %g K" % (label, temp)
        item = {"tag": label, "display": cond.get("display") or "",
                "n_reps": len(rows), "replicates": rows,
                "temperature_K": temp, "metrics": {}}
        for key in ("y702_sasa_A2", "rmsd_A", "rg_A", "helix_pct", "beta_pct", "coil_pct"):
            vals = [r.get(key) for r in rows if r.get(key) is not None]
            item["metrics"][key] = summarize_values(vals)
        out["conditions"][slug_key] = item
    # 与 0 pN / 常压基准的差值；只有双方均 ≥3 重复时才给 CI
    # REMD 温度之间不是独立条件，不做跨温度差值。
    if out["conditions"] and not has_temperature:
        def _baseline_rank(slug):
            c = conds.get(slug) or {}
            kind = str(c.get("kind") or "hydrostatic")
            if kind == "constant_force" and abs(float(c.get("force_pN") or 0.0)) < 1e-12:
                return (0, slug)
            if kind == "hydrostatic" and abs(float(c.get("ref_p") or 0.0) - 1.0) < 1e-12:
                return (1, slug)
            return (2, slug)
        base = sorted(out["conditions"], key=_baseline_rank)[0]
        base_m = out["conditions"][base]["metrics"]
        deltas = {}
        for slug, item in out["conditions"].items():
            if slug == base:
                continue
            d = {}
            for key in ("y702_sasa_A2", "beta_pct"):
                a, b = base_m[key].get("values") or [], item["metrics"][key].get("values") or []
                if a and b:
                    d[key] = {"baseline_mean": float(np.mean(a)), "condition_mean": float(np.mean(b)),
                              "difference": float(np.mean(b) - np.mean(a)),
                              "inference": ("可用" if len(a) >= 3 and len(b) >= 3
                                            else "重复数不足 3，只报差值，不作推断")}
            deltas[slug] = d
        out["deltas_vs_baseline"] = {"baseline_slug": base, "comparisons": deltas}
    return out


def write_replicate_statistics(data_dir: str, run_meta: Dict) -> str:
    out = build_replicate_statistics(data_dir, run_meta)
    p = os.path.join(data_dir, "replicate_statistics.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return p
