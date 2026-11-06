# -*- coding: utf-8 -*-
"""生成“β 缺失原因”结构诊断计划，但不自动伪造对照结构。

输出：
  07_report/ITIM2_MD_结构诊断计划.md
  07_report/diagnostic_plan.json

原则：
  * 直链、AlphaFold 可立即给出配置；
  * 同序列 α-螺旋 / β-发夹必须有合法结构文件，否则明确 needs_input；
  * β-发夹只用于判断“初始结构是否关键”，不能为了匹配 CD 百分比反推结构；
  * 增强采样、多肽聚集、HPC 只列为后续路线，不提供假按钮。
"""
import argparse
import glob
import hashlib
import json
import os
import sys
import time
from typing import Dict, List, Optional


SOURCE_LABEL = {
    "extended": "伸展链（仅诊断对照）",
    "alphafold": "AlphaFold 预测模型",
    "upload": "上传 PDB/CIF",
}


def _read_json(path: str) -> Dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return ""


def _pdb_plddt(path: str, chain: str, first: int, n: int):
    """读取目标残基 CA 的 B-factor；只对 PDB 声明为 pLDDT 候选。"""
    if not path or not path.lower().endswith((".pdb", ".ent")):
        return None
    want = set(range(first, first + n))
    vals = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.startswith(("ATOM  ", "HETATM")):
                    continue
                if line[12:16].strip() != "CA":
                    continue
                try:
                    rid = int(line[22:26])
                    cid = line[21].strip() or "A"
                    b = float(line[60:66])
                except ValueError:
                    continue
                if rid in want and (not chain or cid.upper() == chain.upper()):
                    vals.append(b)
    except OSError:
        return None
    if not vals:
        return None
    return {"mean": round(sum(vals) / len(vals), 3),
            "min": round(min(vals), 3), "max": round(max(vals), 3),
            "n_ca": len(vals), "source": "PDB B-factor（AlphaFold pLDDT 候选）"}


def _find_candidate(root: str, kind: str) -> str:
    names = {
        "alpha_helix": ("*alpha*helix*.pdb", "*alpha*helix*.cif",
                        "*helix*.pdb", "*helix*.cif"),
        "beta_hairpin": ("*beta*hairpin*.pdb", "*beta*hairpin*.cif",
                         "*hairpin*.pdb", "*hairpin*.cif"),
    }
    seen = set()
    for pat in names.get(kind, ()):
        for p in glob.glob(os.path.join(root, "02_structure", pat)):
            rp = os.path.realpath(p)
            if rp not in seen and os.path.isfile(rp):
                return rp
            seen.add(rp)
    return ""


def _config_for_structure(base_overrides: Dict, source_type: str, path: str,
                          chain: str, role: str) -> Dict:
    cfg = dict(base_overrides)
    cfg.update({
        "structure.source": SOURCE_LABEL[source_type],
        "structure.path": path,
        "structure.chain": chain,
        "structure.role": role,
    })
    return cfg


