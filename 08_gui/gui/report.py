# -*- coding: utf-8 -*-
"""从分析结果 CSV 生成完整的 Markdown 分析报告（v1.1）。"""
import glob
import json
import os
import re
import time

import pandas as pd

from . import APP_NAME, APP_CATEGORY, __version__

SS_ORDER = [("H", "α-螺旋 (H)"), ("G", "3(10)-螺旋 (G)"), ("I", "π-螺旋 (I)"),
            ("E", "β-折叠 (E)"), ("B", "β-桥 (B)"), ("T", "转角 (T)"),
            ("S", "弯曲 (S)"), ("C", "卷曲 (C)")]


def _read_csv(p):
    try:
        return pd.read_csv(p)
    except Exception:
        return None


def _read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default if default is not None else {}


def _tags(analysis_dir):
    """轨迹标签：按 *_dssp_summary.csv 识别，排除逐链/逐温度派生文件。"""
    tags = []
    for f in glob.glob(os.path.join(analysis_dir, "*_dssp_summary.csv")):
        name = os.path.basename(f)[:-len("_dssp_summary.csv")]
        if re.search(r"_chain\d+$", name) or name.endswith("_beta"):
            continue
        tags.append(name)
    return sorted(tags)


def _base(analysis_dir):
    return os.path.dirname(os.path.dirname(os.path.abspath(analysis_dir)))


def _root_matches(qc_root, analysis_dir):
    """QC 里记录的 root 是否属于当前工作区（含归档历史批次 runs/<id>）。"""
    if not qc_root:
        return True
    try:
        base = os.path.realpath(_base(analysis_dir))
        qr = os.path.realpath(str(qc_root))
    except Exception:
        return False
    if base == qr:
        return True
    # 历史批次归档后数据位于 <原工作区>/runs/<id>/05_analysis/data，
    # QC 的 root 仍是归档前的工作区根，这是合法的。
    return base.startswith(qr + os.sep + "runs" + os.sep)


def _validate_qc(qc, analysis_dir, tags):
    """校验 qc_production.json 是否属于当前批次且为新版格式。

    返回 (qc, issue)。有 issue 时报告明确写出“QC 已过期/不可用”，绝不把
    旧 QC 静默当成当前结果，也不让旧结构把报告格式化打崩。
    """
    if not qc:
        return {}, ""
    if not isinstance(qc, dict) or not isinstance(qc.get("runs"), list):
        return {}, "qc_production.json 格式无效（请重新运行生产段 QC）"
    try:
        schema = int(qc.get("schema") or 0)
    except (TypeError, ValueError):
        schema = 0
    if schema < 2:
        return {}, "qc_production.json 是旧版格式（schema=%s），请重新运行生产段 QC" % schema
    if not qc.get("complete"):
        return {}, "qc_production.json 未完整生成，请重新运行生产段 QC"
    if not _root_matches(qc.get("root"), analysis_dir):
        return {}, "qc_production.json 属于其他批次（root=%s）" % qc.get("root")
    runs = [r for r in qc.get("runs") or [] if isinstance(r, dict)]
    qt = {str(r.get("tag")) for r in runs if r.get("tag")}
    if runs and tags:
        missing = sorted(qt - set(tags))
        if missing:
            return {}, ("qc_production.json 包含当前分析批次不存在的轨迹："
                        + "、".join(missing[:5]))
    try:
        qp = os.path.join(analysis_dir, "qc_production.json")
        if os.path.exists(qp) and tags:
            qm = os.path.getmtime(qp)
            newest = max(
                [os.path.getmtime(os.path.join(analysis_dir, t + "_dssp_summary.csv"))
                 for t in tags
                 if os.path.exists(os.path.join(analysis_dir, t + "_dssp_summary.csv"))]
                or [0.0])
            if newest and qm + 1.0 < newest:
                return {}, "qc_production.json 早于当前分析结果，请重新运行生产段 QC"
    except OSError:
        pass
    out = dict(qc)
    out["runs"] = runs
    return out, ""


def _validate_rep_stats(rs, analysis_dir, tags, qc_issue):
    if not rs or not isinstance(rs, dict) or qc_issue:
        return {}
    try:
        if int(rs.get("schema") or 0) < 2:
            return {}
    except (TypeError, ValueError):
        return {}
    if not rs.get("complete", True):
        return {}
    if not _root_matches(rs.get("root"), analysis_dir):
        return {}
    qt = set(rs.get("tags") or [])
    if qt and tags and not qt <= set(tags):
        return {}
    return rs


