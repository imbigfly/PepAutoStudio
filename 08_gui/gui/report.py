# -*- coding: utf-8 -*-
"""从分析结果 CSV 生成 Markdown 分析报告"""
import glob, os, time
import pandas as pd

SS_ORDER = [("H", "α-螺旋 (H)"), ("G", "3₁₀-螺旋 (G)"), ("I", "π-螺旋 (I)"),
            ("E", "β-折叠 (E)"), ("B", "β-桥 (B)"), ("T", "转角 (T)"),
            ("S", "弯曲 (S)"), ("C", "卷曲 (C)")]


def collect(analysis_dir: str):
    """扫描 05_analysis/data 下所有 *_dssp_summary.csv / *_distances.csv"""
    out = {"dssp": {}, "dist": {}}
    for f in sorted(glob.glob(os.path.join(analysis_dir, "*_dssp_summary.csv"))):
        tag = os.path.basename(f).replace("_dssp_summary.csv", "")
        try:
            out["dssp"][tag] = pd.read_csv(f).iloc[0].to_dict()
        except Exception:
            pass
    for f in sorted(glob.glob(os.path.join(analysis_dir, "*_distances.csv"))):
        tag = os.path.basename(f).replace("_distances.csv", "")
        try:
            df = pd.read_csv(f)
            df = df.drop(columns=[c for c in ("time_ps",) if c in df], errors="ignore")
            out["dist"][tag] = df.agg(["mean", "std"]).to_dict()
        except Exception:
            pass
    return out


def build_report(analysis_dir: str, config_summary: dict, out_path: str,
                 title: str = "ITIM-2 多肽分子动力学模拟 · 分析报告"):
    data = collect(analysis_dir)
    L = []
    L.append(f"# {title}\n")
    L.append(f"*生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}*\n")

    L.append("## 1. 模拟参数\n")
    for k, v in config_summary.items():
        L.append(f"- **{k}**：{v}")
    L.append("")

    L.append("## 2. 二级结构占比（DSSP 八类）\n")
    if data["dssp"]:
        L.append("| 结构类型 | " + " | ".join(data["dssp"].keys()) + " |")
        L.append("|" + "---|" * (len(data["dssp"]) + 1))
        for code, name in SS_ORDER:
            row = [f"{data['dssp'][t].get(code, float('nan')):.2f}" for t in data["dssp"]]
            L.append(f"| {name} | " + " | ".join(row) + " |")
    else:
        L.append("_（尚无分析结果）_")
    L.append("")

    L.append("## 3. 关键原子对距离（Å，均值 ± 标准差）\n")
    if data["dist"]:
        names = sorted({n for d in data["dist"].values() for n in d})
        L.append("| 原子对 | " + " | ".join(data["dist"].keys()) + " |")
        L.append("|" + "---|" * (len(data["dist"]) + 1))
        for n in names:
            cells = []
            for t in data["dist"]:
                m = data["dist"][t].get(n, {})
                mv, sv = m.get("mean"), m.get("std")
                cells.append("—" if mv is None or pd.isna(mv) else f"{mv:.2f} ± {sv:.2f}")
            L.append(f"| {n} | " + " | ".join(cells) + " |")
    else:
        L.append("_（尚无分析结果）_")
    L.append("")

    L.append("## 4. 方法学说明与局限性\n")
    L.append("1. 力场与水模型：按客户方案指定的 Amber14sb + TIP3P。")
    L.append("2. 二级结构采用 DSSP 八类**原始分类**（H G I E B T S C），"
             "未将 `Bend(弯曲)` 归入 β-折叠，避免原报告中出现的口径问题。")
    L.append("3. ITIM-2 区段（700–710）在 AlphaFold 预测中 pLDDT 仅约 36，"
             "属**内在无序区**，其“二级结构占比”是系综统计量，不代表稳定折叠结构。")
    L.append("4. 若某条件仅 1 条轨迹，则无法给出误差棒，结论仅供参考。")
    L.append("5. 表观压强作用在纳米尺度上与热噪声同量级，"
            "低压条件预期与常压无显著差异，这本身即为有效结论。")
    L.append("")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return out_path