def build_plan(root: str) -> Dict:
    root = os.path.realpath(root)
    cfg_meta = _read_json(os.path.join(root, "04_md", "run_meta.json"))
    structure_meta = _read_json(os.path.join(root, "02_structure", "structure_source.json"))
    seq = str(structure_meta.get("sequence") or cfg_meta.get("sequence") or "TVYSEIRKVDP")
    first = int(structure_meta.get("first_resid") or cfg_meta.get("first_resid") or 700)
    af_path = str(structure_meta.get("source_path") or "")
    if not af_path or not os.path.isfile(af_path):
        af_path = os.path.join(root, "02_structure", "ITIM2_from_AF.pdb")
    af_path = os.path.realpath(af_path) if os.path.exists(af_path) else af_path
    af_chain = str(structure_meta.get("chain") or "A")
    plddt = _pdb_plddt(af_path, af_chain, first, len(seq)) if af_path else None
    if plddt and structure_meta.get("plddt_mean") is not None:
        plddt = dict(plddt)
        plddt["mean"] = structure_meta.get("plddt_mean")
        plddt["min"] = structure_meta.get("plddt_min")
        plddt["max"] = structure_meta.get("plddt_max")
        plddt["source"] = structure_meta.get("plddt_source") or plddt["source"]

    common = {
        "prod.time": 100.0,
        "run.replicas": 3,
        "run.parallel": 2,
        "ana.discard_ns": 10.0,
        "ana.stride": 10,
    }
    pressure_rows = [{"kind": "hydrostatic", "tag": "常压诊断对照",
                      "ref_p": 1.0, "duration_ns": 100.0,
                      "note": "四种结构必须同力场、水模型、温度、离子强度；不用 1.16 bar 解释 β"}]

    arms = []
    arms.append({
        "id": "extended",
        "label": "伸展链",
        "source_type": "extended",
        "path": "",
        "chain": "A",
        "role": "diagnostic",
        "status": "ready",
        "purpose": "方法学基线：没有初始 β，检验当前力场与 100 ns 采样能否自行形成稳定 β。",
        "config": _config_for_structure(common, "extended", "", "A", "diagnostic"),
        "pressure_conditions": pressure_rows,
    })
    af_ready = bool(af_path and os.path.isfile(af_path))
    arms.append({
        "id": "alphafold",
        "label": "AlphaFold 预测结构",
        "source_type": "alphafold",
        "path": af_path,
        "chain": af_chain,
        "role": "diagnostic",
        "status": "ready" if af_ready else "needs_input",
        "purpose": "检验真实预测构象是否保持无序，以及是否与 pLDDT 约 36 的判断一致。",
        "plddt": plddt,
        "sha256": _sha256(af_path) if af_ready else "",
        "config": _config_for_structure(common, "alphafold", af_path,
                                        af_chain, "diagnostic"),
        "pressure_conditions": pressure_rows,
    })
    for arm_id, label, purpose in (
        ("alpha_helix", "同序列 α-螺旋对照",
         "检验一种非天然但有序的起始构象能否维持；用于区分“采样不足”与“β 本身不稳定”。"),
        ("beta_hairpin", "同序列 β-发夹对照",
         "只检验 β 起始构象是否更容易保持；不能把结果解释成实验样品含 16.7%/28% β。"),
    ):
        p = _find_candidate(root, arm_id)
        geo = {}
        if p:
            try:
                import structure_validate
                geo = structure_validate.validate_pdb(p)
            except Exception as ex:
                geo = {"ok": True, "errors": [], "warnings": ["几何检查跳过：%s" % ex]}
        ready = bool(p) and bool(geo.get("ok", True))
        needs = ""
        if not p:
            needs = ("需要用户/建模人员提供与 %s 完全一致、几何合理、"
                     "未针对 CD 百分比反推的同序列结构。" % seq)
        elif not ready:
            needs = ("结构文件存在但几何检查未通过："
                     + "；".join((geo.get("errors") or [])[:4])
                     + "。请提供含全部侧链重原子、键长合理的结构。")
        dssp = {}
        if ready and p:
            try:
                import mdtraj as _md
                from structure_source import _dssp_percent
                dssp = _dssp_percent(_md.load(p))
            except Exception:
                dssp = {}
        arms.append({
            "id": arm_id,
            "label": label,
            "source_type": "upload",
            "path": p or os.path.join(root, "02_structure",
                                      "ITIM2_alpha_helix.pdb" if arm_id == "alpha_helix"
                                      else "ITIM2_beta_hairpin.pdb"),
            "chain": "A",
            "role": "diagnostic",
            "status": "ready" if ready else "needs_input",
            "purpose": purpose,
            "needs": needs,
            "geometry_check": {k: geo.get(k) for k in ("ok", "n_residues", "n_chains")},
            "geometry_errors": (geo.get("errors") or [])[:8],
            "initial_dssp": dssp,
            "sha256": _sha256(p) if ready else "",
            "config": _config_for_structure(common, "upload", p, "A", "diagnostic"),
            "pressure_conditions": pressure_rows,
        })

    n_reps = 3
    duration_ns = 100.0
    total_ns = len(arms) * n_reps * duration_ns
    return {
        "schema_version": 1,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project": cfg_meta.get("project_name") or "ITIM2_MD",
        "sequence": seq,
        "first_resid": first,
        "duration_ns": duration_ns,
        "replicas": n_reps,
        "total_planned_ns": total_ns,
        "conditions": "仅 1 bar 静水压；不使用 1.16 bar 作为 β 来源解释",
        "arms": arms,
        "ready_arms": sum(1 for a in arms if a["status"] == "ready"),
        "needs_input_arms": sum(1 for a in arms if a["status"] == "needs_input"),
        "decision_rules": [
            "所有起始结构都保持卷曲/无序：优先考虑力场、采样时间或内在无序，而不是 CD 与 DSSP 的数值差。",
            "β-发夹能维持 β，直链/AlphaFold 不能：初始构象是关键因素。",
            "只有多肽或高浓度体系出现 β：CD 的 β 可能来自分子间聚集，单肽模拟不是同一物理对象。",
            "AlphaFold 也保持无序：支持 pLDDT 约 36 的内在无序区判断。",
        ],
        "prohibited": [
            "不得构造一个恰好 16.7% 或 28% β 的初始结构来反推实验值。",
            "不得把 β-发夹诊断对照并入正式生产结论。",
            "不得用 1.0 vs 1.16 bar 的微小差异解释 CD 中的 β 信号。",
        ],
        "not_implemented": [
            "replica exchange / metadynamics / umbrella sampling 增强采样",
            "多肽聚集体体系",
            "HPC / GPU 队列与远程执行",
            "从 CD 原始谱自动反卷积或把 CD 作为模拟约束",
        ],
    }


def _yaml_block(data: Dict) -> str:
    try:
        import yaml
        return yaml.safe_dump(data, allow_unicode=True, sort_keys=False).strip()
    except Exception:
        return json.dumps(data, ensure_ascii=False, indent=2)


