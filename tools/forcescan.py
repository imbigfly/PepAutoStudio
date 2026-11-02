# -*- coding: utf-8 -*-
"""力扫描汇总、生存分析与 Bell/DHS 拟合。

输入：05_analysis/data/rep*_<slug>_force_metrics.json
输出：force_scan_summary.csv / force_scan_rates.csv / force_scan_survival.csv /
      force_scan_bell.json / force_scan_decision.md

原则：
  * 事件必须带类型、起止时间和是否删失；没有事件的轨迹保留总观察时间；
  * 不同事件类型分别做速率与生存分析，不能混成一个“总事件数”；
  * 少于 5 次事件只报速率上限；Bell 参数 CI 至少需要 3 个有效力档；
  * DHS 参数更多，至少 4 个有效力档才尝试拟合，否则明确 skipped；
  * 200–2000 pN 是加速实验，不是生理压力。
"""
import argparse
import glob
import json
import math
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
KT_PN_NM = 4.114                  # kT at 298 K, pN·nm
KT_KJ_MOL = 2.478                 # kT at 298 K, kJ/mol


def load_meta(root):
    try:
        with open(os.path.join(root, "04_md", "run_meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def collect(root):
    """把每条轨迹的每个事件类型展开成一行；旧 metrics 作为 legacy_transition。"""
    meta = load_meta(root)
    rows = []
    for c in meta.get("conditions") or []:
        if str(c.get("kind")) != "constant_force":
            continue
        slug, force = c.get("slug"), float(c.get("force_pN") or 0.0)
        for p in sorted(glob.glob(os.path.join(root, "05_analysis", "data",
                                               "rep*_%s_force_metrics.json" % slug))):
            try:
                with open(p, encoding="utf-8") as f:
                    m = json.load(f)
            except Exception:
                continue
            rep = os.path.basename(p).split("_")[0]
            total_ns = float(m.get("total_ns") or 0.0)
            etypes = m.get("event_types") or {}
            if etypes:
                for name, et in etypes.items():
                    obs = et.get("survival_observation") or {}
                    rows.append({
                        "slug": slug, "force_pN": force, "rep": rep,
                        "event_type": str(name),
                        "total_ns": float(et.get("total_ns") or total_ns),
                        "n_events": int(et.get("n_events") or 0),
                        "censored": bool(et.get("censored", not et.get("n_events"))),
                        "event_time_ns": (obs.get("event_time_ns")
                                          if obs.get("event") else None),
                        "first_event_ns": et.get("time_to_first_event_ns"),
                        "rate_per_ns": ((et.get("n_events") or 0.0) /
                                        float(et.get("total_ns") or total_ns or 1.0)),
                        "file": p,
                    })
            else:
                # 兼容旧版：只有 n_events，没有事件类型/起止时间。
                n_events = int(m.get("n_events") or 0)
                rows.append({
                    "slug": slug, "force_pN": force, "rep": rep,
                    "event_type": "legacy_transition",
                    "total_ns": total_ns, "n_events": n_events,
                    "censored": n_events == 0,
                    "event_time_ns": m.get("time_to_first_event_ns"),
                    "first_event_ns": m.get("time_to_first_event_ns"),
                    "rate_per_ns": (m.get("rate_per_ns") if m.get("rate_per_ns") is not None
                                    else n_events / total_ns if total_ns > 0 else 0.0),
                    "file": p,
                })
    return meta, rows


def _kaplan_meier(group):
    """按事件类型/力返回 Kaplan–Meier 生存曲线。无事件轨迹按 total_ns 删失。"""
    obs = []
    for _, r in group.iterrows():
        if int(r["n_events"]) > 0:
            t = r.get("event_time_ns")
            t = float(t) if t is not None and np.isfinite(float(t)) else float(r["total_ns"])
            obs.append((t, 1))
        else:
            obs.append((float(r["total_ns"]), 0))
    if not obs:
        return []
    times = sorted(set(t for t, e in obs if e == 1))
    rows = [{"time_ns": 0.0, "survival": 1.0,
             "at_risk": len(obs), "events": 0, "censored": 0}]
    surv = 1.0
    for t in times:
        at_risk = sum(1 for x, _e in obs if x >= t - 1e-12)
        d = sum(1 for x, e in obs if e == 1 and abs(x - t) <= 1e-12)
        c = sum(1 for x, e in obs if e == 0 and abs(x - t) <= 1e-12)
        if at_risk > 0 and d > 0:
            surv *= (1.0 - d / at_risk)
        rows.append({"time_ns": float(t), "survival": float(surv),
                     "at_risk": int(at_risk), "events": int(d), "censored": int(c)})
    return rows


def _ols_bell(frame, force_col="force_pN", rate_col="rate_per_ns"):
    fit = frame[(frame[force_col] > 0) & (frame[rate_col] > 0)].copy()
    if len(fit) < 3:
        return None
    x = fit[force_col].to_numpy(dtype=float)
    y = np.log(fit[rate_col].to_numpy(dtype=float))
    slope, intercept = np.polyfit(x, y, 1)
    pred = slope * x + intercept
    resid = y - pred
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else None
    dof = len(x) - 2
    out = {
        "model": "ln k = ln k0 + F*dx/(kT)",
        "slope_per_pN": float(slope), "intercept": float(intercept),
        "k0_per_ns": float(np.exp(intercept)),
        "dx_nm": float(slope * KT_PN_NM),
        "r2": r2, "dof": int(dof), "kT_pN_nm": KT_PN_NM,
        "points": [{"force_pN": float(a), "rate_per_ns": float(b),
                    "n_events": int(c), "total_ns": float(d)}
                   for a, b, c, d in zip(fit[force_col], fit[rate_col],
                                         fit.get("n_events", []), fit.get("total_ns", []))],
        "ci95": {}, "note": "",
    }
    if dof > 0 and ss_tot > 0:
        try:
            from scipy import stats
            sxx = float(np.sum((x - x.mean()) ** 2))
            mse = ss_res / dof
            se_slope = math.sqrt(mse / sxx) if sxx > 0 else float("nan")
            se_int = math.sqrt(mse * (1.0 / len(x) + x.mean() ** 2 / sxx)) if sxx > 0 else float("nan")
            tcrit = float(stats.t.ppf(0.975, dof))
            out["ci95"] = {
                "slope_per_pN": [float(slope - tcrit * se_slope), float(slope + tcrit * se_slope)],
                "dx_nm": [float((slope - tcrit * se_slope) * KT_PN_NM),
                          float((slope + tcrit * se_slope) * KT_PN_NM)],
                "intercept": [float(intercept - tcrit * se_int), float(intercept + tcrit * se_int)],
            }
        except Exception as ex:
            out["note"] = "参数置信区间计算失败：%s" % ex
    return out


def _dhs_fit(frame):
    """固定 ν=1/2 的 DHS 速率模型；力档不足时返回 skipped，绝不伪造参数。"""
    fit = frame[(frame["force_pN"] > 0) & (frame["rate_per_ns"] > 0)].copy()
    if len(fit) < 4 or int(fit["n_events"].sum()) < 20:
        return {"status": "skipped", "reason": "DHS 至少需要 4 个有效力档且累计 ≥20 次事件"}
    try:
        from scipy.optimize import curve_fit
    except Exception as ex:
        return {"status": "skipped", "reason": "SciPy 不可用：%s" % ex}
    x = fit["force_pN"].to_numpy(dtype=float)
    y = fit["rate_per_ns"].to_numpy(dtype=float)
    nu = 0.5

    def model(F, k0, dG_pNnm, dx_nm):
        z = 1.0 - F * dx_nm / (nu * dG_pNnm)
        z = np.clip(z, 1e-9, None)
        dG = dG_pNnm * np.power(z, 1.0 / nu)
        return k0 * np.exp(-dG / KT_PN_NM)

    try:
        p0 = [max(float(y.max()), 1e-6), 10.0 * KT_PN_NM, 0.2]
        popt, pcov = curve_fit(model, x, y, p0=p0,
                               bounds=([1e-12, KT_PN_NM, 1e-4],
                                       [1e6, 1000.0 * KT_PN_NM, 20.0]),
                               maxfev=200000)
        pred = model(x, *popt)
        ss_res = float(np.sum((y - pred) ** 2))
        ss_tot = float(np.sum((y - y.mean()) ** 2))
        perr = np.sqrt(np.diag(pcov))
        return {
            "status": "ok", "model": "DHS (nu=1/2), rate=k0*exp(-dG(F)/kT)",
            "parameters": {"k0_per_ns": float(popt[0]),
                           "dG_kJ_mol": float(popt[1] * KT_KJ_MOL / KT_PN_NM),
                           "dx_nm": float(popt[2])},
            "ci95": {
                "k0_per_ns": [float(popt[0] - 1.96 * perr[0]), float(popt[0] + 1.96 * perr[0])],
                "dG_kJ_mol": [float((popt[1] - 1.96 * perr[1]) * KT_KJ_MOL / KT_PN_NM),
                              float((popt[1] + 1.96 * perr[1]) * KT_KJ_MOL / KT_PN_NM)],
                "dx_nm": [float(popt[2] - 1.96 * perr[2]), float(popt[2] + 1.96 * perr[2])],
            },
            "r2": 1.0 - ss_res / ss_tot if ss_tot > 0 else None,
            "points": int(len(x)),
            "note": "协方差近似 95% CI；DHS 的模型选择本身仍需独立验证。",
        }
    except Exception as ex:
        return {"status": "failed", "reason": "DHS 拟合失败：%s" % ex}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    a = ap.parse_args()
    root = os.path.realpath(a.root)
    data = os.path.join(root, "05_analysis", "data")
    os.makedirs(data, exist_ok=True)
    meta, rows = collect(root)
    if not rows:
        print("[forcescan] 没有 constant_force 轨迹的分析结果，跳过")
        return 0

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(data, "force_scan_summary.csv"), index=False)

    agg = (df.groupby(["force_pN", "event_type"], as_index=False)
             .agg(total_ns=("total_ns", "sum"), n_events=("n_events", "sum"),
                  n_reps=("rep", "nunique"), censored_reps=("censored", "sum")))
    agg["rate_per_ns"] = [n / t if t > 0 else np.nan
                          for n, t in zip(agg.n_events, agg.total_ns)]
    agg["rate_upper_per_ns"] = [(n / t if n > 0 else 1.0 / t) if t > 0 else np.nan
                                for n, t in zip(agg.n_events, agg.total_ns)]
    agg.to_csv(os.path.join(data, "force_scan_rates.csv"), index=False)

    surv_rows = []
    for (force, etype), g in df.groupby(["force_pN", "event_type"]):
        for row in _kaplan_meier(g):
            row.update({"force_pN": float(force), "event_type": etype})
            surv_rows.append(row)
    pd.DataFrame(surv_rows).to_csv(os.path.join(data, "force_scan_survival.csv"), index=False)

    fits = {}
    for etype, sub in agg.groupby("event_type"):
        pos = sub[(sub.force_pN > 0)]
        eligible = pos[pos.n_events >= 5]
        rates_pos = pos[pos.rate_per_ns > 0]
        bell = _ols_bell(pos)
        dhs = _dhs_fit(pos)
        go = bool(len(eligible) >= 2)
        reason = ("%d 档力达到 ≥5 次事件，可报告生存曲线与速率" % len(eligible)
                  if go else
                  "只有 %d 档力达到 ≥5 次事件（要求 ≥2 档）；只报速率上限" % len(eligible))
        if bell is None and len(rates_pos) >= 2:
            reason += "；Bell 点估计可算，但有效力档不足 3 个，不能给参数 CI，因此不输出外推。"
        fits[etype] = {"event_type": etype, "go": go, "reason": reason,
                       "n_force_levels": int(len(pos)), "n_eligible": int(len(eligible)),
                       "n_events": int(pos.n_events.sum()), "bell": bell, "dhs": dhs,
                       "rate_limits": agg[agg.event_type == etype].to_dict("records")}

    any_go = any(v.get("go") for v in fits.values())
    primary = next((v for v in fits.values() if v.get("bell")), None)
    decision = {
        "schema": 2,
        "n_force_levels": int((agg.force_pN > 0).sum()),
        "n_event_types": int(len(fits)),
        "go": bool(any_go),
        "reason": ("至少一个事件类型达到 ≥2 个有效力档" if any_go
                   else "所有事件类型都未达到 ≥2 个、每档 ≥5 次事件的门槛；不拟合外推"),
        "fits": fits,
        "bell": (primary.get("bell") if primary else None),
        "dhs": ({k: v.get("dhs") for k, v in fits.items() if v.get("dhs", {}).get("status") == "ok"}
                if any(f.get("dhs", {}).get("status") == "ok" for f in fits.values()) else None),
        "extrapolation_note": ("机械恒力是加速实验；200–2000 pN 不是生理压力。"
                               "外推跨 4–5 个数量级时只能写趋势/数量级/上限。"),
    }
    with open(os.path.join(data, "force_scan_bell.json"), "w", encoding="utf-8") as f:
        json.dump(decision, f, ensure_ascii=False, indent=2)

    with open(os.path.join(data, "force_scan_decision.md"), "w", encoding="utf-8") as f:
        f.write("# 力扫描 go/no-go 判定\n\n")
        f.write("- 总判定：**%s**\n- 原因：%s\n\n" %
                ("GO（可报告速率/生存曲线）" if decision["go"] else "NO-GO（只报速率上限）",
                 decision["reason"]))
        f.write("| 事件类型 | 力 (pN) | 重复数 | 总时长 (ns) | 事件 | 删失轨迹 | 速率 (1/ns) | 速率上限 (1/ns) |\n")
        f.write("|---|---|---|---|---|---|---|---|\n")
        for _, r in agg.sort_values(["event_type", "force_pN"]).iterrows():
            f.write("| %s | %.4g | %d | %.1f | %d | %d | %.4g | %.4g |\n" %
                    (r.event_type, r.force_pN, r.n_reps, r.total_ns, r.n_events,
                     r.censored_reps, r.rate_per_ns, r.rate_upper_per_ns))
        for etype, item in fits.items():
            f.write("\n## %s\n\n- %s\n" % (etype, item["reason"]))
            b = item.get("bell")
            if b and b.get("ci95", {}).get("dx_nm"):
                f.write("- Bell Δx‡ = %.3f nm（95%% CI %.3f–%.3f），R² = %s\n" % (
                    b["dx_nm"], b["ci95"]["dx_nm"][0], b["ci95"]["dx_nm"][1], b.get("r2")))
            elif b:
                f.write("- Bell 点估计 Δx‡ = %.3f nm，但自由度不足，不能给参数 CI；不用于外推。\n" % b["dx_nm"])
            d = item.get("dhs") or {}
            f.write("- DHS：%s%s\n" % (d.get("status"), ("（%s）" % d.get("reason")) if d.get("reason") else ""))
        f.write("\n> %s\n" % decision["extrapolation_note"])

    print("[forcescan] %s；%s" % ("GO" if decision["go"] else "NO-GO", decision["reason"]))
    print("[forcescan] 已写入 force_scan_summary/rates/survival/bell/decision")
    return 0


if __name__ == "__main__":
    sys.exit(main())
