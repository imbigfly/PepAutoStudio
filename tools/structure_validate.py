# -*- coding: utf-8 -*-
"""多肽起始结构的几何合法性检查。

目的不是做完整的力场检查，而是在 pdb2gmx 之前拦住“明显不是蛋白质”的文件：
  * 每条残基是否只有主链 4 个重原子（缺侧链）；
  * N–CA / CA–C / C–N(下一残基) 键长是否在合理范围；
  * 是否存在 <0.5 Å 的重原子重叠。

客户用生成式工具产出的“理想 α-螺旋”经常在这里被判无效；这是好事，
比跑到 pdb2gmx 中途报错、或者拿一个假结构跑出假结果要好。
"""
import math

import mdtraj as md


def _dist(a, b):
    return math.sqrt(sum((float(a[i]) - float(b[i])) ** 2 for i in range(3))) * 10.0


def _angle(a, b, c):
    """a-b-c 的夹角（度）；任一原子缺失返回 None。"""
    if a is None or b is None or c is None:
        return None
    v1 = [float(a[i]) - float(b[i]) for i in range(3)]
    v2 = [float(c[i]) - float(b[i]) for i in range(3)]
    n1 = math.sqrt(sum(x * x for x in v1))
    n2 = math.sqrt(sum(x * x for x in v2))
    if n1 < 1e-9 or n2 < 1e-9:
        return None
    cos = sum(x * y for x, y in zip(v1, v2)) / (n1 * n2)
    cos = max(-1.0, min(1.0, cos))
    return math.degrees(math.acos(cos))