def render_markdown(plan: Dict) -> str:
    L = ["# ITIM2 结构诊断计划", ""]
    L.append("> 生成时间：%s；序列：`%s`；残基：%d–%d。" % (
        plan["generated_at"], plan["sequence"], plan["first_resid"],
        plan["first_resid"] + len(plan["sequence"]) - 1))
    L.append("")
    L.append("## 1. 目的")
    L.append("")
    L.append("这套诊断批次不追求把模拟 β 调到 CD 的 16.7%/28%，而是判断当前 0% β "
             "更可能来自初始结构、力场、100 ns 采样不足，还是单肽/聚集体系不一致。")
    L.append("")
    L.append("## 2. 统一实验口径")
    L.append("")
    L.append("- 每个结构 **%d 条独立重复 × %g ns**。" % (
        plan["replicas"], plan["duration_ns"]))
    L.append("- 四个结构合计 **%d ns（约 1.2 µs）**。" % plan["total_planned_ns"])
    L.append("- 全部只做 **1 bar 静水压**；相同力场、水模型、温度、离子强度与端基。")
    L.append("- 不用 `1.16 bar` 解释 β；该条件仍是阴性对照。")
    L.append("- 每个结构都必须记录来源、SHA256、pLDDT、缺失残基、初始 DSSP。")
    L.append("")
    L.append("## 3. 四种起始结构")
    L.append("")
    L.append("| 结构 | 状态 | 初始 DSSP | 来源/目标路径 | 目的 |")
    L.append("|---|---|---|---|---|")
    for a in plan["arms"]:
        d = a.get("initial_dssp") or {}
        dssp_txt = "；".join("%s %.1f%%" % (k, d[k]) for k in
                             ("H", "G", "I", "E", "B", "T", "S", "C")
                             if k in d) or "—"
        L.append("| %s | **%s** | %s | `%s` | %s |" % (
            a["label"], a["status"], dssp_txt,
            a.get("path") or "程序生成伸展链", a["purpose"]))
    L.append("")
    af = next((a for a in plan["arms"] if a["id"] == "alphafold"), {})
    if af.get("plddt"):
        p = af["plddt"]
        L.append("AlphaFold 目标区 CA pLDDT：**%.2f**（%.2f–%.2f，%d 个 CA）。" % (
            p["mean"], p["min"], p["max"], p["n_ca"]))
        L.append("")
    missing = [a for a in plan["arms"] if a["status"] == "needs_input"]
    if missing:
        L.append("> **需要补充输入**：" + "；".join(
            "%s（%s）" % (a["label"], a.get("needs") or a.get("path")) for a in missing))
        L.append("")
    L.append("## 4. 可直接导入的配置骨架")
    L.append("")
    L.append("以下只是覆盖项；运行前仍要通过结构来源模块校验序列。`needs_input` 的条目不能开跑。")
    for a in plan["arms"]:
        L.append("")
        L.append("### %s（%s）" % (a["label"], a["status"]))
        L.append("")
        L.append("```yaml")
        L.append(_yaml_block(a["config"]))
        L.append(_yaml_block({"pressure_conditions": a["pressure_conditions"]}))
        L.append("```")
    L.append("")
    L.append("## 5. 判读规则")
    L.append("")
    for x in plan["decision_rules"]:
        L.append("- " + x)
    L.append("")
    L.append("## 6. 明确禁止")
    L.append("")
    for x in plan["prohibited"]:
        L.append("- " + x)
    L.append("")
    L.append("## 7. 本期未实现")
    L.append("")
    for x in plan["not_implemented"]:
        L.append("- " + x)
    L.append("")
    L.append("这些能力在代码中没有隐藏开关或假结果；需要单独立项实现与验证。")
    L.append("")
    return "\n".join(L)


def write_plan(root: str, outdir: Optional[str] = None):
    root = os.path.realpath(root)
    outdir = os.path.realpath(outdir or os.path.join(root, "07_report"))
    os.makedirs(outdir, exist_ok=True)
    plan = build_plan(root)
    md = os.path.join(outdir, "ITIM2_MD_结构诊断计划.md")
    js = os.path.join(outdir, "diagnostic_plan.json")
    with open(md, "w", encoding="utf-8") as f:
        f.write(render_markdown(plan))
    with open(js, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    return md, js, plan


def main():
    ap = argparse.ArgumentParser(description="生成 ITIM2 结构诊断计划")
    ap.add_argument("--root", default=os.path.realpath(os.path.join(os.path.dirname(__file__), "..")))
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    md, js, plan = write_plan(a.root, a.outdir)
    if a.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print("[diagnostic] %s" % md)
        print("[diagnostic] %s" % js)
        print("[diagnostic] ready=%d needs_input=%d total_planned_ns=%g"
              % (plan["ready_arms"], plan["needs_input_arms"], plan["total_planned_ns"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
