# -*- coding: utf-8 -*-
"""pull 条件的索引组生成与校验。

规则（踩过的坑）：
  * 用残基编号 `r 700-701`，不是残基索引 `ri 700-702`（11 肽索引只有 0-10）；
  * 组号不写死：每次先列出现有组，再按实际数量追加命名组；
  * mdp 里按组名引用，运行时解析成组号，避免 GROMACS 版本差异。

产物：04_md/index.ndx（可复用；组名冲突时自动改名）。
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mdplatform import hidden_subprocess_kwargs


def _run_make_ndx(gmx, struct, out, commands, env=None):
    text = "".join(c + "\n" for c in commands) + "q\n"
    p = subprocess.run([gmx, "make_ndx", "-f", struct, "-o", out],
                       input=text, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env,
                       **hidden_subprocess_kwargs())
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("make_ndx 失败：%s" % ((p.stderr or p.stdout)[-1200:]))
    return p.stdout + p.stderr


def list_groups(gmx, struct, env=None):
    """返回 [(组号, 组名)]。不写文件。"""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".ndx")
    os.close(fd)
    try:
        out = _run_make_ndx(gmx, struct, tmp, [], env=env)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return parse_groups(out)


def parse_groups(text):
    got = []
    for m in re.finditer(r"^\s*(\d+)\s+(\S+)\s*:\s*\d+\s+atoms", text, re.M):
        got.append((int(m.group(1)), m.group(2)))
    return got


def parse_index_names(path):
    """从 index.ndx 读出 [(组号, 组名)]（按出现顺序，0 起）。"""
    got, idx = [], 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^\[\s*(.*?)\s*\]\s*$", line)
                if m:
                    got.append((idx, m.group(1)))
                    idx += 1
    except OSError:
        pass
    return got


def ensure_pull_index(root, gmx, struct, cond, env=None, log=print):
    """为一条 constant_force 条件生成/校验 index.ndx。

    返回 {"path":..., "group1":名, "group2":名, "index1":号, "index2":号,
          "selection": "r 700-701 / r 709-710"}
    """
    groups = cond.get("pull_groups") or {}
    g1 = str(groups.get("group1") or "PullA")
    g2 = str(groups.get("group2") or "PullB")
    r1 = int(groups.get("res1") or 700)
    r1e = int(groups.get("res1_end") or r1)
    r2 = int(groups.get("res2") or 709)
    r2e = int(groups.get("res2_end") or r2)
    out = os.path.join(root, "04_md", "index.ndx")

    base = list_groups(gmx, struct, env=env)
    # 只有“我们已经生成过的 index.ndx”才复用；不去复用 make_ndx 默认组里
    # 可能同名但残基范围不明的组。
    if os.path.exists(out):
        existing = dict((n, i) for i, n in parse_index_names(out))
        if g1 in existing and g2 in existing:
            return {"path": out, "group1": g1, "group2": g2,
                    "index1": existing[g1] + 1, "index2": existing[g2] + 1,
                    "selection": "r %d-%d / r %d-%d" % (r1, r1e, r2, r2e),
                    "reused": True}
    n0 = len(base)
    cmds = ["r %d-%d" % (r1, r1e), "name %d %s" % (n0, g1),
            "r %d-%d" % (r2, r2e), "name %d %s" % (n0 + 1, g2)]
    log("        [index] 生成 pull 组：r %d-%d=%s，r %d-%d=%s"
        % (r1, r1e, g1, r2, r2e, g2))
    _run_make_ndx(gmx, struct, out, cmds, env=env)

    got = dict((n, i) for i, n in parse_index_names(out))
    if g1 not in got or g2 not in got:
        # 兜底：可能写到了别的文件（GROMACS 覆盖保护），重新生成到新文件名
        alt = os.path.join(root, "04_md", "index_pull.ndx")
        n0 = len(base)
        _run_make_ndx(gmx, struct, alt,
                      ["r %d-%d" % (r1, r1e), "name %d %s" % (n0, g1),
                       "r %d-%d" % (r2, r2e), "name %d %s" % (n0 + 1, g2)],
                      env=env)
        out = alt
        got = dict((n, i) for i, n in parse_index_names(out))
    if g1 not in got or g2 not in got:
        raise RuntimeError("index.ndx 里找不到 pull 组 %s / %s" % (g1, g2))
    return {"path": out, "group1": g1, "group2": g2,
            "index1": got[g1] + 1, "index2": got[g2] + 1,
            "selection": "r %d-%d / r %d-%d" % (r1, r1e, r2, r2e)}
