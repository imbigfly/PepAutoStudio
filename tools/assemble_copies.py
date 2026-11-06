# -*- coding: utf-8 -*-
"""多拷贝体系装配。

把 ``03_system/pep.gro``（pdb2gmx 后的单体，原子顺序与拓扑一致）复制成 N 份，
随机旋转/平移（或按 β 片层预装配），输出：

  * ``complex.gro`` —— 原子顺序 = 单体原子顺序 × N，供 ``[molecules] Protein N`` 使用；
  * ``complex.pdb`` —— 带链 ID A/B/C…，供可视化与逐链分析参考；
  * ``assembly.json`` —— 种子、盒子、等效浓度、最小链间距、每条链的质心/四元数。

设计约束：
  * 不改变单体原子顺序、不增删原子；拓扑仍由单体 pdb2gmx 生成，只把计数改成 N；
  * 随机模式必须通过最小重原子间距检查，放不下就明确报错，不静默重叠；
  * 片层模式是“已聚集”阳性对照，只做近似预装配，必须靠 EM 弛豫，报告里单独标注。
"""
import argparse
import hashlib
import json
import math
import os
import sys

import numpy as np

AVOGADRO = 6.02214076e23
# c(mM) = 1660.5 * N / V(nm^3)  （1 mol/m^3 = 1 mM）
CONC_FACTOR = 1.0 / (AVOGADRO * 1e-27)


class AssemblyError(RuntimeError):
    pass


def effective_concentration_mM(copies, volume_nm3):
    if volume_nm3 <= 0:
        return 0.0
    return CONC_FACTOR * float(copies) / float(volume_nm3)


def box_edge_for_concentration(copies, conc_mM):
    if conc_mM <= 0:
        return 0.0
    return (CONC_FACTOR * float(copies) / float(conc_mM)) ** (1.0 / 3.0)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------ gro 读写