def collect(analysis_dir: str):
    out = {"tags": _tags(analysis_dir), "dssp": {}, "dist": {},
           "rmsd": {}, "rmsf": {}, "rg": {}, "sasa": {}, "sasa_res": {},
           "hbond": {}, "hbond_pairs": {}, "salt": {}, "salt_pairs": {},
           "cluster": {}, "disp": {}, "estat": {}, "force": {}, "apbs": {},
           "beta": {}, "interchain": {}, "interchain_summary": {},
           "chains": {},
           "qc": {}, "rep_stats": {}, "manifest": {}, "structure": {}, "cd": {},
           "system_meta": {}, "remd": {},
           "survival": None, "fits": {}}
    tags = out["tags"]
    for t in tags:
        d = os.path.join(analysis_dir)
        out["dssp"][t] = _read_csv(os.path.join(d, t + "_dssp_summary.csv"))
        out["rmsd"][t] = _read_csv(os.path.join(d, t + "_rmsd.csv"))
        out["rmsf"][t] = _read_csv(os.path.join(d, t + "_rmsf.csv"))
        out["rg"][t] = _read_csv(os.path.join(d, t + "_rg.csv"))
        out["sasa"][t] = _read_csv(os.path.join(d, t + "_sasa_total.csv"))
        out["sasa_res"][t] = _read_csv(os.path.join(d, t + "_sasa_perres.csv"))
        out["hbond"][t] = _read_csv(os.path.join(d, t + "_hbond_perframe.csv"))
        out["hbond_pairs"][t] = _read_csv(os.path.join(d, t + "_hbond_pairs.csv"))
        out["salt"][t] = _read_csv(os.path.join(d, t + "_saltbridge_perframe.csv"))
        out["salt_pairs"][t] = _read_csv(os.path.join(d, t + "_saltbridge_pairs.csv"))
        out["cluster"][t] = _read_csv(os.path.join(d, t + "_cluster_summary.csv"))
        out["disp"][t] = _read_csv(os.path.join(d, t + "_displacement_perres.csv"))
        out["estat"][t] = _read_csv(os.path.join(d, t + "_electrostatics_perres.csv"))
        out["force"][t] = _read_csv(os.path.join(d, t + "_force_events.csv"))
        out["beta"][t] = _read_csv(os.path.join(d, t + "_beta_summary.csv"))
        out["chains"][t] = _read_csv(os.path.join(d, t + "_chains_summary.csv"))
        out["interchain"][t] = _read_csv(
            os.path.join(d, t + "_interchain_contacts.csv"))
        out["interchain_summary"][t] = _read_csv(
            os.path.join(d, t + "_interchain_summary.csv"))
        out["apbs"][t] = _read_json(os.path.join(d, t + "_apbs_status.json"), {})
        df = _read_csv(os.path.join(d, t + "_distances.csv"))
        if df is not None:
            df = df.drop(columns=[c for c in ("time_ps",) if c in df], errors="ignore")
            out["dist"][t] = df.agg(["mean", "std"]).to_dict()
    out["scan"] = _read_csv(os.path.join(analysis_dir, "force_scan_summary.csv"))
    out["rates"] = _read_csv(os.path.join(analysis_dir, "force_scan_rates.csv"))
    out["survival"] = _read_csv(os.path.join(analysis_dir, "force_scan_survival.csv"))
    out["bell"] = _read_json(os.path.join(analysis_dir, "force_scan_bell.json"), {})
    out["fits"] = (out["bell"].get("fits") or {}) if isinstance(out["bell"], dict) else {}
    raw_qc = _read_json(os.path.join(analysis_dir, "qc_production.json"), {})
    out["qc"], out["qc_issue"] = _validate_qc(raw_qc, analysis_dir, tags)
    raw_rs = _read_json(os.path.join(analysis_dir, "replicate_statistics.json"), {})
    out["rep_stats"] = _validate_rep_stats(raw_rs, analysis_dir, tags, out["qc_issue"])
    base = _base(analysis_dir)
    out["manifest"] = _read_json(os.path.join(base, "04_md", "run_manifest.json"), {})
    out["structure"] = _read_json(os.path.join(base, "02_structure", "structure_source.json"), {})
    out["system_meta"] = _read_json(
        os.path.join(base, "03_system", "system_meta.json"), {})
    run_meta = _read_json(os.path.join(base, "04_md", "run_meta.json"), {})
    out["remd"] = (run_meta.get("remd") or {})
    # REMD 批次只认温度副本；旧的非 REMD 分析 CSV 可能是切换前留下的，不能混进报告。
    if out["remd"].get("enabled"):
        ttags = [t for t in out["tags"] if re.search(r"_T\d+p?\d*$", t)]
        if ttags:
            out["tags"] = ttags
    # REMD：主报告只认最低温副本；其余温度留给第 13 章。
    out["all_tags"] = list(out["tags"])
    out["primary_tags"] = list(out["tags"])
    if out["remd"].get("enabled"):
        tmin = out["remd"].get("tmin")
        low = None
        try:
            low = "T" + ("%g" % float(tmin)).replace(".", "p")
        except (TypeError, ValueError):
            low = None
        if low:
            prim = [t for t in out["tags"] if t.endswith("_" + low)]
            if prim:
                out["primary_tags"] = prim
    try:
        import remd as remdmod
        logs = sorted(glob.glob(os.path.join(base, "04_md", "rep*", "*", "T*", "prod.log")))
        temps = []
        for p in logs:
            t = os.path.basename(os.path.dirname(p))
            try:
                temps.append(float(t[1:].replace("p", ".")))
            except ValueError:
                temps.append(None)
        out["remd_exchange"] = remdmod.summarize_exchange(
            logs, [t for t in temps if t is not None]) if logs else {}
    except Exception:
        out["remd_exchange"] = {}
    out["cd"] = _read_json(os.path.join(analysis_dir, "cd_experiment.json"), {})
    out["decision_md"] = ""
    p = os.path.join(analysis_dir, "force_scan_decision.md")
    if os.path.exists(p):
        try:
            out["decision_md"] = open(p, encoding="utf-8").read()
        except OSError:
            pass
    return out


def _table(df, max_rows=20):
    if df is None or len(df) == 0:
        return "_（未计算）_\n"
    d = df.head(max_rows)
    cols = [str(c) for c in d.columns]
    L = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in d.iterrows():
        vals = []
        for v in r:
            if isinstance(v, float):
                vals.append("—" if pd.isna(v) else ("%.4g" % v))
            else:
                vals.append(str(v))
        L.append("| " + " | ".join(vals) + " |")
    return "\n".join(L) + "\n"


def _conditions(analysis_dir):
    base = _base(analysis_dir)
    meta = _read_json(os.path.join(base, "04_md", "run_meta.json"), {})
    rows = []
    for c in meta.get("conditions") or []:
        kind = c.get("kind", "hydrostatic")
        if kind == "constant_force":
            phys = "轴向恒力 %.4g pN（%s）" % (float(c.get("force_pN") or 0),
                                              c.get("geometry") or "axial")
        elif kind == "semiisotropic":
            phys = "单轴应力 xy %.4g / z %.4g bar" % (float(c.get("p_xy") or 1),
                                                      float(c.get("p_z") or 1.16))
        else:
            phys = "静水压 %.4g bar" % float(c.get("ref_p") or 1)
        rows.append({"slug": c.get("slug"), "标签": c.get("tag") or c.get("label"),
                     "物理量": phys, "时长(ns)": c.get("duration_ns") or meta.get("prod_ns")})
    return rows, meta


def _cond_text(c):
    """一条条件真正起作用的物理量；只用于展示，不参与科学计算。"""
    c = dict(c or {})
    kind = str(c.get("kind") or "hydrostatic")
    if kind == "constant_force":
        return "机械恒力 %.4g pN（%s）" % (
            float(c.get("force_pN") or 0), c.get("geometry") or "axial")
    if kind == "semiisotropic":
        return "单轴应力 xy %.4g / z %.4g bar" % (
            float(c.get("p_xy") or 1), float(c.get("p_z") or 1.16))
    return "静水压 %.4g bar" % float(c.get("ref_p") or 1)


_SOURCE_CN = {"alphafold": "AlphaFold 预测模型",
              "upload": "上传 PDB/CIF",
              "extended": "伸展链（显式诊断对照）"}


def _manifest_for(base):
    """当前工作区在 04_md/run_manifest.json；归档批次在批次根目录 manifest.json。"""
    for rel in (("04_md", "run_manifest.json"), ("manifest.json",)):
        p = os.path.join(base, *rel)
        if os.path.isfile(p):
            got = _read_json(p, {})
            if got:
                return got
    return {}


def _current_engine(base):
    """读取当前界面配置，仅用于提示“当前配置 ≠ 已跑批次”，不用于填实际参数。"""
    try:
        from .config_io import load, to_engine
        cfgp = os.path.join(base, "08_gui", "config.yaml")
        if not os.path.isfile(cfgp):
            return None
        return to_engine(load(cfgp))
    except Exception:
        return None


