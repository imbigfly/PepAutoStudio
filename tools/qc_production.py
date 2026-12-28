# -*- coding: utf-8 -*-
"""生产段 QC：从 .edr 读温度/压强/密度/势能，从 RMSD 判断收敛。

输出：
  05_analysis/data/qc_production.json
  05_analysis/data/qc_production.csv
  05_analysis/data/replicate_statistics.json

缺 .edr、缺 gmx、旧批次没有对应文件时，逐项记录 ``error``，不伪造曲线。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gmxpick       # noqa: E402
import mdlayout      # noqa: E402
import stats_qc      # noqa: E402
from qc_balance import parse_energy_menu  # noqa: E402
from mdplatform import hidden_subprocess_kwargs  # noqa: E402


def _env(root: str) -> dict:
    e = dict(os.environ)
    from mdplatform import mamba_prefix
    e["MAMBA_ROOT_PREFIX"] = mamba_prefix(root)
    return gmxpick.env_with_gmx(root, e)


def _gmx(root: str, args, stdin: str, timeout=180):
    cmd = [gmxpick.gmx_bin(root)] + list(args)
    p = subprocess.run(cmd, input=stdin, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=_env(root),
                       timeout=timeout, **hidden_subprocess_kwargs())
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _read_xvg(path: str) -> pd.DataFrame:
    rows, legends = [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                if s.startswith('@ s') and 'legend' in s:
                    legends.append(s.split('"')[1] if '"' in s else s)
                    continue
                if s.startswith(("#", "@")):
                    continue
                vals = []
                for tok in s.split():
                    try:
                        vals.append(float(tok))
                    except ValueError:
                        vals = []
                        break
                if len(vals) >= 2:
                    rows.append(vals)
    except OSError:
        return pd.DataFrame()
    if not rows:
        return pd.DataFrame()
    ncol = min(len(r) for r in rows)
    arr = np.asarray([r[:ncol] for r in rows], dtype=float)
    names = ["time_ps"] + [legends[i] if i < len(legends) else "col%d" % (i + 1)
                           for i in range(ncol - 1)]
    return pd.DataFrame(arr, columns=names)


def extract_edr(root: str, edr: str) -> Dict:
    if not edr or not os.path.exists(edr):
        return {"ok": False, "error": "缺少生产段 .edr 文件"}
    terms = [("Temperature", "temperature_K"), ("Pressure", "pressure_bar"),
             ("Density", "density_kg_m3"), ("Potential", "potential_kJ_mol")]
    with tempfile.TemporaryDirectory(prefix="itim2_qcprod_") as td:
        probe = os.path.join(td, "probe.xvg")
        rc, out = _gmx(root, ["energy", "-f", edr, "-o", probe], "\n")
        menu = parse_energy_menu(out)
        if not menu:
            return {"ok": False, "error": "gmx energy 未返回可解析的菜单",
                    "raw_tail": out[-500:]}
        picked, keys = [], []
        for term, key in terms:
            hit = [v for k, v in menu.items() if k.lower().startswith(term.lower())]
            if hit:
                picked.append(hit[0])
                keys.append(key)
        if not picked:
            return {"ok": False, "error": "菜单中找不到 Temperature/Pressure/Density/Potential"}
        outxvg = os.path.join(td, "series.xvg")
        stdin = "\n".join(str(x) for x in picked) + "\n0\n"
        rc, out = _gmx(root, ["energy", "-f", edr, "-o", outxvg], stdin)
        df = _read_xvg(outxvg)
        if df.empty:
            # GROMACS 在 -o 不带扩展名时会自动补 .xvg，兼容两种路径
            df = _read_xvg(outxvg + ".xvg")
        if df.empty:
            return {"ok": False, "error": "gmx energy 没有产出可用时间序列",
                    "raw_tail": out[-500:]}
    cols = [c for c in df.columns if c != "time_ps"]
    result = {"ok": True, "edr": edr, "n_samples": int(len(df)), "series": {}}
    key_to_term = {key: term for term, key in terms}
    for i, key in enumerate(keys):
        term = key_to_term.get(key, "")
        col = next((c for c in cols if str(c).lower().startswith(term.lower())), None)
        if col is None:
            col = next((c for c in cols if str(c).lower().startswith(
                {"temperature_K": "temp", "pressure_bar": "pres",
                 "density_kg_m3": "dens", "potential_kJ_mol": "pot"}.get(key, key.lower()))), None)
        if col is None and i < len(cols):
            col = cols[i]
        if col is None:
            continue
        x = df[col].to_numpy(dtype=float)
        dt_ps = float(np.median(np.diff(df["time_ps"].to_numpy(dtype=float)))) if len(df) > 1 else 1.0
        clean = stats_qc._finite(x)
        result["series"][key] = {
            "mean": float(clean.mean()) if len(clean) else None,
            "sd": float(clean.std(ddof=1)) if len(clean) > 1 else None,
            "min": float(clean.min()) if len(clean) else None,
            "max": float(clean.max()) if len(clean) else None,
            "drift": stats_qc.linear_drift(x, dt_ps),
            "autocorrelation": stats_qc.autocorrelation_stats(x, dt_ps),
            "block_average": stats_qc.block_average(x),
        }
    return result


def _rmsd_convergence(root: str, tag: str) -> Dict:
    p = os.path.join(root, "05_analysis", "data", tag + "_rmsd.csv")
    try:
        df = pd.read_csv(p)
        x = stats_qc._finite(df["rmsd_A"].to_numpy(dtype=float))
    except Exception as ex:
        return {"available": False, "converged": None, "reason": "RMSD 表不可用：%s" % ex}
    n = len(x)
    if n < 10:
        return {"available": False, "converged": None, "reason": "RMSD 帧数不足 10"}
    k = max(2, n // 5)
    first, last = x[-2 * k:-k], x[-k:]
    delta = float(abs(last.mean() - first.mean()))
    sd = float(np.std(x, ddof=1)) if n > 1 else 0.0
    converged = bool(delta <= max(0.5, 0.5 * sd))
    return {"available": True, "converged": converged,
            "last20_minus_previous20_A": float(last.mean() - first.mean()),
            "abs_delta_A": delta, "rmsd_sd_A": sd,
            "note": ("末 20% 与前一 20% 的均值差 ≤ max(0.5 Å, 0.5×SD)" if converged
                     else "末段仍在漂移；不能仅凭这一段断言平衡")}


def _condition_for_slug(meta: Dict, slug: str) -> Dict:
    for c in meta.get("conditions") or []:
        if c.get("slug") == slug:
            return c
    return {}


def _atomic_write_json(path: str, obj):
    d = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(d, ".%s.tmp.%d" % (os.path.basename(path), os.getpid()))
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _atomic_write_csv(path: str, df):
    d = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(d, ".%s.tmp.%d" % (os.path.basename(path), os.getpid()))
    try:
        df.to_csv(tmp, index=False)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


QC_CSV_COLUMNS = [
    "tag", "rep", "slug", "energy_ok", "n_samples",
    "temperature_mean_K", "temperature_sd_K",
    "pressure_mean_bar", "pressure_sd_bar",
    "density_mean_kg_m3", "density_sd_kg_m3",
    "temperature_drift_per_ns", "rmsd_converged", "error",
]


def _purge_old_outputs(data: str, log=print):
    """QC 开始前让旧输出失效：任何中途失败都不能留下可被报告误用的旧 QC。"""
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
        log("[qc_production] 已清除旧 QC 输出：%s" % "、".join(removed))


def run(root: str, log=print) -> Dict:
    root = os.path.realpath(root)
    data = os.path.join(root, "05_analysis", "data")
    os.makedirs(data, exist_ok=True)
    _purge_old_outputs(data, log=log)
    try:
        with open(os.path.join(root, "04_md", "run_meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        meta = {}
    runs = mdlayout.iter_runs(os.path.join(root, "04_md"))
    rows = []
    per_run = []
    for r in runs:
        tag = mdlayout.tag_of(r)
        edr = r["prefix"] + ".edr"
        item = {"tag": tag, "rep": r["rep"], "slug": r["slug"],
                "condition": _condition_for_slug(meta, r["slug"]),
                "edr": edr, "energy": extract_edr(root, edr),
                "rmsd_convergence": _rmsd_convergence(root, tag)}
        per_run.append(item)
        e = item["energy"]
        t = (e.get("series") or {}).get("temperature_K") or {}
        p = (e.get("series") or {}).get("pressure_bar") or {}
        d = (e.get("series") or {}).get("density_kg_m3") or {}
        rows.append({
            "tag": tag, "rep": r["rep"], "slug": r["slug"],
            "energy_ok": bool(e.get("ok")), "n_samples": e.get("n_samples"),
            "temperature_mean_K": t.get("mean"), "temperature_sd_K": t.get("sd"),
            "pressure_mean_bar": p.get("mean"), "pressure_sd_bar": p.get("sd"),
            "density_mean_kg_m3": d.get("mean"), "density_sd_kg_m3": d.get("sd"),
            "temperature_drift_per_ns": (t.get("drift") or {}).get("slope_per_ns"),
            "rmsd_converged": item["rmsd_convergence"].get("converged"),
            "error": "" if e.get("ok") else e.get("error", ""),
        })
    df = pd.DataFrame(rows, columns=QC_CSV_COLUMNS)
    _atomic_write_csv(os.path.join(data, "qc_production.csv"), df)
    rep_stats = stats_qc.build_replicate_statistics(data, meta)
    if not isinstance(rep_stats, dict):
        rep_stats = {}
    rep_stats = dict(rep_stats)
    rep_stats.update({
        "schema": 2,
        "root": root,
        "generated_at": time.time(),
        "generated_at_text": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tags": [x["tag"] for x in per_run],
    })
    _atomic_write_json(os.path.join(data, "replicate_statistics.json"), rep_stats)
    out = {"schema": 2, "root": root, "n_runs": len(per_run),
           "n_energy_ok": sum(1 for x in per_run if x["energy"].get("ok")),
           "generated_at": time.time(),
           "generated_at_text": time.strftime("%Y-%m-%d %H:%M:%S"),
           "run_meta_replicas": meta.get("replicas"),
           "tags": [x["tag"] for x in per_run],
           "runs": per_run, "replicate_statistics": rep_stats,
           "complete": True,
           "limitations": [
               "温度/压强/密度的自相关时间与有效样本量按每个 .edr 单独估计。",
               "RMSD 收敛判据是经验阈值，不替代自由能/构象空间收敛检验。",
               "只有 2 条重复时只报均值和离散度，不计算 95% CI。",
           ]}
    p = os.path.join(data, "qc_production.json")
    _atomic_write_json(p, out)
    log("[qc_production] %d 条轨迹，%d 条成功读取 .edr -> %s"
        % (len(per_run), out["n_energy_ok"], p))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    a = ap.parse_args()
    try:
        run(a.root)
    except Exception as ex:
        print("[qc_production] 失败：%s" % ex, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
