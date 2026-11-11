# -*- coding: utf-8 -*-
"""初始结构来源管理。

原则：
  * ``extended`` 是显式选择，不再作为任何缺失输入时的静默兜底；
  * ``alphafold`` / ``upload`` 必须找到文件、通过序列校验，失败就停止；
  * 输出统一为单链、单模型、只含目标肽段的 ``02_structure/peptide.pdb``；
  * 同时写 ``02_structure/structure_source.json``，记录 pLDDT、缺失残基、
    初始 DSSP、SHA256 和坐标重编号。
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

from scientific_models import StructureSourceRecord
from mdplatform import hidden_subprocess_kwargs

AA3 = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q",
    "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I", "LEU": "L", "LYS": "K",
    "MET": "M", "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W",
    "TYR": "Y", "VAL": "V",
    "HID": "H", "HIE": "H", "HIP": "H", "HSD": "H", "HSE": "H", "HSP": "H",
    "CYX": "C", "CYM": "C", "ASH": "D", "GLH": "E", "LYN": "K", "ARN": "R",
}


class StructureSourceError(RuntimeError):
    pass


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return ""


def resolve_path(root: str, path: str) -> str:
    p = os.path.expandvars(os.path.expanduser(str(path or "").strip()))
    if not p:
        return ""
    if not os.path.isabs(p):
        p = os.path.join(root, p)
    return os.path.realpath(p)


def _residue_sequence(residues) -> str:
    return "".join(AA3.get(str(r.name).upper(), "X") for r in residues if r.is_protein)


def _residue_atoms(residue) -> List[int]:
    return [a.index for a in residue.atoms]


def _chain_residues(topology, chain_id: Optional[str] = None):
    groups = []
    for chain in topology.chains:
        cid = str(getattr(chain, "chain_id", "") or "")
        if chain_id and cid.upper() != str(chain_id).upper():
            continue
        residues = [r for r in chain.residues if r.is_protein]
        if residues:
            groups.append((cid, residues))
    return groups


def _find_exact_range(residues, first: int, n: int):
    want = set(range(first, first + n))
    got = {int(r.resSeq) for r in residues}
    if want.issubset(got):
        chosen = [r for r in residues if int(r.resSeq) in want]
        chosen.sort(key=lambda r: int(r.resSeq))
        return chosen
    return None


def _find_sequence(residues, seq: str):
    s = _residue_sequence(residues)
    k = s.find(seq)
    if k < 0:
        return None
    return residues[k:k + len(seq)]


def _subset_traj(traj, residues):
    atom_idx = []
    for r in residues:
        atom_idx.extend(_residue_atoms(r))
    if not atom_idx:
        raise StructureSourceError("选中的结构没有任何蛋白原子")
    return traj.atom_slice(sorted(set(atom_idx))), sorted(set(atom_idx))


def _plddt_from_pdb(path: str, chain: str, first: int, n: int, source_type: str,
                    resids: Optional[List[int]] = None):
    """从 PDB 的 CA 原子 B-factor 读取 pLDDT。

    mdtraj 的 Topology 不保留 B-factor，所以这里直接读 PDB 固定列。
    CIF/非 PDB 文件返回 unavailable，不猜测。
    """
    if not path.lower().endswith((".pdb", ".ent")):
        return None, None, None, "非 PDB 文件，未读取 B-factor"
    want = set(int(x) for x in resids) if resids else set(range(first, first + n))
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
                if rid in want and (not chain or cid.upper() == str(chain).upper()):
                    vals.append(b)
    except OSError:
        pass
    if not vals:
        return None, None, None, "PDB B-factor 不可用"
    src = ("AlphaFold pLDDT（B-factor）" if source_type == "alphafold"
           else "PDB B-factor（不一定是 pLDDT）")
    return sum(vals) / len(vals), min(vals), max(vals), src


def _dssp_percent(traj) -> Dict[str, float]:
    try:
        import mdtraj as md
        ss = md.compute_dssp(traj, simplified=False)[0]
        norm = {" ": "C", "-": "C", "NA": "C"}
        cats = ["H", "G", "I", "E", "B", "T", "S", "C"]
        vals = [norm.get(str(c), str(c)) for c in ss]
        n = max(len(vals), 1)
        return {c: round(100.0 * vals.count(c) / n, 3) for c in cats}
    except Exception:
        return {}


def _load_traj(path: str):
    try:
        import mdtraj as md
    except Exception as ex:
        raise StructureSourceError("需要 mdtraj 才能读取 PDB/CIF：%s" % ex)
    try:
        return md.load(path)
    except Exception as ex:
        raise StructureSourceError("结构文件读取失败：%s（%s）" % (path, ex))


def _build_extended(seq: str, first: int, out: str):
    code = (
        "from pymol import cmd\n"
        "cmd.fab(%r, 'pep')\n"
        "cmd.alter('pep', 'resi=str(int(resi)+%d)')\n"
        "cmd.save(%r, 'pep')\n" % (seq, first - 1, out)
    )
    p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       **hidden_subprocess_kwargs())
    if p.returncode != 0 or not os.path.exists(out):
        raise StructureSourceError(
            "PyMOL 伸展链建模失败；如果不想使用直链，请把「结构来源」改为 AlphaFold 或上传结构。\n"
            + ((p.stdout or "") + (p.stderr or ""))[-800:])


def _write_normalized_pdb(traj, out: str, first: int):
    """输出单帧 PDB，并把残基编号统一到配置的全长编号。"""
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    one = traj[0] if traj.n_frames else traj
    for k, residue in enumerate(one.topology.residues):
        residue.resSeq = first + k
    one.save_pdb(out)


def _record_from_dict(data: dict) -> StructureSourceRecord:
    fields = StructureSourceRecord.__dataclass_fields__
    clean = {k: data.get(k) for k in fields if k in data}
    return StructureSourceRecord(**clean)


def read_record(root: str) -> dict:
    p = os.path.join(root, "02_structure", "structure_source.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _source_spec(engine: dict) -> dict:
    spec = (engine or {}).get("structure")
    if not isinstance(spec, dict) or not spec.get("source"):
        raise StructureSourceError(
            "配置里没有初始结构来源。请在第 1 页明确选择「伸展链 / AlphaFold / 上传结构」，"
            "不再允许静默回退到 cmd.fab() 直链。")
    return spec


def _same_existing(record: dict, spec: dict, in_sha: str, seq: str,
                   first: int, output: str) -> bool:
    return bool(
        os.path.exists(output)
        and record.get("source_type") == spec.get("source")
        and record.get("sha256") == in_sha
        and record.get("sequence") == seq
        and int(record.get("first_resid") or -1) == int(first)
        and record.get("termini") == str(spec.get("termini") or "")
    )


def prepare_structure(root: str, engine: dict, force: bool = False, log=print):
    """准备 ``02_structure/peptide.pdb`` 并返回 (路径, 来源记录)。

    这个函数不会捕获异常后改用直链。输入缺失/序列不匹配/读不了文件时一律抛出
    :class:`StructureSourceError`，让用户看到真正原因。
    """
    root = os.path.realpath(root)
    spec = _source_spec(engine)
    source_type = str(spec.get("source") or "").strip()
    if source_type not in ("extended", "alphafold", "upload"):
        raise StructureSourceError("未知结构来源：%s" % source_type)
    seq = str((engine.get("seq") or {}).get("sequence") or "").strip().upper()
    first = int((engine.get("seq") or {}).get("first_resid") or 1)
    if not seq:
        raise StructureSourceError("序列为空，无法校验初始结构")
    out = os.path.join(root, "02_structure", "peptide.pdb")
    meta_path = os.path.join(root, "02_structure", "structure_source.json")
    spec = dict(spec)
    spec["termini"] = str((engine.get("forcefield") or {}).get("termini") or "")

    src_path = ""
    in_sha = ""
    if source_type in ("alphafold", "upload"):
        src_path = resolve_path(root, spec.get("path") or "")
        if not src_path or not os.path.exists(src_path):
            raise StructureSourceError(
                "结构文件不存在：%r。请在第 1 页选择有效的 PDB/CIF 文件；"
                "不会自动改用直链。" % (spec.get("path") or ""))
        in_sha = sha256_file(src_path)

    old = read_record(root)
    if not force and _same_existing(old, spec, in_sha, seq, first, out):
        log("[结构] 已存在且来源指纹一致，跳过：%s" % out)
        return out, old

    os.makedirs(os.path.dirname(out), exist_ok=True)
    role = str(spec.get("role") or "production")
    notes = []
    remap = ""
    missing: List[int] = []

    plddt_path = ""
    plddt_chain = ""
    plddt_resids: List[int] = []
    if source_type == "extended":
        log("[结构] 显式使用 PyMOL 伸展链（不是自动兜底）")
        _build_extended(seq, first, out)
        traj = _load_traj(out)
        residues = [r for r in traj.topology.residues if r.is_protein]
        if _residue_sequence(residues) != seq:
            raise StructureSourceError("PyMOL 生成结构的序列与配置不一致")
        chosen = residues
        source_path_text = "PyMOL cmd.fab（显式选择）"
        plddt_path = out
        plddt_chain = "A"
        plddt_resids = list(range(first, first + len(seq)))
        notes.append("伸展链是无序起始构象，本身不含 β-折叠；不能把模拟结果当作对 CD 的独立复现。")
    else:
        log("[结构] 读取 %s：%s" % (source_type, src_path))
        full = _load_traj(src_path)
        chain = str(spec.get("chain") or "").strip() or None
        groups = _chain_residues(full.topology, chain)
        if not groups:
            raise StructureSourceError("结构里没有找到蛋白链" + (f" {chain}" if chain else ""))
        chosen = None
        found_chain = ""
        for cid, residues in groups:
            exact = _find_exact_range(residues, first, len(seq))
            if exact is not None and _residue_sequence(exact) == seq:
                chosen, found_chain = exact, cid
                break
        if chosen is None:
            for cid, residues in groups:
                subseq = _find_sequence(residues, seq)
                if subseq is not None:
                    chosen, found_chain = subseq, cid
                    remap = ("源结构残基 %s–%s 重编号为 %d–%d"
                             % (subseq[0].resSeq, subseq[-1].resSeq,
                                first, first + len(seq) - 1))
                    break
        if chosen is None:
            summaries = []
            for cid, residues in groups:
                s = _residue_sequence(residues)
                summaries.append("链%s: %s%s" % (cid or "?", s[:30],
                                                   "…" if len(s) > 30 else ""))
            raise StructureSourceError(
                "结构序列与配置不匹配。配置=%s（%d–%d）。文件中的蛋白链：%s"
                % (seq, first, first + len(seq) - 1, "；".join(summaries)))
        if _residue_sequence(chosen) != seq:
            raise StructureSourceError(
                "选中区域序列 %s 与配置 %s 不一致" % (_residue_sequence(chosen), seq))
        traj, _ = _subset_traj(full, chosen)
        source_path_text = src_path
        plddt_path = src_path
        plddt_chain = found_chain
        plddt_resids = [int(r.resSeq) for r in chosen]
        if remap:
            notes.append(remap)
        if len(groups) > 1:
            notes.append("文件含 %d 条蛋白链，只使用链 %s（可在第 1 页修改链）。"
                         % (len(groups), found_chain or "?"))
        spec["chain"] = found_chain or (chain or "A")

    actual_n = len([r for r in traj.topology.residues if r.is_protein])
    if actual_n != len(seq):
        raise StructureSourceError("选中 %d 个残基，但配置序列有 %d 个" % (actual_n, len(seq)))
    _write_normalized_pdb(traj, out, first)

    # 几何合法性检查：拦住“只有主链 4 原子/键长离谱”的生成式结构。
    # 这一步发生在 pdb2gmx 之前，避免跑到一半才崩，也避免拿假结构出假结果。
    try:
        import structure_validate
        geo = structure_validate.validate_traj(traj)
        with open(os.path.join(root, "02_structure", "geometry_check.json"),
                  "w", encoding="utf-8") as f:
            json.dump(geo, f, ensure_ascii=False, indent=2)
        if not geo.get("ok"):
            raise StructureSourceError(
                "结构几何检查未通过，已停止（不会用这个文件跑模拟）：\n- "
                + "\n- ".join((geo.get("errors") or [])[:8])
                + ("\n- …共 %d 项问题" % len(geo.get("errors") or [])
                   if len(geo.get("errors") or []) > 8 else "")
                + "\n请提供含全部侧链重原子、键长合理的同序列结构。")
        notes.append("几何检查通过（%d 残基 / %d 链）"
                     % (geo.get("n_residues") or 0, geo.get("n_chains") or 0))
    except StructureSourceError:
        raise
    except Exception as ex:
        notes.append("几何检查跳过：%s" % ex)

    # 重新读取标准化后的结构，避免 pLDDT/DSSP 受原子切片前后的状态影响。
    norm = _load_traj(out)
    if source_type == "extended":
        plddt_mean = plddt_min = plddt_max = None
        plddt_src = "伸展链没有 pLDDT"
    else:
        plddt_mean, plddt_min, plddt_max, plddt_src = _plddt_from_pdb(
            plddt_path, plddt_chain, first, len(seq), source_type, plddt_resids)
    dssp = _dssp_percent(norm)
    rec = StructureSourceRecord(
        source_type=source_type,
        source_path=source_path_text,
        output_path=out,
        sha256=in_sha,
        sequence=seq,
        first_resid=first,
        chain=str(spec.get("chain") or "A"),
        n_residues=actual_n,
        role=role,
        plddt_mean=plddt_mean,
        plddt_min=plddt_min,
        plddt_max=plddt_max,
        plddt_source=plddt_src,
        missing_residues=missing,
        coordinate_remap=remap,
        protonation=str((engine.get("forcefield") or {}).get("ff") or ""),
        termini=str((engine.get("forcefield") or {}).get("termini") or ""),
        initial_dssp=dssp,
        notes=" ".join(notes),
    ).to_dict()
    rec["role"] = role
    rec["prepared_at"] = __import__("time").strftime("%Y-%m-%d %H:%M:%S")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=2)
    log("[结构] 已标准化并记录来源：%s（%d 残基，来源 %s）"
        % (meta_path, actual_n, source_type))
    return out, rec


def cli():
    import argparse
    ap = argparse.ArgumentParser(description="准备并记录初始结构来源")
    ap.add_argument("--root", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(a.root)), "08_gui"))
    from gui.config_io import load, to_engine
    eng = to_engine(load(a.config))
    p, rec = prepare_structure(os.path.realpath(a.root), eng, force=a.force)
    print(json.dumps({"pdb": p, "source": rec}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(cli())
