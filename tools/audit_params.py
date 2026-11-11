#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
参数生效性审计 —— 回答一个问题：界面上的参数，是不是全部都真的被系统用了？

两段核查：
  【第 1 段 渲染链路】把每个参数改成"另一个合法值"，跑一遍 tools/mdconfig.py，
      看渲染出的 config.sh / mdp/*.mdp / analysis.json / run_meta.json
      有没有跟着变（并且新值真的出现在产物里）。
      没变的 -> 说明连"写出去"这一步都没做到。
  【第 2 段 消费者核查】把渲染产物里的每个变量/键拿去全仓 grep，
      看有没有人真的读它。没人读的 -> 就是"摆设"。

用法:
  python tools/audit_params.py            # 两段都跑
  python tools/audit_params.py --render   # 只跑渲染链路
  python tools/audit_params.py --consume  # 只跑消费者核查
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(ROOT, "08_gui"))

import yaml                                     # noqa: E402
from gui import schema, config_io               # noqa: E402

ARTIFACTS = ["config.sh", "analysis.json", "run_meta.json",
             "mdp/em.mdp", "mdp/nvt.mdp", "mdp/npt.mdp", "mdp/prod_template.mdp"]

# 每次都变、跟参数无关的噪声行
NOISE = (re.compile(r"生成时间"), re.compile(r"由 tools/mdconfig\.py 于"),
         re.compile(r"^CONFIG_YAML="), re.compile(r"^#"), re.compile(r"^;"))


def _alt(f, cfg):
    """给字段造一个"不同的合法值"。造不出来返回 (False, None)。"""
    cur = cfg.get(f.key, f.default)
    if f.widget == "readonly":
        return False, None
    if f.widget == "check":
        return True, (not bool(cur))
    if f.widget in ("int", "float"):
        cur = float(cur or 0)
        lo = f.vmin if f.vmin is not None else (0 if f.widget == "int" else 0.0)
        hi = f.vmax
        for cand in (cur * 2 or 1, cur + 1, cur - 1, lo + 1, (lo + hi) / 2 if hi else None):
            if cand is None:
                continue
            v = int(round(cand)) if f.widget == "int" else round(float(cand), 6)
            if v != cur and v >= lo and (hi is None or v <= hi) and v > 0:
                return True, v
        return False, None
    if f.widget == "select":
        opts = f.options or []
        for o in opts:
            if o != cur:
                return True, o
        return False, None
    if f.widget == "multi":
        cur = list(cur or [])
        opts = list(f.options or [])
        if len(cur) > 1:
            return True, cur[:-1]
        for o in opts:
            if o not in cur:
                return True, cur + [o]
        return False, None
    if f.widget == "text":
        if f.key == "seq.sequence":
            return True, "ACDEFGHIKLMNPQRSTVWY"
        if f.key == "project.name":
            return True, "AUDIT_NAME"
        if f.key == "runtime.gmx_path":
            return True, "/tmp/audit-gmx"
        if f.key == "runtime.mdrun_flags":
            return True, "-auditflag"
        return True, str(cur) + "_X"
    return False, None


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _clean(text):
    if text is None:
        return None
    out = []
    for ln in text.splitlines():
        if any(p.search(ln) for p in NOISE):
            continue
        out.append(ln.rstrip())
    return "\n".join(out)


# ---------- 渲染产物 -> "谁真的读它" 的白名单 ----------
# config.sh 里只有这几个变量有真实读者（其余只是给人看的快照）
SH_READ = {
    "CONFIG_YAML":   "04_md/build_system.sh · 04_md/make_figures.sh",
    "FIG_TOOL":      "04_md/make_figures.sh",
    "FIG_DPI":       "04_md/make_figures.sh",
    "EQ_TEMPERATURE": "tools/qc_balance.py",
    "EQ_REF_P":      "tools/qc_balance.py",
}
# run_meta.json 里被 tools/mdruns.py / mdstatus.py 按名取用的键
META_READ = {
    "replicas": "tools/mdruns.py:156", "nthreads": "tools/mdruns.py:158",
    "dt_ps": "tools/mdruns.py:157", "parallel": "tools/mdruns.py:447",
    "seed_base": "tools/mdruns.py:322", "manual_seed": "tools/mdruns.py:323",
    "system_sig": "tools/mdruns.py:390", "em_sig": "tools/mdruns.py:391",
    "runtime": "tools/mdstatus.py:310 · tools/mdplatform.load_profile",
    "conditions": "tools/mdruns.py:151", "prod_ns": "tools/mdstatus.py:203",
    "project_name": "tools/mdruns.py:178 · run banner",
    "remd.enabled": "tools/mdruns.py dispatch · run_remd_group",
    "remd.replicas": "tools/mdruns.py dispatch · run_remd_group",
    "remd.tmin": "tools/mdruns.py run_remd_group",
    "remd.tmax": "tools/mdruns.py run_remd_group",
    "remd.ladder": "tools/mdruns.py run_remd_group",
    "remd.exchange_ps": "tools/mdruns.py run_remd_group",
    "remd.ensemble": "tools/mdconfig.py render_mdp",
    "remd.equil_nvt_ps": "tools/mdruns.py run_remd_group",
    "remd.equil_npt_ps": "tools/mdruns.py run_remd_group",
    "remd.ntomp": "tools/mdruns.py dispatch",
    "remd.concurrent": "tools/mdruns.py dispatch",
    "system.copies": "tools/build_system.py apply_copies",
    "system.arrangement": "tools/build_system.py apply_copies",
    "system.target_conc_mM": "tools/build_system.py apply_copies",
    "system.assembly_seed": "tools/build_system.py apply_copies",
    "system.min_sep_nm": "tools/build_system.py apply_copies",
    "system.sheet_spacing_nm": "tools/build_system.py apply_copies",
}
# analysis.json 的全部键都由 tools/mdanalysis.py 读
ANA_READ = "tools/mdanalysis.py"

# 不经过"渲染产物"这条线的参数：直接在代码里被消费。
# 值 = (中文说明, [(文件, 必须出现在该文件里的代码片段)])，逐条 grep 验证，避免自说自话。
PARAM_READ = {
    "project.name": (
        "分析报告标题/文件名 · 结构图图题 · 调度日志横幅",
        [("08_gui/gui/main_window.py", "project.name"),
         ("08_gui/gui/engine.py", "self.proj"),
         ("tools/mdruns.py", "project_name")]),
    "project.resume": (
        "tools/mdruns.py 关闭时丢弃 .cpt/.done，本段从头重跑",
        [("tools/mdruns.py", "getattr(ctx, \"resume\"")]),
    "run.label": (
        "实验批次标签：用于新建批次/归档命名",
        [("08_gui/gui/main_window.py", "run.label")]),
    "cd.enabled": (
        "CD 实验数据登记开关：决定是否把 CD 口径写入 run_meta/报告",
        [("08_gui/gui/config_io.py", '"enabled": bool(g("cd.enabled"')]),
    "cd.notes": (
        "CD 备注：原样进入实验口径表",
        [("08_gui/gui/config_io.py", '"notes": str(g("cd.notes"')]),
    "system.arrangement": (
        "多拷贝装配方式：随机/平行/反平行片层",
        [("tools/build_system.py", 'get("arrangement"')]),
    "system.target_conc_mM": (
        "按目标浓度反推盒子；0=按边界距离",
        [("tools/build_system.py", 'get("target_conc_mM"')]),
    "system.assembly_seed": (
        "装配随机种子：固定后可复现同一套摆放",
        [("tools/build_system.py", 'get("assembly_seed"')]),
    "system.min_sep_nm": (
        "链间最小重原子间距",
        [("tools/build_system.py", 'get("min_sep_nm"')]),
    "system.sheet_spacing_nm": (
        "片层模式相邻链间距",
        [("tools/build_system.py", 'get("sheet_spacing_nm"')]),
    "runtime.exec_env": (
        "执行环境适配层：auto/native/wsl 决定本次在本机还是 WSL2 执行",
        [("tools/mdplatform/execenv.py", "def effective_kind"),
         ("tools/mdconfig.py", "execenv.resolve_runtime"),
         ("08_gui/gui/md_bridge.py", "def effective_kind")]),
}
# 锁定项（只读展示，不参与运行）——不算摆设
LOCKED_OK = {"project.workdir": "锁定为自动值（= 本项目文件夹），只读展示，不参与运行"}


def _sh_pairs(text):
    out = {}
    if not text:
        return out
    for ln in text.splitlines():
        if any(p.search(ln) for p in NOISE):
            continue
        m = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", ln)
        if m:
            out[m.group(1)] = m.group(2).strip()
        elif ln.strip().startswith('"'):
            out.setdefault("CONDITIONS", "")
            out["CONDITIONS"] = (out["CONDITIONS"] + ln.strip())
    return out


def _json_pairs(text):
    try:
        d = json.loads(text or "{}")
    except ValueError:
        return {}
    flat = {}
    for k, v in (d or {}).items():
        if isinstance(v, dict):
            for k2, v2 in v.items():
                flat["%s.%s" % (k, k2)] = repr(v2)
        elif isinstance(v, list):
            flat[k] = repr(v)
        else:
            flat[k] = repr(v)
    return flat


def _mdp_pairs(text):
    out = {}
    for ln in (text or "").splitlines():
        s = ln.split(";")[0].strip()
        if not s or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    return out


PARSERS = {"config.sh": _sh_pairs, "analysis.json": _json_pairs,
           "run_meta.json": _json_pairs}


def snapshot(root):
    snap = {}
    for rel in ARTIFACTS:
        txt = _read(os.path.join(root, "04_md", rel))
        if rel.startswith("mdp/"):
            snap[rel] = _mdp_pairs(txt)
        else:
            snap[rel] = PARSERS[rel](txt)
    return snap


def render(cfg, work):
    """把 cfg 渲染到 work/04_md，返回 snapshot。"""
    cfgp = os.path.join(work, "config.yaml")
    with open(cfgp, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    md = os.path.join(work, "04_md")
    if os.path.isdir(md):
        shutil.rmtree(md)
    r = subprocess.run([sys.executable, os.path.join(_HERE, "mdconfig.py"),
                        "--config", cfgp, "--root", work, "--quiet"],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None, (r.stdout + r.stderr).strip()
    return snapshot(work), None


def diff(base, new):
    """逐产物、逐变量/键 找出真正变了的位置 -> [(产物, 变量, 旧, 新)]。"""
    hits = []
    for rel in ARTIFACTS:
        b, n = base.get(rel) or {}, new.get(rel) or {}
        for k in sorted(set(b) | set(n)):
            if b.get(k) != n.get(k):
                hits.append((rel, k, b.get(k), n.get(k)))
    return hits


def verify_param_read(key, cache):
    """对 PARAM_READ 里的条目做 grep 验证，返回 (是否通过, 说明)。"""
    txt, pats = PARAM_READ.get(key, ("", []))
    # Windows 上 _scan_files() 给的是反斜杠绝对路径，PARAM_READ 里写的是
    # POSIX 风格相对路径；统一 normcase 后再查，否则整张表都会误报"未验证"。
    norm = {os.path.normcase(os.path.normpath(k)): v for k, v in cache.items()}
    missing = []
    for rel, needle in pats:
        full = os.path.normcase(os.path.normpath(os.path.join(ROOT, rel)))
        content = norm.get(full)
        if content is None or needle not in content:
            missing.append("%s 里找不到 %r" % (rel, needle))
    return (not missing), txt + ("" if not missing else "  [未验证: %s]" % "; ".join(missing))


def _dest_verdict(rel, var):
    """这个去向有没有真实消费者？返回 (是否被读, 说明)。"""
    if rel.startswith("mdp/"):
        return True, "gmx grompp"
    if rel == "analysis.json":
        return True, ANA_READ
    if rel == "config.sh":
        if var in SH_READ:
            return True, SH_READ[var]
        return False, "无读者（只写进 config.sh 快照）"
    if rel == "run_meta.json":
        if var in META_READ:
            return True, META_READ[var]
        if var.startswith("runtime."):
            return True, META_READ["runtime"]
        return None, "派生只读（无参数直接对应）"
    return None, "?"


def render_audit(cfg0):
    work = tempfile.mkdtemp(prefix="audit_render_")
    base, err = render(dict(cfg0), work)
    if base is None:
        print("基线渲染失败：", err)
        return []
    rows = []
    for f in schema.all_fields():
        ok, alt = _alt(f, cfg0)
        if not ok:
            continue
        cfg = dict(cfg0)
        cfg[f.key] = alt
        if f.key == "run.seed":
            cfg["run.seed_mode"] = "手动指定"
        snap, err = render(cfg, work)
        if snap is None:
            print("  [渲染失败] %s : %s" % (f.key, (err or "")[-160:]))
            continue
        hits = diff(base, snap)
        rows.append((f, alt, hits))

    # ---- 特殊控件：路径 / 可增删表格 ----
    def _case(label, alt, mutate):
        cfg = dict(cfg0)
        mutate(cfg)
        snap, err = render(cfg, work)
        if snap is None:
            print("  [渲染失败] %s : %s" % (label, (err or "")[-160:]))
            return
        rows.append((schema.Field(label, label, "", "", "", None, "special"), alt,
                     diff(base, snap)))

    _case("project.workdir", "<其他目录>", lambda c: c.update({"project.workdir": work}))
    _case("pressure_conditions", "+1 条件", lambda c: c.update(
        {"pressure_conditions": list(c.get("pressure_conditions") or []) +
         [{"tag": "审计测试", "ref_p": 2.5, "note": ""}]}))
    _case("dist_pairs", "改原子对", lambda c: c.update(
        {"dist_pairs": [dict(list(c.get("dist_pairs") or [{"name": "x", "res1": 700, "atom1": "CA", "res2": 701, "atom2": "CA"}])[0],
                             name="审计测试对")]}))
    shutil.rmtree(work, ignore_errors=True)
    return rows


def _scan_files():
    import glob
    roots = [os.path.join(ROOT, d) for d in
             ("04_md", "tools", "08_gui", "06_figures")]
    files = []
    for r in roots:
        for q in glob.glob(os.path.join(r, "**", "*"), recursive=True):
            if os.path.isdir(q) or "/_archive" in q or "__pycache__" in q:
                continue
            if q.endswith((".sh", ".py", ".pml", ".pl", ".json")):
                b = os.path.basename(q)
                if b in ("audit_params.py", "selftest.py") or "/_test" in q or "/_backup" in q:
                    continue
                files.append(q)
    return files


def consumers(cache, name, mode="sh"):
    """找出真正"读"这个变量的地方。

    - shell: $VAR 或 ${VAR}
    - python + mode="py": 整串字面搜索（JSON 键、新式直接引用）
    - python + mode="sh": 只认"直接解析 config.sh"这种硬引用
    """
    out = []
    sh_pat = re.compile(r"\$\{?%s\b" % re.escape(name))
    for p, txt in cache.items():
        rel = os.path.relpath(p, ROOT)
        if rel == "04_md/config.sh":
            continue
        for i, ln in enumerate(txt.splitlines(), 1):
            if p.endswith(".sh"):
                if sh_pat.search(ln):
                    out.append("%s:%d  %s" % (rel, i, ln.strip()[:70]))
            elif p.endswith(".py"):
                if mode == "py":
                    if name in ln:
                        out.append("%s:%d  %s" % (rel, i, ln.strip()[:70]))
                else:
                    if ('startswith("%s="' % name) in ln or ('"%s="' % name) in ln:
                        out.append("%s:%d  %s" % (rel, i, ln.strip()[:70]))
    return out


def consume_audit():
    cache = {p: _read(p) for p in _scan_files()}
    sh_vars = re.findall(r"^([A-Z][A-Z0-9_]*)=", _read(os.path.join(ROOT, "04_md", "config.sh")), re.M)
    meta = json.loads(_read(os.path.join(ROOT, "04_md", "run_meta.json")) or "{}")
    ana = json.loads(_read(os.path.join(ROOT, "04_md", "analysis.json")) or "{}")
    return sh_vars, meta, ana, cache


# run_meta.json / analysis.json 里允许"没有读者"的键：纯派生元信息，
# 不对应任何界面参数（第 1 段逐项表已证明没有参数只落在这些键上）。
META_INFO_OK = {"schema", "config_yaml", "n_tasks", "nvt_ps", "npt_ps",
                "n_trajectories", "condition_schema", "force_scan",
                "signature_style",
                "structure_record.n_residues", "structure_record.missing_residues",
                "structure_record.coordinate_remap", "structure_record.protonation"}
ANA_INFO_OK = {"force_scan"}
# runtime.* 的消费者不是"按名取值"，而是 tools/mdplatform/__init__.py 的 keep 白名单
RUNTIME_KEEP = ("gmx_path", "device", "gpu_id", "mdrun_flags", "ntomp", "parallel",
                "exec_env", "wsl_distro", "wsl_env_root", "wsl_env_prefix",
                "wsl_gmx_path", "wsl_python", "wsl_micromamba", "wsl_mamba_root")
RUNTIME_READER = "tools/mdplatform/__init__.py:161 load_profile() keep 白名单"


def _meta_keys(meta):
    """摊平成待核查的键：顶层键 + runtime.* 子键。"""
    keys = []
    for k, v in (meta or {}).items():
        if isinstance(v, dict):
            keys += ["%s.%s" % (k, k2) for k2 in v]
        else:
            keys.append(k)
    return keys


# "读"一个 JSON 键的写法：d.get("K") / d.get("K", x) / d["K"]
def _readers(cache, key):
    pat = re.compile(r"(\.get\(\s*[\"']%s[\"']|\[\s*[\"']%s[\"']\s*\])"
                     % (re.escape(key), re.escape(key)))
    out = []
    for p, txt in sorted(cache.items()):
        if not p.endswith(".py"):
            continue
        rel = os.path.relpath(p, ROOT)
        for i, ln in enumerate(txt.splitlines(), 1):
            if pat.search(ln):
                out.append("%s:%d" % (rel, i))
    # 执行层（tools/ 04_md/）排前面，界面层排后面
    out.sort(key=lambda a: (not a.startswith(("tools/", "04_md/", "05_analysis/")), a))
    return out


def keys_audit(meta, ana, cache):
    """逐个键 grep 出真实读者 —— 让「每个键都有人读」这句可机器复核。

    只认 .get("K") / ["K"] 这种"取值"写法；写文件时出现的 "K": ... 不算读者。
    """
    print("=" * 86)
    print("第 3 段  run_meta.json / analysis.json 逐键的读者（键级摆设排查）")
    print("=" * 86)
    out = {}
    for name, obj, info_ok in (("run_meta.json", meta, META_INFO_OK),
                               ("analysis.json", ana, ANA_INFO_OK)):
        keys = _meta_keys(obj)
        rows = []
        for k in keys:
            leaf = k.split(".")[-1]
            if k.startswith("runtime.") and leaf in RUNTIME_KEEP:
                who = [RUNTIME_READER]
            else:
                who = _readers(cache, leaf)
            rows.append((k, who))
        read = [(k, w) for k, w in rows if w]
        none = [k for k, w in rows if not w]
        stray = [k for k in none if k not in info_ok]
        print("\n  %s 共 %d 个键：有读者 %d 个；派生元信息 %d 个；"
              "无人读且未登记 %d 个" % (name, len(keys), len(read), len(none), len(stray)))
        for k, w in read:
            print("    [被读  ] %-22s <- %s" % (k, " · ".join(w[:3])))
        for k in none:
            tag = "派生元信息" if k in info_ok else "★未登记"
            print("    [%s] %s" % (tag, k))
        out[name] = {"n_keys": len(keys), "n_read": len(read), "stray": stray}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--consume", action="store_true")
    ap.add_argument("--json", action="store_true", help="只输出机器可读的结论")
    a = ap.parse_args()
    do_r = a.render or not a.consume
    do_c = a.consume or not a.render

    cfg0 = config_io.load(os.path.join(ROOT, "08_gui", "config.yaml"))

    if do_r:
        print("=" * 86)
        print("第 1 段  参数 -> 执行层产物 的落点核查")
        print("=" * 86)
        rows = render_audit(cfg0)
        cache = {p: _read(p) for p in _scan_files()}
        dead, partial = [], []
        for f, alt, hits in rows:
            seen = {}
            for rel, var, _o, _n in hits:
                rd, why = _dest_verdict(rel, var)
                seen.setdefault(var if rel == "config.sh" else "%s:%s" % (rel, var),
                                [False, why])
                if rd:
                    seen[var if rel == "config.sh" else "%s:%s" % (rel, var)][0] = True
            good = [k for k, v in seen.items() if v[0]]
            bad = [(k, v[1]) for k, v in seen.items() if not v[0]]
            if f.key in PARAM_READ:
                ok_pr, why = verify_param_read(f.key, cache)
                good = ["(%s)" % why] if ok_pr else []
                bad = [] if ok_pr else [("direct", why)]
            elif f.key in LOCKED_OK:
                good = [LOCKED_OK[f.key]]
                bad = []
            if good:
                tag = "OK   "
                if bad:
                    tag = "OK*  "
                    partial.append((f.key, bad))
            else:
                tag = "摆设!"
                dead.append((f.key, bad))
            print("  [%s] %-24s %-20s -> %s" % (
                tag, f.key, str(alt)[:20],
                "; ".join(sorted(good)) if good else ("; ".join("%s(%s)" % b for b in bad))))
            for k, why in bad:
                print("  %s        └ 未被消费的落点：%s —— %s" % ("", k, why))
        print()
        print("  参数总数 %d ；仅渲染不被消费(摆设) %d 个 ；部分落点无人读 %d 个"
              % (len(rows), len(dead), len(partial)))
        if dead:
            print("  摆设：" + "  ".join(k for k, _ in dead))
        print()

    if do_c:
        sh_vars, meta, ana, cache = consume_audit()
        print("=" * 86)
        print("第 2 段  config.sh 变量的读者（执行层现在走 run_meta.json + config.yaml + mdp）")
        print("=" * 86)
        dead = []
        for v in sh_vars:
            who = consumers(cache, v)
            if who:
                print("  [被读 ] %-18s <- %s" % (v, who[0].split("  ")[0]))
            else:
                dead.append(v)
        print("\n  config.sh 共 %d 个变量；有真实读者 %d 个；其余 %d 个为快照"
              % (len(sh_vars), len(sh_vars) - len(dead), len(dead)))
        print("  有读者的：" + "  ".join(v for v in sh_vars if v not in dead))
        print()
        keys_audit(meta, ana, cache)


if __name__ == "__main__":
    main()