def read_gro(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    if len(lines) < 3:
        raise AssemblyError("不是有效的 .gro 文件：%s" % path)
    n = int(lines[1].strip())
    if len(lines) < n + 3:
        raise AssemblyError(" .gro 原子数与文件行数不一致：%s" % path)
    atoms = []
    for ln in lines[2:2 + n]:
        try:
            atoms.append({
                "resnr": int(ln[0:5]),
                "resname": ln[5:10],
                "atomname": ln[10:15].strip().rjust(5),
                "x": float(ln[20:28]),
                "y": float(ln[28:36]),
                "z": float(ln[36:44]),
            })
        except (ValueError, IndexError) as ex:
            raise AssemblyError("解析 .gro 原子行失败：%r（%s）" % (ln, ex))
    box = [float(x) for x in lines[2 + n].split()[:3]]
    return lines[0], atoms, box


def _residue_blocks(atoms):
    """按连续 resnr 切块，返回 [(resnr, resname, atom_slice)]。"""
    blocks = []
    start = 0
    for i in range(1, len(atoms) + 1):
        if i == len(atoms) or atoms[i]["resnr"] != atoms[start]["resnr"]:
            blocks.append((atoms[start]["resnr"], atoms[start]["resname"],
                           atoms[start:i]))
            start = i
    return blocks


def _fmt_atom(a, atomnr, resnr):
    return "%-5d%-5s%5s%5d%8.3f%8.3f%8.3f" % (
        int(resnr), a["resname"], a["atomname"], int(atomnr),
        a["x"], a["y"], a["z"])


def write_gro(path, title, atoms, box_edge):
    lines = [title, "%5d" % len(atoms)]
    for i, a in enumerate(atoms, 1):
        lines.append(_fmt_atom(a, i, a["resnr"]))
    lines.append("%10.5f%10.5f%10.5f" % (box_edge, box_edge, box_edge))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _chain_id(k):
    if k < 26:
        return chr(ord("A") + k)
    if k < 52:
        return chr(ord("a") + k - 26)
    raise AssemblyError("链数超过 52，PDB 单字符链 ID 不够用")


def _element(atomname):
    name = atomname.strip()
    if not name:
        return ""
    if name[0].isdigit():
        name = name[1:]
    first = name[:1].upper()
    if first in ("H", "C", "N", "O", "S", "P"):
        return first
    return name[:2].capitalize()


def write_pdb(path, atoms, atoms_per_copy, copies):
    lines = ["REMARK    多拷贝体系（由 tools/assemble_copies.py 生成）",
             "REMARK    每条链原子顺序与单体一致；链 ID 仅用于可视化/分析参考"]
    serial = 1
    for c in range(copies):
        cid = _chain_id(c)
        sub = atoms[c * atoms_per_copy:(c + 1) * atoms_per_copy]
        for a in sub:
            lines.append(
                "ATOM  %5d %-4s %-3s %s%4d    %8.3f%8.3f%8.3f  1.00  0.00          %2s"
                % (serial, a["atomname"].strip()[:4], a["resname"].strip()[:3],
                   cid, int(a["resnr"]), a["x"], a["y"], a["z"],
                   _element(a["atomname"])))
            serial += 1
        lines.append("TER")
    lines.append("END")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ------------------------------------------------------------------ 几何
def quat_to_matrix(q):
    q = np.asarray(q, dtype=float)
    q = q / np.linalg.norm(q)
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def random_quat(rng):
    q = rng.normal(size=4)
    if np.linalg.norm(q) < 1e-9:
        q = np.array([1.0, 0.0, 0.0, 0.0])
    return q / np.linalg.norm(q)


def heavy_mask(atoms):
    return np.array([not a["atomname"].strip().upper().startswith("H")
                     for a in atoms], dtype=bool)


def coords(atoms):
    return np.array([[a["x"], a["y"], a["z"]] for a in atoms], dtype=float)


def _principal_axis(xyz):
    """单体最长主轴（用于片层模式把肽链摆成大致平行）。"""
    c = xyz - xyz.mean(axis=0)
    cov = c.T @ c
    vals, vecs = np.linalg.eigh(cov)
    return vecs[:, int(np.argmax(vals))]


def _rotation_to_axis(axis):
    """把 z 轴旋转到给定方向的最小旋转矩阵。"""
    z = np.array([0.0, 0.0, 1.0])
    axis = axis / np.linalg.norm(axis)
    v = np.cross(z, axis)
    s = np.linalg.norm(v)
    if s < 1e-9:
        return np.eye(3) if axis[2] > 0 else np.diag([1.0, -1.0, -1.0])
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx * ((1 - axis @ z) / (s * s))


def _place_random(xyz, heavy, copies, edge, min_sep, rng, max_tries=3000):
    """在立方盒内随机放置 N 份；返回 (每份旋转矩阵, 平移向量, 每条链的坐标)。"""
    lo = min_sep
    hi = edge - min_sep
    if hi <= lo:
        raise AssemblyError(
            "盒子边长 %.2f nm 太小，无法在保持 %.2f nm 链间距的情况下放置 %d 条链"
            % (edge, min_sep, copies))
    heavy_xyz = xyz[heavy]
    placed = []          # list of (rot, trans)
    all_heavy = []       # list of ndarray
    for c in range(copies):
        ok = False
        for _ in range(max_tries):
            rot = quat_to_matrix(random_quat(rng))
            p = xyz @ rot.T
            # 让质心落在盒内，留出链自身半径的余量
            h = p[heavy]
            span = h.max(axis=0) - h.min(axis=0)
            margin = span / 2.0 + 0.05
            if np.any(margin * 2 >= edge):
                raise AssemblyError(
                    "单体尺寸 %.2f nm 与盒子 %.2f nm 不匹配" % (max(span), edge))
            lo = float(np.max(margin) + 0.05)
            hi = float(edge - np.max(margin) - 0.05)
            if hi <= lo:
                raise AssemblyError(
                    "盒子 %.2f nm 太小，单体放入后没有随机摆放空间" % edge)
            target = rng.uniform(lo, hi, size=3)
            trans = target - (h.max(axis=0) + h.min(axis=0)) / 2.0
            hh = h + trans
            if all_heavy:
                ref = np.vstack(all_heavy)
                # 周期性最小镜像
                d = hh[:, None, :] - ref[None, :, :]
                d -= edge * np.round(d / edge)
                d2 = np.einsum("ijk,ijk->ij", d, d)
                if d2.min() < (min_sep - 1e-6) ** 2:
                    continue
            placed.append((rot, trans))
            all_heavy.append(hh)
            ok = True
            break
        if not ok:
            raise AssemblyError(
                "随机装配失败：第 %d 条链在 %d 次尝试内找不到满足 %.2f nm 间距的位置。"
                "请增大盒子（「边界距离 d」）或减小「链间最小间距」。" %
                (c + 1, max_tries, min_sep))
    return placed, all_heavy


def _place_sheet(xyz, heavy, copies, edge, spacing, arrangement, rng):
    """近似 β 片层：主轴对齐 z，链沿 x 排开；反平行时交替翻转 z。"""
    axis = _principal_axis(xyz[heavy])
    base_rot = _rotation_to_axis(axis)
    xyz0 = xyz @ base_rot.T
    h0 = xyz0[heavy]
    span = h0.max(axis=0) - h0.min(axis=0)
    total_x = (copies - 1) * spacing + span[0]
    if total_x > edge - 0.2:
        raise AssemblyError(
            "片层装配放不下：%d 条链 × %.2f nm 间距需要 %.2f nm，盒子只有 %.2f nm。"
            "请增大盒子或减小片层间距。" % (copies, spacing, total_x, edge))
    flip = np.diag([1.0, -1.0, -1.0])   # 绕 x 轴 180°，形成反平行
    placed = []
    all_heavy = []
    for c in range(copies):
        rot = base_rot.copy()
        if arrangement == "antiparallel_sheet" and c % 2 == 1:
            rot = flip @ rot
        p = xyz @ rot.T
        h = p[heavy]
        # 让每条链的质心在 z/y 居中，x 按间距排开
        center = (h.max(axis=0) + h.min(axis=0)) / 2.0
        target_x = (edge - total_x) / 2.0 + span[0] / 2.0 + c * spacing
        trans = np.array([target_x, edge / 2.0, edge / 2.0]) - center
        hh = h + trans
        if all_heavy:
            ref = np.vstack(all_heavy)
            d = hh[:, None, :] - ref[None, :, :]
            d -= edge * np.round(d / edge)
            d2 = np.einsum("ijk,ijk->ij", d, d)
            if d2.min() < 0.12 ** 2:
                raise AssemblyError(
                    "片层装配出现 <0.12 nm 的原子重叠（第 %d 条链）。"
                    "请增大「片层间距」或改用随机分散。" % (c + 1))
        placed.append((rot, trans))
        all_heavy.append(hh)
    return placed, all_heavy


# ------------------------------------------------------------------ 主入口
def assemble(monomer_gro, out_gro, out_pdb, copies=1, arrangement="random",
             seed=2026, min_sep_nm=0.45, sheet_spacing_nm=0.48,
             target_conc_mM=0.0, box_distance_nm=1.0, log=print):
    if copies < 1:
        raise AssemblyError("拷贝数必须 ≥ 1")
    title, atoms, _ = read_gro(monomer_gro)
    atoms_per_copy = len(atoms)
    blocks = _residue_blocks(atoms)
    residues_per_copy = len(blocks)
    xyz = coords(atoms)
    heavy = heavy_mask(atoms)
    if not heavy.any():
        raise AssemblyError("单体里没有重原子，无法装配")

    # 盒子：按目标浓度反推，或按“单体尺寸 + 边界距离”给一个可放置的盒
    conc_note = ""
    span = xyz[heavy].max(axis=0) - xyz[heavy].min(axis=0)
    if target_conc_mM > 0:
        edge = box_edge_for_concentration(copies, target_conc_mM)
        conc_note = "按目标浓度反推"
        if edge <= 2 * min_sep_nm + 0.2:
            raise AssemblyError(
                "目标浓度 %.4g mM 对应的盒子边长只有 %.2f nm，放不下 %d 条链。"
                % (target_conc_mM, edge, copies))
        # 目标浓度盒必须已经包含边界距离；build_system 用 -box 固定尺寸
        box_mode = "target_conc"
    else:
        # 随机与片层共用同一个“按链数放大”的盒子，保证两种装配的浓度可比；
        # 片层只改变初始摆放，不改变体系浓度。
        need = float(np.max(span)) + 2.0 * box_distance_nm
        need = max(need, (copies ** (1.0 / 3.0))
                   * (float(np.max(span)) + 2.0 * min_sep_nm)
                   + 2.0 * box_distance_nm)
        edge = max(need, 3.0)
        box_mode = "auto"
        conc_note = ("按单体尺寸 + 链间间距 + 边界距离给盒；"
                     "随机/片层共用同一盒子，保证浓度可比")

    rng = np.random.default_rng(int(seed))
    placed = None
    all_heavy = None
    actual_spacing = float(sheet_spacing_nm)
    last_err = None
    if arrangement == "random":
        for attempt in range(7):
            try:
                placed, all_heavy = _place_random(xyz, heavy, copies, edge,
                                                  float(min_sep_nm), rng)
                break
            except AssemblyError as ex:
                last_err = ex
                edge *= 1.15
        if placed is None:
            raise AssemblyError(
                "随机装配失败（已自动把盒子放大到 %.1f nm）：%s" % (edge, last_err))
    elif arrangement in ("parallel_sheet", "antiparallel_sheet"):
        # 片层是近似预装配；盒子按链数与间距一次算定，只逐档放大间距避让侧链
        edge = max(edge,
                   (copies - 1) * float(sheet_spacing_nm) + float(span[0])
                   + 2.0 * box_distance_nm,
                   float(span[1]) + 2.0 * box_distance_nm,
                   float(span[2]) + 2.0 * box_distance_nm,
                   3.0)
        for mult in (1.0, 1.2, 1.45, 1.75, 2.1):
            spacing = float(sheet_spacing_nm) * mult
            try:
                placed, all_heavy = _place_sheet(
                    xyz, heavy, copies, edge, spacing, arrangement, rng)
                actual_spacing = spacing
                break
            except AssemblyError as ex:
                last_err = ex
        if placed is None:
            raise AssemblyError(
                "片层装配失败（已尝试把间距放大到 %.2f nm）：%s"
                % (float(sheet_spacing_nm) * 2.1, last_err))
    else:
        raise AssemblyError("未知装配方式：%s" % arrangement)

    # 生成 N 份原子（原子顺序与单体完全一致）
    out_atoms = []
    centers = []
    quats = []
    for c, (rot, trans) in enumerate(placed):
        p = xyz @ rot.T + trans
        centers.append([round(float(v), 4) for v in p[heavy].mean(axis=0)])
        # 由旋转矩阵反推一个代表四元数（仅用于记录，不要求唯一）
        tr = np.trace(rot)
        w = math.sqrt(max(0.0, (1 + tr) / 4.0))
        if w > 1e-6:
            x = (rot[2, 1] - rot[1, 2]) / (4 * w)
            y = (rot[0, 2] - rot[2, 0]) / (4 * w)
            z = (rot[1, 0] - rot[0, 1]) / (4 * w)
        else:
            x, y, z = 1.0, 0.0, 0.0
        quats.append([round(float(v), 6) for v in (w, x, y, z)])
        for k, a in enumerate(atoms):
            out_atoms.append({
                "resnr": a["resnr"] + c * residues_per_copy,
                "resname": a["resname"],
                "atomname": a["atomname"],
                "x": round(float(p[k, 0]), 3),
                "y": round(float(p[k, 1]), 3),
                "z": round(float(p[k, 2]), 3),
            })

    # 实际最小链间距（重原子、周期性最小镜像）
    min_obs = None
    if copies > 1:
        hs = []
        for c in range(copies):
            sub = out_atoms[c * atoms_per_copy:(c + 1) * atoms_per_copy]
            hs.append(np.array([[a["x"], a["y"], a["z"]]
                                for a, is_heavy in zip(sub, heavy) if is_heavy]))
        for i in range(copies):
            for j in range(i + 1, copies):
                d = hs[i][:, None, :] - hs[j][None, :, :]
                d -= edge * np.round(d / edge)
                dd = float(np.sqrt(np.einsum("ijk,ijk->ij", d, d).min()))
                min_obs = dd if min_obs is None else min(min_obs, dd)

    volume = edge ** 3
    eff = effective_concentration_mM(copies, volume)
    write_gro(out_gro, title, out_atoms, edge)
    write_pdb(out_pdb, out_atoms, atoms_per_copy, copies)
    record = {
        "schema_version": 1,
        "copies": int(copies),
        "arrangement": arrangement,
        "seed": int(seed),
        "box_edge_nm": round(float(edge), 4),
        "box_volume_nm3": round(float(volume), 2),
        "effective_conc_mM": round(float(eff), 4),
        "target_conc_mM": float(target_conc_mM or 0.0),
        "box_note": conc_note,
        "box_mode": box_mode,
        "min_sep_nm": float(min_sep_nm),
        "sheet_spacing_nm": float(sheet_spacing_nm),
        "actual_sheet_spacing_nm": (round(float(actual_spacing), 4)
                                     if arrangement != "random" else None),
        "min_observed_sep_nm": round(float(min_obs), 4) if min_obs else None,
        "atoms_per_copy": int(atoms_per_copy),
        "residues_per_copy": int(residues_per_copy),
        "monomer_gro": os.path.abspath(monomer_gro),
        "monomer_sha256": sha256_file(monomer_gro),
        "centers_nm": centers,
        "quaternions": quats,
        "warning": ("片层模式是近似预装配，只用于“已聚集”阳性对照；"
                    "初始几何必须靠 EM 弛豫，不能据此声称 β 自发形成。"
                    if arrangement != "random" else ""),
    }
    js = os.path.splitext(out_gro)[0] + ".json"
    with open(js, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    log("[装配] %d 条链 / %s；盒子 %.2f nm，等效浓度 %.3f mM，最小链间距 %s nm"
        % (copies, arrangement, edge, eff,
           "%.3f" % min_obs if min_obs else "—"))
    return record


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--monomer", required=True, help="单体 .gro（pdb2gmx 产物）")
    ap.add_argument("--out-gro", required=True)
    ap.add_argument("--out-pdb", required=True)
    ap.add_argument("--copies", type=int, default=1)
    ap.add_argument("--arrangement", default="random",
                    choices=["random", "parallel_sheet", "antiparallel_sheet"])
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--min-sep", type=float, default=0.45)
    ap.add_argument("--sheet-spacing", type=float, default=0.48)
    ap.add_argument("--target-conc", type=float, default=0.0)
    ap.add_argument("--box-distance", type=float, default=1.0)
    a = ap.parse_args()
    try:
        rec = assemble(a.monomer, a.out_gro, a.out_pdb, a.copies, a.arrangement,
                       a.seed, a.min_sep, a.sheet_spacing, a.target_conc,
                       a.box_distance)
    except AssemblyError as ex:
        print("[错误] " + str(ex), file=sys.stderr)
        return 1
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