def actual_summary(analysis_dir: str, current_engine: dict = None):
    """报告与 GUI 共用的实际批次摘要。

    原则：实际时长/条件/重复数只从 ``04_md/run_meta.json`` 和 manifest 读取；
    当前 config.yaml 只用于提示差异。没有 run_meta 时明确写“无法确认”，
    绝不把界面上的计划值冒充已跑结果。
    """
    base = _base(analysis_dir)
    meta = _read_json(os.path.join(base, "04_md", "run_meta.json"), {})
    manifest = _manifest_for(base)
    structure = _read_json(os.path.join(base, "02_structure", "structure_source.json"), {})
    cd = _read_json(os.path.join(base, "05_analysis", "data", "cd_experiment.json"), {})
    proj = str((meta or {}).get("project_name") or "ITIM2_MD").strip() or "ITIM2_MD"
    conds = (meta or {}).get("conditions") or []
    reps = (meta or {}).get("replicas")
    prod_ns = (meta or {}).get("prod_ns")
    summary = {}
    if meta:
        summary["实际批次"] = str((manifest or {}).get("run_id") or "当前工作区")
        summary["序列"] = str(meta.get("sequence") or "run_meta 未记录")
        ffmeta = meta.get("forcefield") or {}
        summary["力场 / 水模型"] = (f"{ffmeta.get('ff', '—')} / {ffmeta.get('water', '—')}"
                                  if ffmeta else "run_meta 未记录")
        boxmeta = meta.get("box") or {}
        summary["盒子"] = (f"{boxmeta.get('type', '—')}，边界 {boxmeta.get('distance', '—')} nm"
                          if boxmeta else "run_meta 未记录")
        ionmeta = meta.get("ions") or {}
        summary["盐浓度"] = (f"{ionmeta.get('conc', '—')} mol/L" if ionmeta else "run_meta 未记录")
        summary["温度"] = (f"{meta.get('temperature_K')} K" if meta.get("temperature_K") is not None
                           else "run_meta 未记录")
        if meta.get("nvt_ps") is not None and meta.get("npt_ps") is not None:
            summary["预平衡"] = f"NVT {meta.get('nvt_ps')} ps + NPT {meta.get('npt_ps')} ps"
        sysmeta = meta.get("system") or {}
        copies = int(sysmeta.get("copies") or 1)
        remdmeta = meta.get("remd") or {}
        nremd = int(remdmeta.get("replicas") or 1) if remdmeta.get("enabled") else 1
        if copies > 1:
            summary["多拷贝"] = "%d 条同序列链 / %s" % (
                copies, sysmeta.get("arrangement") or "—")
            try:
                sm = _read_json(os.path.join(base, "03_system", "system_meta.json"), {})
                if sm.get("effective_conc_mM"):
                    summary["等效浓度"] = "%.3f mM（构建后实际盒子）" % float(
                        sm["effective_conc_mM"])
            except Exception:
                pass
        if nremd > 1:
            summary["REMD"] = "%d 个温度副本 / %s / 每 %s ps 交换" % (
                nremd, remdmeta.get("ensemble") or "NVT",
                remdmeta.get("exchange_ps") or "—")
        summary["生产时长（实际 run_meta）"] = (
            f"{prod_ns} ns × {len(conds)} 条件 × {reps} 重复"
            + (f" × {nremd} 温度副本" if nremd > 1 else "")
            if prod_ns is not None else "run_meta 未记录 prod_ns")
        summary["实验条件（实际 run_meta）"] = "；".join(
            "%s=%s" % (c.get("tag") or c.get("slug") or "条件", _cond_text(c))
            for c in conds) or "run_meta 没有条件表"
        summary["重复次数（实际 run_meta）"] = str(reps if reps is not None else "未记录")
    else:
        summary["实际批次"] = "无法确认"
        summary["生产时长（实际 run_meta）"] = "无法确认：缺少 04_md/run_meta.json"
        summary["重复次数（实际 run_meta）"] = "无法确认"

    if structure:
        src = _SOURCE_CN.get(structure.get("source_type"), structure.get("source_type") or "未知")
        plddt = structure.get("plddt_mean")
        plddt_txt = ("%.1f（%.1f–%.1f）" % (plddt, structure.get("plddt_min"),
                                            structure.get("plddt_max"))
                     if plddt is not None else "不适用/未读取")
        dssp = structure.get("initial_dssp") or {}
        dssp_txt = "；".join("%s %.1f%%" % (k, v) for k, v in dssp.items()) if dssp else "未计算"
        summary["初始结构来源"] = (f"{src}；{os.path.basename(str(structure.get('source_path') or ''))}"
                                  f"；链 {structure.get('chain') or '—'}；角色 {structure.get('role') or 'production'}")
        summary["初始结构质量"] = f"pLDDT 均值 {plddt_txt}；来源：{structure.get('plddt_source') or '—'}"
        summary["初始 DSSP"] = dssp_txt
        if structure.get("notes"):
            summary["结构备注"] = structure.get("notes")
    else:
        summary["初始结构来源"] = "缺少 02_structure/structure_source.json；无法确认初始构象"

    if cd:
        beta = cd.get("beta_pct")
        summary["CD 实验数据"] = (f"已导入；β-折叠 {beta}%" if beta is not None
                                  else "已导入；用户未提供 β 拟合值")
        summary["CD 拟合口径"] = "；".join(
            str(x) for x in (cd.get("fit_method"), cd.get("reference_set"),
                             ("%s K" % cd.get("temperature_K")) if cd.get("temperature_K") is not None else "",
                             ("%s mM" % cd.get("concentration_mM")) if cd.get("concentration_mM") is not None else "",
                             ("聚集：%s" % cd.get("aggregation")) if cd.get("aggregation") else "")
            if x) or "未提供"
    else:
        summary["CD 实验数据"] = "未导入；报告不含实验 CD 对照"

    eng = current_engine if current_engine is not None else _current_engine(base)
    mismatches = []
    if eng and meta:
        try:
            cur_prod = float((eng.get("prod") or {}).get("time_ns"))
            if prod_ns is not None and abs(cur_prod - float(prod_ns)) > 1e-9:
                mismatches.append("当前生产时长 %g ns ≠ 已跑 %g ns" % (cur_prod, float(prod_ns)))
        except (TypeError, ValueError):
            pass
        try:
            cur_reps = int((eng.get("run") or {}).get("replicas"))
            if reps is not None and cur_reps != int(reps):
                mismatches.append("当前重复数 %d ≠ 已跑 %s" % (cur_reps, reps))
        except (TypeError, ValueError):
            pass
        try:
            cur_n = len(eng.get("pressure_conditions") or [])
            if cur_n != len(conds):
                mismatches.append("当前条件数 %d ≠ 已跑 %d" % (cur_n, len(conds)))
        except Exception:
            pass
        cur_src = ((eng.get("structure") or {}).get("source") or "")
        rec_src = structure.get("source_type") if structure else ""
        if rec_src and cur_src and cur_src != rec_src:
            mismatches.append("当前结构来源 %s ≠ 已跑 %s" % (cur_src, rec_src))
    if mismatches:
        summary["⚠ 配置与批次不一致"] = "；".join(mismatches) + "。实际参数以上面的 run_meta 为准。"
    elif meta:
        summary["批次一致性"] = "当前配置与实际 run_meta 一致"

    if manifest:
        git = manifest.get("git_commit") or ""
        dirty = manifest.get("git_dirty")
        if git:
            summary["代码版本"] = git[:12] + ("（工作区有未提交改动）" if dirty else "（工作区干净）")
        av = manifest.get("artifact_verification") or {}
        if av:
            summary["产物校验"] = ("通过（%d 项）" % av.get("checked", 0) if av.get("ok")
                                     else "未通过：缺 %s / 大小 %s / SHA256 %s" % (
                                         av.get("missing", 0), av.get("size_mismatch", 0),
                                         av.get("sha256_mismatch", 0)))
    return proj, summary