def validate_traj(traj):
    """返回 {ok, errors, warnings, n_residues, n_chains}。坐标按 Å 判断。"""
    errors, warnings = [], []
    residues = [r for r in traj.topology.residues if r.is_protein]
    if not residues:
        return {"ok": False, "errors": ["文件里没有蛋白残基"], "warnings": [],
                "n_residues": 0, "n_chains": 0}
    # 链数（按 chain.index）
    chains = {}
    for r in residues:
        chains.setdefault(r.chain.index, []).append(r)

    for r in residues:
        heavy = [a for a in r.atoms
                 if getattr(a.element, "symbol", "") not in ("H", "")]
        if len(heavy) <= 4 and r.name.upper() != "GLY":
            errors.append("%s%d 只有主链重原子（%d 个），缺少侧链"
                          % (r.name, r.resSeq, len(heavy)))
        names = {a.name.upper() for a in r.atoms}
        for need in ("N", "CA", "C"):
            if need not in names:
                errors.append("%s%d 缺少主链原子 %s" % (r.name, r.resSeq, need))
        n = next((a for a in r.atoms if a.name.upper() == "N"), None)
        ca = next((a for a in r.atoms if a.name.upper() == "CA"), None)
        c = next((a for a in r.atoms if a.name.upper() == "C"), None)
        if n is not None and ca is not None:
            d = _dist(traj.xyz[0, n.index], traj.xyz[0, ca.index])
            if not (1.20 <= d <= 1.75):
                errors.append("%s%d 的 N–CA 键长 %.2f Å（正常约 1.45 Å）"
                              % (r.name, r.resSeq, d))
        if ca is not None and c is not None:
            d = _dist(traj.xyz[0, ca.index], traj.xyz[0, c.index])
            if not (1.20 <= d <= 1.80):
                errors.append("%s%d 的 CA–C 键长 %.2f Å（正常约 1.52 Å）"
                              % (r.name, r.resSeq, d))

    # 肽键 C(i)-N(i+1)：只在同一条链内检查
    for chain_res in chains.values():
        for i in range(len(chain_res) - 1):
            c = next((a for a in chain_res[i].atoms if a.name.upper() == "C"), None)
            n = next((a for a in chain_res[i + 1].atoms if a.name.upper() == "N"), None)
            if c is None or n is None:
                continue
            d = _dist(traj.xyz[0, c.index], traj.xyz[0, n.index])
            if not (1.10 <= d <= 1.65):
                errors.append("肽键 %s%d–%s%d 的 C–N 距离 %.2f Å（正常约 1.33 Å）"
                              % (chain_res[i].name, chain_res[i].resSeq,
                                 chain_res[i + 1].name, chain_res[i + 1].resSeq, d))

    # 主链键角：180° 共线会让 pdb2gmx 无法放置酰胺 H（会写出 nan 坐标）
    for chain_res in chains.values():
        for i, r in enumerate(chain_res):
            n = next((a for a in r.atoms if a.name.upper() == "N"), None)
            ca = next((a for a in r.atoms if a.name.upper() == "CA"), None)
            c = next((a for a in r.atoms if a.name.upper() == "C"), None)
            prev_c = (next((a for a in chain_res[i - 1].atoms
                            if a.name.upper() == "C"), None) if i > 0 else None)
            next_n = (next((a for a in chain_res[i + 1].atoms
                            if a.name.upper() == "N"), None)
                      if i + 1 < len(chain_res) else None)
            next_ca = (next((a for a in chain_res[i + 1].atoms
                             if a.name.upper() == "CA"), None)
                       if i + 1 < len(chain_res) else None)
            checks = [
                ("N–CA–C", _angle(traj.xyz[0, n.index] if n is not None else None,
                                  traj.xyz[0, ca.index] if ca is not None else None,
                                  traj.xyz[0, c.index] if c is not None else None)),
                ("CA–C–N(下一位)", _angle(
                    traj.xyz[0, ca.index] if ca is not None else None,
                    traj.xyz[0, c.index] if c is not None else None,
                    traj.xyz[0, next_n.index] if next_n is not None else None)),
                ("C(上一位)–N–CA", _angle(
                    traj.xyz[0, prev_c.index] if prev_c is not None else None,
                    traj.xyz[0, n.index] if n is not None else None,
                    traj.xyz[0, ca.index] if ca is not None else None)),
                ("C–N(下一位)–CA(下一位)", _angle(
                    traj.xyz[0, c.index] if c is not None else None,
                    traj.xyz[0, next_n.index] if next_n is not None else None,
                    traj.xyz[0, next_ca.index] if next_ca is not None else None)),
            ]
            for label, ang in checks:
                if ang is None:
                    continue
                if ang > 170.0:
                    errors.append(
                        "%s%d 的 %s 角度 %.1f°（主链共线，pdb2gmx 加氢会失败）"
                        % (r.name, r.resSeq, label, ang))
                elif ang > 160.0:
                    warnings.append(
                        "%s%d 的 %s 角度 %.1f°，接近共线" %
                        (r.name, r.resSeq, label, ang))
                elif ang < 70.0:
                    errors.append(
                        "%s%d 的 %s 角度 %.1f°，主链严重挤压"
                        % (r.name, r.resSeq, label, ang))
                elif ang < 85.0:
                    warnings.append(
                        "%s%d 的 %s 角度 %.1f°，偏小" %
                        (r.name, r.resSeq, label, ang))

    # 重原子重叠（只查非键合对，阈值 0.5 Å）
    heavy_idx = [a.index for a in traj.topology.atoms
                 if getattr(a.element, "symbol", "") not in ("H", "")]
    bonded = set()
    for b in traj.topology.bonds:
        bonded.add((b[0].index, b[1].index))
        bonded.add((b[1].index, b[0].index))
    xyz = traj.xyz[0]
    clashes = 0
    for i in range(len(heavy_idx)):
        ai = heavy_idx[i]
        for j in range(i + 1, len(heavy_idx)):
            aj = heavy_idx[j]
            if (ai, aj) in bonded:
                continue
            if _dist(xyz[ai], xyz[aj]) < 0.5:
                clashes += 1
                if clashes <= 5:
                    warnings.append("重原子 %d–%d 距离 <0.5 Å" % (ai, aj))
    if clashes:
        errors.append("发现 %d 处 <0.5 Å 的重原子重叠" % clashes)

    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "n_residues": len(residues), "n_chains": len(chains)}


def validate_pdb(path):
    try:
        traj = md.load(path)
    except Exception as ex:
        return {"ok": False, "errors": ["无法读取结构：%s" % ex], "warnings": [],
                "n_residues": 0, "n_chains": 0}
    return validate_traj(traj)


def main():
    import argparse
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdb", required=True)
    a = ap.parse_args()
    print(json.dumps(validate_pdb(a.pdb), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
