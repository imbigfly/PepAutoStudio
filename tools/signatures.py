#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""体系 / EM 指纹 —— 全项目只此一处定义。

【为什么单独抽出来】
以前 mdconfig.py 和 build_system.py 各写了一份，键结构还不一样：
    mdconfig     : box_type / box_d / center / conc / cat / ani / neut，且把 em 也算进体系
    build_system : box=[...] / ions=[...]，且不含 em
于是两个指纹永远不相等，launch.sh 每次开跑都判定"体系需要重建"，
而 build_system 一旦重建就会把已有的 04_md/rep* 轨迹**全部归档移走**——
也就是说：中途关掉再开，跑到一半的轨迹会被清空，只能从头再来。
现在两边都从这里导入，指纹必然一致。
"""
import hashlib
import json
import os


def _sig(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]


def _sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return ""


def _structure_sig(e):
    """结构来源不能只记一个路径字符串，还要绑定实际输入文件内容。"""
    spec = (e or {}).get("structure") or {}
    source = str(spec.get("source") or "").strip()
    path = str(spec.get("path") or "").strip()
    work = str((((e or {}).get("project") or {}).get("workdir")) or "")
    expanded = os.path.expandvars(os.path.expanduser(path)) if path else ""
    if expanded and not os.path.isabs(expanded):
        expanded = os.path.join(work or ".", expanded)
    digest = _sha256(os.path.realpath(expanded)) if expanded and source != "extended" else ""
    return {"source": source, "path": os.path.realpath(expanded) if expanded else "",
            "sha256": digest, "chain": str(spec.get("chain") or ""),
            "role": str(spec.get("role") or "production")}


def system_signature(e):
    """体系指纹：结构来源 / 序列 / 力场 / 水模型 / 端基 / 盒子 / 离子。"""
    return _sig({"structure": _structure_sig(e),
                 "seq": e["seq"]["sequence"], "first": e["seq"]["first_resid"],
                 "ff": e["forcefield"]["ff"], "water": e["forcefield"]["water"],
                 "termini": e["forcefield"]["termini"], "ignh": e["forcefield"]["ignh"],
                 "box": [e["box"]["type"], e["box"]["distance"], e["box"]["center"]],
                 "ions": [e["ions"]["conc"], e["ions"]["pname"], e["ions"]["nname"],
                          e["ions"]["neutralize"]]})


def em_signature(e):
    """EM 指纹：只改能量最小化 / 公共积分参数时，不必重建体系，只重跑 EM。"""
    return _sig({"em": [e["em"]["integrator"], e["em"]["emtol"], e["em"]["emstep"],
                        e["em"]["nsteps"]],
                 "common": [e["common"]["rcoulomb"], e["common"]["rvdw"],
                            e["common"]["coulombtype"], e["common"]["nstlist"],
                            e["common"]["dispcorr"], e["common"]["pbc"]]})