def build_report(analysis_dir: str, config_summary: dict, out_path: str,
                 title: str = f"{APP_NAME} · 多肽分子动力学模拟分析报告"):
    data = collect(analysis_dir)
    cond_rows, meta = _conditions(analysis_dir)
    auto_proj, auto_summary = actual_summary(analysis_dir)
    # 实际批次字段优先，任何当前配置摘要都不能覆盖 run_meta/结构清单。
    config_summary = dict(config_summary or {})
    config_summary.update(auto_summary)
    tags = data.get("primary_tags") or data["tags"]
    all_tags = data.get("all_tags") or tags
    L = []
    L.append("# %s\n" % title)
    L.append("*生成时间：%s*\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
    L.append(f"> 本报告由 {APP_NAME} · {APP_CATEGORY} v{__version__} 自动生成。"
             "缺数据的章节显示“未计算”，不猜测、不静默替代。\n")

    # 1
    L.append("## 1. 参数与物理口径\n")
    for k, v in config_summary.items():
        L.append("- **%s**：%s" % (k, v))
    L.append("")
    L.append("### 1.1 初始结构与 CD 实验口径\n")
    st = data.get("structure") or {}
    if st:
        L.append("- 结构来源：**%s**；来源文件 `%s`；输出 `%s`；SHA256 `%s`。\n" % (
            _SOURCE_CN.get(st.get("source_type"), st.get("source_type") or "—"),
            st.get("source_path") or "—", st.get("output_path") or "—",
            (st.get("sha256") or "—")[:16]))
        L.append("- pLDDT：%s（%s）；初始 DSSP：%s。\n" % (
            ("%.2f" % st["plddt_mean"]) if st.get("plddt_mean") is not None else "不适用/未读取",
            st.get("plddt_source") or "来源未声明",
            "；".join("%s %.2f%%" % (k, v) for k, v in (st.get("initial_dssp") or {}).items()) or "未计算"))
        if st.get("notes"):
            L.append("- 结构备注：%s\n" % st.get("notes"))
    else:
        L.append("- **初始结构来源无法确认**：缺少 `02_structure/structure_source.json`。"
                 "这本身是必须修复的溯源缺口。\n")
    cd = data.get("cd") or {}
    L.append("\n| CD 字段 | 已登记内容 |\n|---|---|\n")
    if cd:
        cd_rows = [
            ("原始谱", "%s（%s 个点，%.1f–%.1f nm）" % (
                cd.get("spectrum_path") or "—", cd.get("n_points") or 0,
                float(cd.get("wavelength_min_nm") or 0), float(cd.get("wavelength_max_nm") or 0))),
            ("拟合方法", cd.get("fit_method") or "未提供"),
            ("参考集", cd.get("reference_set") or "未提供"),
            ("浓度 / 光程", "%s mM / %s mm" % (cd.get("concentration_mM"), cd.get("pathlength_mm"))),
            ("缓冲液 / 温度", "%s / %s K" % (cd.get("buffer") or "未提供",
                                              cd.get("temperature_K"))),
            ("聚集状态", cd.get("aggregation") or "unknown"),
            ("β-折叠拟合值", "%s%%%s" % (
                cd.get("beta_pct") if cd.get("beta_pct") is not None else "未提供",
                (" ± %s%%" % cd.get("beta_error_pct")) if cd.get("beta_error_pct") is not None else "")),
        ]
        for k, v in cd_rows:
            L.append("| %s | %s |\n" % (k, v))
        for w in cd.get("warnings") or []:
            L.append("\n> CD 警告：%s\n" % w)
    else:
        L.append("| 状态 | 未导入 CD 原始谱与拟合口径；本报告不生成实验 CD 对照。 |\n")
    L.append("\n> **CD 与 DSSP 不是同一把尺子。** CD 是整个样品的光学信号经参考谱拟合得到的"
             "“β 含量”；DSSP 是逐轨迹、逐帧、逐残基的主链氢键分类。禁止用 `CD% − DSSP%` "
             "得到“β-折叠增加/减少多少”。若样品存在聚集，CD 的 β 还可能来自分子间折叠，"
             "而单肽模拟根本没有采样到同一个物理对象。\n")
    L.append("\n### 1.2 实验条件（三种物理量严格分开）\n")
    L.append(_table(pd.DataFrame(cond_rows)))
    L.append("""
**口径说明（必须与结果一起阅读）：**

- **静水压**：各向同性 barostat，四面八方均匀挤压，用于复刻原方案 `1.0` / `1.16 bar`。
- **单轴应力**：`semiisotropic`，固定实验室轴的 xy/z 分开压缩；肽段取向仍然自由，
  不是“肽段坐标系下始终垂直于肽链”的压力。
- **机械恒力**：`pull` 恒力，对肽段两端施加 pN 级力；这是机械拉伸实验，不是垂直生理压力。

`1.16 bar` 绝压只比常压高 `0.16 bar`（≈110 mmHg 表压），但作用在 11 肽
`0.5–2 nm²` 投影截面上，合力只有 **0.008–0.03 pN**。室温热噪声约 `4.1 pN·nm`，
因此 `1.0 vs 1.16 bar` 在 100 ns 内大概率不可分辨，本报告把它作为**阴性对照**，
不把微小差异解释成“压力导致构象变化”。

`0.1–1.9 pN` 是按整个 PECAM-1 胞外域 `78 nm²` 估算的值，不能直接套到 11 残基肽段上。
`200–2000 pN = 120–1205 kJ/mol/nm` 的换算是正确的；200 pN 已足以在 ns–µs 驱动解折叠。
""")

    # 2
    L.append("## 2. 生产段质控（温度 / 压强 / 密度 / 能量 / 收敛）\n")
    qc = data.get("qc") or {}
    qc_issue = data.get("qc_issue") or ""
    qruns = qc.get("runs") or []
    if qc_issue:
        L.append("> ⚠ **生产段 QC 数据不可用**：%s。本次报告不会使用旧 QC 数据。\n\n"
                 % qc_issue)

    def _fmt_ms(d, fmt):
        d = d if isinstance(d, dict) else {}
        m = d.get("mean")
        if m is None:
            return "—"
        try:
            out = fmt % float(m)
        except (TypeError, ValueError):
            return "—"
        sd = d.get("sd")
        if sd is not None:
            try:
                out += " ± " + fmt % float(sd)
            except (TypeError, ValueError):
                pass
        return out

    if qruns:
        L.append("| 轨迹 | .edr | 温度 (K) | 压强 (bar) | 密度 (kg/m³) | 温度漂移 (K/ns) | RMSD 收敛 |\n")
        L.append("|---|---|---|---|---|---|---|\n")
        for q in qruns:
            e = q.get("energy") if isinstance(q.get("energy"), dict) else {}
            s = e.get("series") if isinstance(e.get("series"), dict) else {}
            tt = s.get("temperature_K") if isinstance(s.get("temperature_K"), dict) else {}
            pp = s.get("pressure_bar") if isinstance(s.get("pressure_bar"), dict) else {}
            dd = s.get("density_kg_m3") if isinstance(s.get("density_kg_m3"), dict) else {}
            conv = q.get("rmsd_convergence") if isinstance(q.get("rmsd_convergence"), dict) else {}
            drift = tt.get("drift") if isinstance(tt.get("drift"), dict) else {}
            drift_s = drift.get("slope_per_ns")
            try:
                drift_txt = "%.3g" % float(drift_s) if drift_s is not None else "—"
            except (TypeError, ValueError):
                drift_txt = "—"
            conv_txt = (("是" if conv.get("converged") else "否/不可判定")
                        if conv.get("available") else (conv.get("reason") or "不可用"))
            L.append("| %s | %s | %s | %s | %s | %s | %s |\n" % (
                q.get("tag") or "—",
                "OK" if e.get("ok") else (e.get("error") or "失败"),
                _fmt_ms(tt, "%.2f"), _fmt_ms(pp, "%.2f"),
                _fmt_ms(dd, "%.1f"), drift_txt, conv_txt))
        L.append("")
        # 选第一条成功读取 .edr 的轨迹展示自相关与 block averaging
        sample = next((q for q in qruns
                       if isinstance(q.get("energy"), dict) and q["energy"].get("ok")), None)
        if sample:
            s = (sample.get("energy") or {}).get("series") or {}
            s = s.get("temperature_K") if isinstance(s, dict) else {}
            s = s if isinstance(s, dict) else {}
            ac = s.get("autocorrelation") if isinstance(s.get("autocorrelation"), dict) else {}
            ba = s.get("block_average") if isinstance(s.get("block_average"), dict) else {}
            def _fnum(v):
                try:
                    return float(v) if v is not None else float("nan")
                except (TypeError, ValueError):
                    return float("nan")
            L.append("示例轨迹 **%s** 的温度统计：自相关时间 τ=%.2f ps，有效样本量≈%.1f；"
                     "naive SEM=%.4g，block SEM=%.4g，膨胀 %.2f×。\n" % (
                         sample.get("tag") or "—",
                         _fnum(ac.get("tau_ps")), _fnum(ac.get("effective_sample_size")),
                         _fnum(ba.get("naive_sem")), _fnum(ba.get("block_sem")),
                         _fnum(ba.get("sem_inflation"))))
        L.append("> 压强瞬时涨落很大；判断控压是否正常应同时看均值、SD 与目标值。"
                 "生产段 QC 已从 `.edr` 自动读取，不再要求手工运行 `gmx energy`。\n")
    elif not qc_issue:
        L.append("_未找到 `qc_production.json` 或没有可读取的生产 `.edr`。缺数据时明确列为不可用。_\n")
        L.append("| 轨迹 | 分析帧数 | 备注 |\n|---|---|---|\n")
        for t in tags:
            n = None
            for key in ("rmsd", "rg", "sasa"):
                df = data[key].get(t)
                if df is not None:
                    n = len(df)
                    break
            L.append("| %s | %s | %s |\n" % (t, n or "—", "已分析" if n else "未计算"))
        L.append("")

    # 3
    L.append("## 3. 全局稳定性（RMSD / Rg / 总 SASA）\n")
    L.append("| 轨迹 | RMSD 均值 (Å) | RMSD 末帧 (Å) | Rg 均值 (Å) | 总 SASA 均值 (Å²) |\n")
    L.append("|---|---|---|---|---|\n")
    for t in tags:
        r, g, s = data["rmsd"].get(t), data["rg"].get(t), data["sasa"].get(t)
        rm = ("%.2f" % r["rmsd_A"].mean()) if r is not None and "rmsd_A" in r else "—"
        rl = ("%.2f" % r["rmsd_A"].iloc[-1]) if r is not None and "rmsd_A" in r else "—"
        gm = ("%.2f" % g["rg_A"].mean()) if g is not None and "rg_A" in g else "—"
        sc = [c for c in (s.columns if s is not None else []) if "sasa" in c.lower()]
        sm = ("%.0f" % s[sc[0]].mean()) if sc else "—"
        L.append("| %s | %s | %s | %s | %s |\n" % (t, rm, rl, gm, sm))
    L.append("")

    # 4
    L.append("## 4. 局部柔性（RMSF）\n")
    for t in tags:
        df = data["rmsf"].get(t)
        if df is None or "rmsf_A" not in df:
            L.append("- %s：未计算\n" % t)
            continue
        top = df.sort_values("rmsf_A", ascending=False).head(5)
        def _res_label(r):
            base = "%s%d" % (r.resname, int(r.resid))
            return ("c%d:%s" % (int(r.chain), base)
                    if "chain" in df.columns else base)
        L.append("- **%s** 最柔性残基：%s\n" % (
            t, "；".join("%s %.2f Å" % (_res_label(r), r.rmsf_A)
                         for _, r in top.iterrows())))
    L.append("")

    # 5
    L.append("## 5. Y702 暴露度（核心指标）\n")
    L.append("| 轨迹 | Y702 平均 SASA (Å²) | 末帧 (Å²) | 全肽平均 (Å²) |\n|---|---|---|---|\n")
    for t in tags:
        df = data["sasa_res"].get(t)
        ycol = ("Y702_mean" if df is not None and "Y702_mean" in df.columns
                else "Y702")
        if df is None or ycol not in df:
            L.append("| %s | 未计算 | — | — |\n" % t)
            continue
        pep = df.drop(columns=["time_ps"], errors="ignore").mean().mean()
        L.append("| %s | %.1f | %.1f | %.1f |\n" % (
            t, df[ycol].mean(), df[ycol].iloc[-1], pep))
    L.append("")

    # 6
    L.append("## 6. 关键原子对距离（Å，均值 ± 标准差）\n")
    if data["dist"]:
        names = sorted({n for d in data["dist"].values() for n in d})
        L.append("| 原子对 | " + " | ".join(data["dist"].keys()) + " |\n")
        L.append("|" + "---|" * (len(data["dist"]) + 1) + "\n")
        for n in names:
            cells = []
            for t in data["dist"]:
                m = data["dist"][t].get(n, {})
                mv, sv = m.get("mean"), m.get("std")
                cells.append("—" if mv is None or pd.isna(mv) else "%.2f ± %.2f" % (mv, sv))
            L.append("| %s | " % n + " | ".join(cells) + " |\n")
    else:
        L.append("_（未计算）_\n")
    L.append("")

    # 7
    L.append("## 7. 氢键与盐桥\n")
    L.append("判定：氢键距离 ≤3.5 Å、角度 ≥120°；盐桥 Arg/Lys 正电基团与 Asp/Glu 负电基团 ≤4.0 Å。\n")
    L.append("| 轨迹 | 每帧氢键数 | 每帧盐桥数 | 氢键对数 | 盐桥对数 |\n|---|---|---|---|---|\n")
    for t in tags:
        h, s = data["hbond"].get(t), data["salt"].get(t)
        hm = ("%.2f" % h["n_hbond"].mean()) if h is not None and "n_hbond" in h else "未计算"
        sm = ("%.2f" % s["n_saltbridge"].mean()) if s is not None and "n_saltbridge" in s else "未计算"
        hp = len(data["hbond_pairs"].get(t)) if data["hbond_pairs"].get(t) is not None else "—"
        sp = len(data["salt_pairs"].get(t)) if data["salt_pairs"].get(t) is not None else "—"
        L.append("| %s | %s | %s | %s | %s |\n" % (t, hm, sm, hp, sp))
    L.append("\n### Top 氢键（占有率）\n")
    for t in tags:
        df = data["hbond_pairs"].get(t)
        if df is not None and len(df):
            L.append("**%s**\n\n%s\n" % (t, _table(df.head(8))))
    L.append("\n### Top 盐桥（占有率）\n")
    for t in tags:
        df = data["salt_pairs"].get(t)
        if df is not None and len(df):
            L.append("**%s**\n\n%s\n" % (t, _table(df.head(8))))
    L.append("_肽-水氢键需要含水的原始轨迹；当前 CSV 为肽内氢键。_\n")

    # 8
    L.append("## 8. 二级结构（DSSP 八类原始分类）\n")
    if any(v is not None for v in data["dssp"].values()):
        L.append("| 结构类型 | " + " | ".join(data["dssp"].keys()) + " |\n")
        L.append("|" + "---|" * (len(data["dssp"]) + 1) + "\n")
        for code, name in SS_ORDER:
            vals = []
            for t in data["dssp"]:
                df = data["dssp"][t]
                try:
                    vals.append("%.2f" % float(df.iloc[0].get(code, float("nan"))))
                except Exception:
                    vals.append("—")
            L.append("| %s | " % name + " | ".join(vals) + " |\n")
    else:
        L.append("_（未计算）_\n")
    st0 = data.get("structure") or {}
    if st0:
        d0 = st0.get("initial_dssp") or {}
        L.append("\n**初始结构 DSSP**：%s。\n" % (
            "；".join("%s %.2f%%" % (k, v) for k, v in d0.items()) or "未计算"))
        beta0 = (d0.get("E", 0.0) or 0.0) + (d0.get("B", 0.0) or 0.0)
        L.append("初始结构 β(E+B)=%.2f%%。轨迹中的 β 比例必须与这个起点同时解释；"
                 "不能把“初始直链 0%% → 轨迹少量 β”外推成实验样品的 16.7%%/28%%。\n" % beta0)
    if data.get("cd"):
        L.append("\n**CD 对照**：实验 β 拟合值为 %s%%，且应同时参考拟合方法、参考集与聚集状态；"
                 "该数值不能与上表 DSSP 百分比相减。\n" % (
                     data["cd"].get("beta_pct") if data["cd"].get("beta_pct") is not None else "未提供"))
    L.append("\n> 注意：DSSP 的 `Bend(B)` 是弯曲，不是 β-折叠(E)。本报告不把 B 汇总进 E。\n")

    # 9
    L.append("## 9. 结构叠合与聚类\n")
    for t in tags:
        df = data["cluster"].get(t)
        if df is None or not len(df):
            L.append("- %s：未计算\n" % t)
            continue
        big = df.sort_values("size", ascending=False).iloc[0]
        L.append("- **%s**：%d 个簇；最大簇 %d（%.1f%%），代表结构 `%s`\n" % (
            t, len(df), int(big["size"]), 100 * float(big["fraction"]), big.get("pdb", "")))
        dd = data["disp"].get(t)
        if dd is not None and len(dd):
            top = dd.sort_values("mean_displacement_A", ascending=False).head(3)
            L.append("  - 平均位移最大残基：%s\n" % "；".join(
                "%s%d %.2f Å" % (r.resname, int(r.resid), r.mean_displacement_A)
                for _, r in top.iterrows()))
    L.append("")

    # 10
    L.append("## 10. 表面静电\n")
    for t in tags:
        df = data["estat"].get(t)
        if df is None or not len(df):
            L.append("- %s：未计算\n" % t)
            continue
        lo, hi = df["potential_kcal_mol_e"].min(), df["potential_kcal_mol_e"].max()
        top = df.reindex(df["potential_kcal_mol_e"].abs().sort_values(ascending=False).index).head(3)
        L.append("- **%s**：%d 个残基，范围 %.2f–%.2f kcal/mol/e；绝对值最大：%s\n" % (
            t, len(df), lo, hi,
            "；".join("%s%d %.2f" % (r.resname, int(r.resid), r.potential_kcal_mol_e)
                     for _, r in top.iterrows())))
        ap = data["apbs"].get(t) or {}
        if ap:
            if ap.get("ran"):
                L.append("  - APBS：已完成 %d 帧严格计算\n" % ap.get("frames", 0))
            else:
                L.append("  - APBS：**未运行**（%s）；以上为 Debye-Hückel 轻量近似\n"
                         % (ap.get("reason") or "工具不可用"))
    L.append("")

    # 11
    L.append("## 11. 压力 / 力学响应\n")
    if data["rates"] is not None and len(data["rates"]):
        L.append("事件必须持续 ≥1 ns；无事件轨迹按总观察时间删失。不同事件类型分别统计。\n\n")
        L.append("| 事件类型 | 力 (pN) | 重复数 | 总时长 (ns) | 事件 | 删失轨迹 | 速率 (1/ns) | 速率上限 (1/ns) |\n")
        L.append("|---|---|---|---|---|---|---|---|\n")
        sort_cols = [c for c in ("event_type", "force_pN") if c in data["rates"].columns]
        for _, r in data["rates"].sort_values(sort_cols).iterrows():
            L.append("| %s | %.4g | %d | %.1f | %d | %s | %.4g | %.4g |\n" % (
                r.get("event_type", "legacy_transition"), r.force_pN, r.n_reps,
                r.total_ns, r.n_events, r.get("censored_reps", "—"),
                r.rate_per_ns, r.get("rate_upper_per_ns", float("nan"))))
        bell_all = data["bell"] or {}
        fits = data.get("fits") or {}
        if fits:
            L.append("\n### 11.1 分事件类型的拟合与不确定度\n")
            for etype, f in fits.items():
                L.append("**%s**：%s。\n" % (etype, f.get("reason") or ""))
                b = f.get("bell") or {}
                if b:
                    ci = (b.get("ci95") or {}).get("dx_nm")
                    if ci:
                        L.append("- Bell：Δx‡ = %.3f nm（95%% CI %.3f–%.3f），R² = %s。\n" % (
                            b.get("dx_nm"), ci[0], ci[1], b.get("r2")))
                    else:
                        L.append("- Bell：点估计 Δx‡ = %.3f nm；自由度不足，无法给参数置信区间，"
                                 "该点估计不用于外推。\n" % b.get("dx_nm"))
                d = f.get("dhs") or {}
                if d:
                    if d.get("status") == "ok":
                        p = d.get("parameters") or {}
                        L.append("- DHS：k0=%.4g 1/ns，ΔG‡=%.2f kJ/mol，Δx‡=%.3f nm，R²=%s。\n" % (
                            p.get("k0_per_ns", float("nan")), p.get("dG_kJ_mol", float("nan")),
                            p.get("dx_nm", float("nan")), d.get("r2")))
                    else:
                        L.append("- DHS：**%s**（%s）。\n" % (d.get("status"), d.get("reason") or ""))
            sv = data.get("survival")
            if sv is not None and len(sv):
                L.append("\n### 11.2 生存曲线（Kaplan–Meier）\n")
                L.append("每个力/事件类型给出首个持续事件时间的 Kaplan–Meier 估计；"
                         "无事件轨迹不是“没问题”，而是在观察末点删失。完整曲线见 "
                         "`05_analysis/data/force_scan_survival.csv`。\n")
        elif bell_all.get("go"):
            b = bell_all.get("bell") or {}
            ci = (b.get("ci95") or {}).get("dx_nm")
            L.append("\n**Bell 拟合**：Δx‡ = %.3f nm%s，R² = %.3f。\n" % (
                b.get("dx_nm", 0),
                ("（95%% CI %.3f–%.3f）" % (ci[0], ci[1])) if ci else "（无参数 CI）",
                b.get("r2", 0)))
        else:
            L.append("\n**判定：NO-GO**。%s\n" % (bell_all.get("reason") or
                     "未观察到足够转变事件；不拟合外推，只给速率上限。"))
        if data.get("decision_md"):
            L.append("\n" + data["decision_md"] + "\n")
    else:
        L.append("_本批次没有恒力（pull）条件，或力扫描分析尚未运行。_\n")
    L.append("""
> 机械恒力是加速实验：`200–2000 pN` 不是生理力。Bell 模型只用于“转变速率”的外推，
> 不对 SASA 等连续量做线性外推；外推跨 4–5 个数量级时只能写趋势/数量级/上限。
""")

    # 12 多拷贝与寡聚体（v1.6）
    sm = data.get("system_meta") or {}
    copies = int(sm.get("copies") or 1)
    L.append("## 12. 多拷贝与寡聚体\n")
    if copies > 1:
        L.append("| 项 | 值 |\n|---|---|\n")
        L.append("| 肽链拷贝数 N | **%d** |\n" % copies)
        L.append("| 装配方式 | %s |\n" % (sm.get("arrangement") or "—"))
        L.append("| 装配种子 | %s |\n" % (sm.get("assembly_seed") or "—"))
        L.append("| 每链原子 / 残基 | %s / %s |\n" % (
            sm.get("atoms_per_copy") or "—", sm.get("residues_per_copy") or "—"))
        box = sm.get("box_nm") or []
        L.append("| 盒子 (nm) | %s |\n" % (
            " × ".join("%.2f" % float(v) for v in box) if len(box) == 3 else "—"))
        L.append("| 等效浓度 | **%.3f mM** |\n" % float(sm.get("effective_conc_mM") or 0))
        L.append("| 链间最小重原子间距 | %s nm |\n" % (
            sm.get("min_observed_sep_nm") if sm.get("min_observed_sep_nm") is not None else "—"))
        if sm.get("actual_sheet_spacing_nm"):
            L.append("| 实际片层间距 | %.3f nm（近似预装配，需 EM 弛豫） |\n"
                     % float(sm["actual_sheet_spacing_nm"]))
        cd_conc = (data.get("cd") or {}).get("concentration_mM")
        if cd_conc:
            ratio = float(sm.get("effective_conc_mM") or 0) / float(cd_conc)
            L.append("\n> **浓度口径**：本体系等效浓度约 %.3f mM；CD 登记浓度约 %.4g mM；"
                     "两者相差约 **%.0f 倍**。本报告的结论只适用于“高浓度寡聚体模型”，"
                     "不能声称复现了 CD 的 µM 级实验浓度。\n"
                     % (float(sm.get("effective_conc_mM") or 0), float(cd_conc), ratio))
        else:
            L.append("\n> **浓度口径**：本体系等效浓度约 %.3f mM。CD 的样品浓度未在报告中登记；"
                     "若 CD 是 µM 级，多拷贝体系属于高浓度模型，不能直接等同实验浓度。\n"
                     % float(sm.get("effective_conc_mM") or 0))
        L.append("### 12.1 β 含量（E 与 B+E 两种口径并列）\n")
        for t in tags:
            b = data["beta"].get(t)
            if b is None:
                L.append("- %s：未计算 β 汇总\n" % t)
                continue
            L.append("\n**%s**\n\n" % t)
            L.append(_table(b))
        L.append("\n> `E` 是严格 DSSP 的扩展 β 链；`B` 是孤立 β-桥；"
                 "`B+E` 是 CDNN 一类拟合的常用口径。报告不把 `Bend(S)` 当 β。\n")
        L.append("### 12.2 逐链指标\n")
        for t in tags:
            cs = data["chains"].get(t)
            if cs is None:
                continue
            L.append("- **%s**：RMSD %.2f ± %.2f Å，Rg %.2f ± %.2f Å，"
                     "总 SASA %.0f ± %.0f Å²（逐链均值±SD 的帧均值）\n" % (
                         t, cs["rmsd_mean_A"].mean(), cs["rmsd_std_A"].mean(),
                         cs["rg_mean_A"].mean(), cs["rg_std_A"].mean(),
                         cs["sasa_total_mean_A2"].mean(), cs["sasa_total_std_A2"].mean()))
        L.append("\n### 12.3 链间接触（Cα–Cα < 0.8 nm）\n")
        for t in tags:
            s = data["interchain_summary"].get(t)
            if s is None or len(s) == 0:
                L.append("- %s：未计算（可能是单链或分析未运行）\n" % t)
                continue
            d = {str(r["metric"]): r for _, r in s.iterrows()}
            def _m(key, field):
                return d.get(key, {}).get(field, float("nan"))
            def _int_m(key, field):
                v = _m(key, field)
                return int(v) if pd.notna(v) else 0
            L.append("- **%s**：平均接触对数 %.2f（最大 %d），"
                     "平均接触链数 %.2f（最大 %d），最大连通簇 %d 条链\n" % (
                         t, _m("n_contacts", "mean"), _int_m("n_contacts", "max"),
                         _m("n_contacting_chains", "mean"),
                         _int_m("n_contacting_chains", "max"),
                         _int_m("largest_cluster", "max")))
        L.append("\n> 链间接触用 Cα–Cα 距离做快速代理，只回答“链有没有靠近”，"
                 "不等同于氢键、β-片层或结合自由能；片层模式是“已聚集”阳性对照，"
                 "不能用来证明 β 自发形成。\n")
    else:
        L.append("_本批次为单链体系（copies=1），本章不适用。_\n")
    L.append("")

    # 13 副本交换（REMD）
    remd = data.get("remd") or {}
    L.append("## 13. 副本交换（REMD）\n")
    if remd.get("enabled"):
        temps = []
        try:
            import remd as remdmod
            temps = remdmod.temperature_ladder(
                remd.get("tmin", 298.15), remd.get("tmax", 380.0),
                remd.get("replicas", 16), remd.get("ladder", "geometric"))
        except Exception:
            temps = []
        L.append("| 项 | 值 |\n|---|---|\n")
        L.append("| 温度副本数 | %s |\n" % remd.get("replicas"))
        L.append("| 温度阶梯 (K) | %s |\n" % (
            " / ".join("%g" % t for t in temps) if temps else "未记录"))
        L.append("| 交换间隔 | %s ps |\n" % remd.get("exchange_ps"))
        L.append("| 系综 | %s |\n" % remd.get("ensemble"))
        L.append("| 逐温度平衡 | NVT %s ps + NPT %s ps |\n" % (
            remd.get("equil_nvt_ps"), remd.get("equil_npt_ps")))
        ex = data.get("remd_exchange") or {}
        L.append("\n### 13.1 交换接受率\n")
        if ex.get("acceptance") is not None:
            L.append("- 平均接受率（1 − 平均对角）：**%.1f%%**；"
                     "解析到 %d 个交换步；来源：%s。\n" % (
                         100.0 * float(ex["acceptance"]), int(ex.get("events") or 0),
                         ex.get("source") or "—"))
            pt = ex.get("per_temperature") or {}
            if pt:
                L.append("\n| 温度 (K) | 接受率 | 交换步数 |\n|---|---|---|\n")
                for k in sorted(pt, key=lambda x: float(x)):
                    r = pt[k]
                    if r.get("acceptance") is None:
                        continue
                    L.append("| %s | %.1f%% | %d |\n" % (
                        k, 100.0 * float(r["acceptance"]), int(r.get("events") or 0)))
            if float(ex["acceptance"]) < 0.20:
                L.append("\n> **接受率低于 20%**：当前温度阶梯的交换效率不足。"
                         "建议增加副本数（如 16）或降低最高温度；不要把低接受率下的"
                         "“高温帮助采样”当成已经实现。\n")
        else:
            L.append("_日志未记录可解析的交换转移矩阵；不编造接受率。_\n")
        L.append("### 13.2 逐温度 β 含量\n")
        rows = []
        for t in all_tags:
            b = data["beta"].get(t)
            if b is None or len(b) == 0:
                continue
            pooled = b[b["scope"] == "pooled"]
            if len(pooled) == 0:
                continue
            r = pooled.iloc[0]
            m = re.search(r"_T(\d+p?\d*)$", t)
            temp = m.group(1).replace("p", ".") if m else "—"
            rows.append((t, temp, float(r.get("E_percent") or 0),
                         float(r.get("B_percent") or 0),
                         float(r.get("beta_percent") or 0)))
        if rows:
            L.append("| 轨迹 | 温度 (K) | E (%) | B (%) | B+E (%) |\n|---|---|---|---|---|\n")
            for t, temp, e, b, be in rows:
                L.append("| %s | %s | %.2f | %.2f | %.2f |\n" % (t, temp, e, b, be))
        else:
            L.append("_没有逐温度 β 汇总（可能分析尚未覆盖温度副本）。_\n")
        L.append("\n> **口径提醒**：温度副本不是独立重复，不能跨温度算 95% CI / p 值；"
                 "高温副本不是实验条件，只用于帮助低温副本采样。"
                 "与 CD 对比时只使用最低温副本的系综，并明确它是“高浓度寡聚体模型”。\n")
    else:
        L.append("_本批次未启用 REMD。_\n")
    L.append("")

    # 14
    reps = meta.get("replicas") or "—"
    L.append("## 14. 统计与样本量、局限性、结论\n")
    L.append("- 分析轨迹数：**%d**；每条条件的重复数：**%s**。" % (len(tags), reps))
    rs = data.get("rep_stats") or {}
    rconds = rs.get("conditions") or {}
    if rconds:
        L.append("\n| 条件 | n | Y702 SASA 均值±SD (Å²) | 95% CI | β(E+B) 均值±SD (%) | RMSD 均值±SD (Å) | 统计口径 |\n")
        L.append("|---|---|---|---|---|---|---|\n")
        for slug, item in rconds.items():
            met = item.get("metrics") or {}
            def cell(key):
                x = met.get(key) or {}
                if x.get("mean") is None:
                    return "—"
                return ("%.2f ± %.2f" % (x["mean"], x.get("sd"))
                        if x.get("sd") is not None else "%.2f" % x["mean"])
            sasa = met.get("y702_sasa_A2") or {}
            ci = ("%.2f–%.2f" % tuple(sasa["ci95"])) if sasa.get("ci95") else "不适用"
            L.append("| %s | %s | %s | %s | %s | %s | %s |\n" % (
                item.get("tag") or slug, item.get("n_reps"), cell("y702_sasa_A2"), ci,
                cell("beta_pct"), cell("rmsd_A"),
                (met.get("y702_sasa_A2") or {}).get("inference") or "—"))
        dv = rs.get("deltas_vs_baseline") or {}
        if dv.get("comparisons"):
            L.append("\n以 **%s** 为基准的差值（仅描述，不把差值自动当因果）：\n" % dv.get("baseline_slug"))
            for slug, item in dv["comparisons"].items():
                bits = []
                for key, d in item.items():
                    bits.append("%s Δ=%+.3g（%s）" % (key, d.get("difference"), d.get("inference")))
                L.append("- %s：%s\n" % (slug, "；".join(bits)))
    L.append("- 每个条件只有 2 条重复时只报告个体轨迹与均值±SD，**不给 95% CI、不做 p 值**；"
             "≥3 条独立重复才用 t 分布给区间。")
    L.append("- ITIM-2（700–710）在 AlphaFold 预测中 pLDDT 约 36，属内在无序区；"
             "二级结构占比是系综统计量，不代表稳定折叠。")
    L.append("- `1.0 vs 1.16 bar` 是阴性对照；单轴 xy/z 压差 <100 bar 同样大概率不可分辨。")
    L.append("- 力扫描按事件类型分别做生存分析；未达到 ≥5 次事件/≥2 档只给速率上限。"
             "Bell 参数 CI 至少需要 3 个有效力档；DHS 至少需要 4 个有效力档。")
    L.append("- 表面静电的全体帧结果是 Debye-Hückel 近似；APBS 只算代表帧，"
             "两者不能混为同一个精度。")
    L.append("- 当前**不能**据此断言“β 缺失是初始结构/力场/采样/聚集中的某一个原因”；"
             "需要结构诊断批次（直链、AlphaFold、α-螺旋、β-发夹同序列对照）逐项排除。")
    L.append("- **REMD**：已实现温度阶梯、`-multidir/-replex` 调度、交换接受率与逐温度分析；"
             "但必须有带外部 MPI 的 GROMACS。当前 nompi 构建会被明确拒绝，不会假装跑起来。")
    L.append("- **多拷贝**：已实现同序列 2–16 条链的随机分散/近似片层装配；"
             "不同序列的多链复合物、链间自由能面仍未实现。")
    L.append("- 仍未自动实现：metadynamics/umbrella sampling、HPC/远程队列、"
             "CD 原始谱自动反卷积或把 CD 作为模拟约束。")
    L.append("")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return out_path
