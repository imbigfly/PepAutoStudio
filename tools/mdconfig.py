#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把图形界面生成的 config.yaml 渲染成执行层能直接用的全部文件。

产出（都在 <root>/04_md/ 下）：
  config.sh         —— 所有 shell 参数（唯一 shell 参数源）
  mdp/em.mdp        —— 能量最小化
  mdp/nvt.mdp       —— NVT 预平衡（gen_seed 留占位符 __SEED__，由 run_replica.sh 逐条替换）
  mdp/npt.mdp       —— NPT 预平衡
  mdp/prod_template.mdp —— 生产模拟（ref_p 留占位符 __REFP__，每个压强条件替换一次）
  analysis.json     —— 分析/出图参数（mdanalysis.py 读它，界面改了立刻生效）
  run_meta.json     —— 界面读的任务元数据

为什么要渲染 mdp 而不是让 shell 拼字符串：
  1) 界面上的温度/时长/盒子/力场/盐浓度等参数必须真的生效，
     而原来 04_md 下的 mdp 是手写静态文件，改界面根本不生效；
  2) mdp 是 GROMACS 的输入，格式严格，集中在 Python 里渲染最不容易出错。

用法:
  python tools/mdconfig.py --config 08_gui/config.yaml --root <项目根目录>
"""
import argparse, hashlib, json, os, sys, time

try:
    import yaml
except ImportError:
    sys.exit("需要 pyyaml。请在项目环境里运行：micromamba run -p 01_setup/envs/md python tools/mdconfig.py ...")

# 复用界面侧的唯一参数映射（力场/水模型/盒子等中文显示值 -> 引擎取值），
# 避免两处各写一份、改一处漏一处。
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "08_gui"))
try:
    from gui.config_io import to_engine
except Exception:                                    # pragma: no cover
    to_engine = None

# 体系/EM 指纹统一由 tools/signatures.py 提供，保证与 build_system 完全一致。
sys.path.insert(0, _HERE)                            # noqa: E402
from signatures import system_signature, em_signature   # noqa: E402
from mdplatform import execenv                         # noqa: E402


def rel_under_root(p, root):
    """把绝对路径转成相对工作区根的 POSIX 风格相对路径；不在根下则原样返回。

    v2.0 起 run_meta.json / config.sh 里一律存相对路径：工作区可以整体
    拷走、改名、搬家（v1.x 写死绝对路径，换机器后生成物全部失效）。
    """
    try:
        rp = os.path.realpath(p)
    except Exception:
        return p
    r = os.path.realpath(root)
    if rp == r:
        return "."
    if rp.startswith(r + os.sep):
        return os.path.relpath(rp, r).replace(os.sep, "/")
    return rp


def resolve_under_root(p, root):
    """rel_under_root 的逆操作：相对路径按工作区根解析成绝对路径。"""
    if not p:
        return p
    if os.path.isabs(p):
        return p
    return os.path.join(root, *p.split("/"))
import conditions as condmod                          # noqa: E402


RUNTIME_KEYS = ("device", "gpu_id", "ntomp", "parallel", "gmx_path", "mdrun_flags",
                "exec_env", "wsl_distro", "wsl_env_root", "wsl_env_prefix",
                "wsl_gmx_path", "wsl_python", "wsl_micromamba", "wsl_mamba_root")


def runtime_cfg(cfg):
    """把 config.yaml 里的「运行环境」设置拼成一个 dict。

    兼容两种写法，扁平键优先（界面按扁平键读写）：
        runtime.device: 自动（有 GPU 就用）      # 扁平
        runtime:                                 # 嵌套
          device: 自动（有 GPU 就用）
    """
    nested = cfg.get("runtime")
    out = dict(nested) if isinstance(nested, dict) else {}
    for k in RUNTIME_KEYS:
        v = cfg.get("runtime." + k)
        if v is not None:
            out[k] = v
    return out


def slug_for(ref_p):
    """压强 -> 文件名安全标签。  1.0 -> p1 ; 1.16 -> p1p16 ; 1500 -> p1500

    新的条件模型（单轴/恒力）请用 conditions.slug_for(cond)。
    这个函数保留给旧代码与旧 run_meta 兼容。
    """
    return condmod.slug_for({"kind": "hydrostatic", "ref_p": ref_p})


def _fallback_engine(cfg):
    """万一 gui.config_io 不可用（例如只拷了部分文件），退化成最小映射。"""
    g = cfg.get
    return {
        "project": {"name": g("project.name", "ITIM2_MD"),
                    "workdir": g("project.workdir") or os.getcwd(),
                    "resume": bool(g("project.resume", True))},
        "seq": {"sequence": (g("seq.sequence", "") or "").strip().upper(),
                "first_resid": int(g("seq.first_resid", 700))},
        "forcefield": {"ff": g("ff.forcefield", "amber14sb"),
                       "water": str(g("ff.water", "TIP3P")).lower().replace("/", ""),
                       "termini": "charged", "ignh": bool(g("ff.ignh", True))},
        "box": {"type": "cubic", "distance": float(g("box.distance", 1.0)),
                "center": bool(g("box.center", True))},
        "ions": {"conc": float(g("ion.conc", 0.15)), "pname": "NA", "nname": "CL",
                 "neutralize": bool(g("ion.neutralize", True))},
        "em": {"integrator": "steep", "emtol": float(g("em.emtol", 1000.0)),
               "emstep": float(g("em.emstep", 0.01)), "nsteps": int(g("em.nsteps", 50000))},
        "equil": {"temperature": float(g("eq.temperature", 298.15)),
                  "tcoupl": g("eq.tcoupl", "V-rescale"), "tau_t": float(g("eq.tau_t", 0.1)),
                  "nvt_time": float(g("eq.nvt_time", 500.0)),
                  "pcoupl": g("eq.pcoupl", "C-rescale"), "ref_p": float(g("eq.ref_p", 1.0)),
                  "tau_p": float(g("eq.tau_p", 2.0)),
                  "compress": float(g("eq.compress", 4.5e-5)),
                  "npt_time": float(g("eq.npt_time", 500.0))},
        "common": {"dt": float(g("common.dt", 0.002)),
                   "constraints": g("common.constraints", "h-bonds"),
                   "coulombtype": g("common.coulombtype", "PME"),
                   "rcoulomb": float(g("common.rcoulomb", 1.0)),
                   "rvdw": float(g("common.rvdw", 1.0)),
                   "dispcorr": g("common.dispcorr", "EnerPres"),
                   "nstlist": int(g("common.nstlist", 20)),
                   "pbc": g("common.pbc", "xyz")},
        "prod": {"time_ns": float(g("prod.time", 50.0)),
                 "nstxout_ps": float(g("prod.nstxout", 5.0)),
                 "pcoupl": g("prod.pcoupl", "Parrinello-Rahman"),
                 "tau_p": float(g("prod.tau_p", 5.0)),
                 "nstenergy_ps": float(g("prod.nstenergy", 5.0)),
                 "nstlog": int(g("prod.nstlog", 25000))},
        "run": {"replicas": int(g("run.replicas", 1)),
                "seed_mode": g("run.seed_mode", "自动（按重复编号递增）"),
                "seed": 42,
                "nthreads": int(g("run.nthreads", 4)),
                "parallel": int(g("run.parallel", 2))},
        "analysis": {"discard_ns": float(g("ana.discard_ns", 5.0)),
                     "stride": int(g("ana.stride", 10)),
                     "ss_method": g("ana.ss_method", ""),
                     "items": g("ana.items", [])},
        "figure": {"tool": g("fig.tool", "PyMOL"), "dpi": int(g("fig.dpi", 300))},
    }






# ------------------------------------------------------------------ mdp 渲染
def _has_ions(c) -> bool:
    """体系里到底会不会有离子？统一走 gui.config_io.has_ions，避免两处逻辑不一致。"""
    try:
        from gui.config_io import has_ions
        return has_ions(c)
    except Exception:
        ion = c.get("ions") or {}
        q = float((c.get("seq") or {}).get("net_charge", 0) or 0)
        return (float(ion.get("conc", 0.0) or 0.0) > 0.0 or
                (bool(ion.get("neutralize", False)) and abs(q) > 1e-9))


def _steps(ps, dt):
    return max(1, int(round(float(ps) / float(dt))))


def render_mdp(kind, eng, ref_p=None):
    """按 config.yaml 的真实参数渲染一个 mdp。"""
    c = eng
    cm = c["common"]
    dt = cm["dt"]
    remd = c.get("remd") or {}
    remd_on = bool(remd.get("enabled"))
    L = []

    if kind == "em":
        L += [f"integrator          = {c['em']['integrator']}",
              f"emtol               = {c['em']['emtol']}",
              f"emstep              = {c['em']['emstep']}",
              f"nsteps              = {c['em']['nsteps']}"]
    else:
        eq = c["equil"]
        # REMD 时温度由 mdruns 按副本替换；非 REMD 直接写实际温度。
        tval = "__TEMPERATURE__" if remd_on else eq["temperature"]
        if kind == "nvt":
            nsteps = _steps(eq["nvt_time"], dt)
            head = [f"nsteps              = {nsteps}        ; {eq['nvt_time']} ps",
                    "", "continuation        = no",
                    "gen_vel             = yes",
                    f"gen_temp            = {tval}",
                    "gen_seed            = __SEED__        ; 按重复/温度编号替换"]
        elif kind == "npt":
            nsteps = _steps(eq["npt_time"], dt)
            head = [f"nsteps              = {nsteps}        ; {eq['npt_time']} ps",
                    "", "continuation        = yes", "gen_vel             = no"]
        else:
            nsteps = _steps(float(c["prod"]["time_ns"]) * 1000.0, dt)
            head = [f"nsteps              = {nsteps}        ; {c['prod']['time_ns']} ns",
                    "", "continuation        = yes", "gen_vel             = no"]
        L += ["integrator          = md", f"dt                  = {dt}"] + head

    # --- 非键相互作用 ---
    L += ["", "; --- 非键相互作用 ---",
          "cutoff-scheme       = Verlet",
          f"nstlist             = {cm['nstlist']}",
          "ns_type             = grid",
          f"coulombtype         = {cm['coulombtype']}",
          f"rcoulomb            = {cm['rcoulomb']}",
          f"rvdw                = {cm['rvdw']}",
          f"DispCorr            = {cm['dispcorr']}",
          f"pbc                 = {cm['pbc']}"]

    if kind != "em":
        eq = c["equil"]
        # 控温组必须真实存在。GROMACS 只有在体系里真的有离子时才会定义
        # 「Water_and_ions」这个组；纯水体系（本项目：净电荷 0 + 浓度 0）里
        # 只有「Water」。写死 Water_and_ions 会让 grompp 直接报
        # "Group Water_and_ions ... was not found"，模拟开不了。
        if _has_ions(c):
            tc_grps = "Protein Water_and_ions"
        else:
            tc_grps = "Protein Water"
        # --- 键长约束 ---
        if cm["constraints"] and cm["constraints"] != "none":
            L += ["", f"constraints         = {cm['constraints']}",
                  "constraint-algorithm= lincs"]
        else:
            L += ["", "constraints         = none"]

        # --- 控温 ---
        L += ["", f"tcoupl              = {eq['tcoupl']}",
              f"tc-grps             = {tc_grps}",
              f"tau_t               = {eq['tau_t']} {eq['tau_t']}",
              f"ref_t               = {tval} {tval}"]

        # --- 控压 ---
        if kind == "nvt":
            L += ["", "pcoupl              = no"]
        elif kind == "npt":
            L += ["", f"pcoupl              = {eq['pcoupl']}", "pcoupltype          = isotropic",
                  f"tau_p               = {eq['tau_p']}", f"ref_p               = {eq['ref_p']}",
                  f"compressibility     = {eq['compress']}"]
        else:
            # REMD 默认 NVT：所有副本体积固定，避免交换时体积不一致。
            if remd_on and str(remd.get("ensemble", "NVT")).upper() == "NVT":
                L += ["", "pcoupl              = no"]
            else:
                L += ["", f"pcoupl              = {c['prod']['pcoupl']}", "pcoupltype          = isotropic",
                      f"tau_p               = {c['prod']['tau_p']}",
                      f"ref_p               = {ref_p if ref_p is not None else '__REFP__'}"
                      + ("" if ref_p is not None else "      ; 由调度器逐条件替换"),
                      f"compressibility     = {eq['compress']}"]

        # --- 输出间隔（界面上的「轨迹保存间隔 / 能量保存间隔 / 日志输出间隔」）---
        # 平衡段只有 50 ps；nstlog 若仍是 25000，日志只在结束时写一行，
        # 界面会整段显示 0/50 ps。平衡段统一收紧到 1000 步（2 ps）。
        log_steps = (int(c['prod']['nstlog']) if kind == "prod"
                     else min(int(c['prod']['nstlog']), 1000))
        L += ["", "nstcalcenergy       = 100",
              f"nstxout-compressed  = {_steps(c['prod']['nstxout_ps'], dt)}",
              f"nstenergy           = {_steps(c['prod']['nstenergy_ps'], dt)}",
              f"nstlog              = {log_steps}"]
    if kind == "prod":
        # 恒力条件由 conditions.apply_to_mdp() 在这里插入 pull 段；
        # 静水压/单轴条件保持为空。
        L += ["", "__PULL__"]
    return "\n".join(L) + "\n"


def write_mdp(md, eng):
    d = os.path.join(md, "mdp")
    os.makedirs(d, exist_ok=True)
    written = []
    for kind, ref in (("em", None), ("nvt", None), ("npt", None), ("prod", None)):
        name = "prod_template.mdp" if kind == "prod" else f"{kind}.mdp"
        path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"; 由 tools/mdconfig.py 于 {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"按 config.yaml 渲染，请勿手工修改\n")
            f.write(render_mdp(kind, eng, ref))
        written.append(path)
    return written


def _sh(v):
    """把 Python 值写成 shell 字面量。"""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "'\\''") + "'"


def _choose_system_sig(eng, root, target_style):
    """选一个与现有 03_system 兼容的体系指纹写法。

    本机与 WSL 的结构绝对路径不同（D:\\... vs /mnt/d/...），但体系可能是
    同一套。若现有 .system_sig 匹配某一种写法，就沿用那种写法，避免把
    "只是路径写法不同"误判成体系变化并归档已有轨迹。
    """
    existing = ""
    try:
        with open(os.path.join(root, "03_system", ".system_sig"),
                  encoding="utf-8", errors="replace") as f:
            existing = (f.read() or "").strip()
    except OSError:
        pass
    native = system_signature(eng, "native")
    wsl = system_signature(eng, "wsl")
    if existing:
        if existing == native:
            return native, "native"
        if existing == wsl:
            return wsl, "wsl"
    if target_style == "wsl":
        return wsl, "wsl"
    return native, "native"


def _atomic_write_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.tmp.%d" % (os.path.basename(path), os.getpid()))
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def build_analysis_json(cfg, eng, meta_conds):
    """从 config.yaml 生成 analysis.json 内容（mdanalysis/qc/summary 的唯一口径）。"""
    ana = dict(eng["analysis"])
    ana["pairs"] = [
        {"name": str(p.get("name", "")).strip(),
         "res1": p.get("res1"), "atom1": str(p.get("atom1", "")).strip(),
         "res2": p.get("res2"), "atom2": str(p.get("atom2", "")).strip()}
        for p in (cfg.get("dist_pairs") or [])
        if str(p.get("name", "")).strip()
    ]
    ana["fig"] = dict(eng["figure"])
    # v1.1 新增分析开关（界面第 ⑥ 页）；缺省全开，旧 analysis.json 仍能跑。
    ana.update({
        "hbond": bool(cfg.get("ana.hbond", True)),
        "saltbridge": bool(cfg.get("ana.saltbridge", True)),
        "cluster": bool(cfg.get("ana.cluster", True)),
        "electrostatics": bool(cfg.get("ana.electrostatics", True)),
        "apbs_frames": int(cfg.get("ana.apbs_frames", 3) or 0),
        "conditions": meta_conds,
        "force_scan": bool(any(c.get("kind") == "constant_force" for c in meta_conds)),
    })
    return ana


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, help="config.yaml 路径")
    ap.add_argument("--root", required=True, help="项目根目录")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--analysis-only", action="store_true",
                    help="只重新渲染 04_md/analysis.json（不改 run_meta/mdp，可安全用于收尾前刷新分析参数）")
    a = ap.parse_args()

    root = os.path.realpath(a.root)
    md = os.path.join(root, "04_md")
    os.makedirs(md, exist_ok=True)

    with open(a.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    eng = to_engine(cfg) if to_engine else _fallback_engine(cfg)
    eng["project"]["workdir"] = root

    # ---- 压强条件 ----
    rows = [r for r in (cfg.get("pressure_conditions") or [])
            if str(r.get("tag", "")).strip() not in ("", "None")]
    if not rows:
        sys.exit("[mdconfig] config.yaml 里没有任何有效的压强条件（pressure_conditions 为空）")

    reps = max(int(eng["run"]["replicas"]), 1)
    par = max(int(eng["run"]["parallel"]), 1)
    nt = max(int(eng["run"]["nthreads"]), 1)
    prod_ns = float(eng["prod"]["time_ns"])
    dt = float(eng["common"]["dt"])

    seen, entries, meta_conds = {}, [], []
    for r in rows:
        c = condmod.normalize(r, prod_ns)
        s_ = c["slug"]
        if s_ in seen:
            if not a.quiet:
                print(f"[mdconfig] 跳过重复条件 {c['display']}（标签「{c['tag']}」）")
            continue
        seen[s_] = True
        entries.append(c)
        meta_conds.append(dict(c))

    if a.analysis_only:
        ana = build_analysis_json(cfg, eng, meta_conds)
        _atomic_write_text(os.path.join(md, "analysis.json"),
                           json.dumps(ana, ensure_ascii=False, indent=2))
        if not a.quiet:
            print("[mdconfig] 已仅刷新 analysis.json（run_meta / mdp 未改动）")
        return 0

    # ---- 随机种子 ----
    manual_seed = "手动" in str(eng["run"]["seed_mode"])
    seed_base = int(cfg.get("run.seed", 42) or 42)

    # ---- config.sh（唯一 shell 参数源，界面 54 个参数全部落到这里）----
    rt = runtime_cfg(cfg)
    # 执行环境：auto + Windows + REMD -> WSL；WSL 时把实际 gmx/python
    # 写进 run_meta（只影响本次执行，不改 config.yaml 里的原生设置）。
    rt = execenv.resolve_runtime(
        rt, root, remd_enabled=bool(eng.get("remd", {}).get("enabled")))
    target_style = "wsl" if rt.get("exec_env") == "wsl" else "native"
    sig, sig_style = _choose_system_sig(eng, root, target_style)
    em_sig = em_signature(eng)
    crit = eng["forcefield"]["termini"]
    L = [
        "#!/usr/bin/env bash",
        "# ============================================================",
        "# 本文件由 tools/mdconfig.py 从 config.yaml 自动渲染，请勿手工修改。",
        "# 界面里改完参数后点「开始运行」会重写本文件。",
        "#",
        "# ⚠ 本文件是【参数快照】，不是执行入口。真正被读取的是：",
        "#     run_meta.json   -> 调度（tools/mdruns.py：重复数/并发/线程/种子/压强条件/运行环境）",
        "#     mdp/*.mdp       -> GROMACS（能量最小化、平衡、生产；含全部模拟参数）",
        "#     analysis.json   -> 分析出图（tools/mdanalysis.py / gui.engine）",
        "#   本文件里只有下面标了【生效】的变量会被脚本读取；",
        "#   其余变量仅供人工查看，**改了不会改变模拟结果**。要改参数请在界面里改。",
        f"# 生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "# ============================================================",
        "",
        "# ---- 体系/EM 指纹（快照；判断重建用的是 run_meta.json 里的同名键）----",
        f"SYSTEM_SIG={sig}",
        f"EM_SIG={em_sig}",
        "",
        "# ---- 【生效】源配置（build_system.sh / make_figures.sh 读它）----",
        f"CONFIG_YAML={_sh(rel_under_root(a.config, root))}",
        "",
        "# ---- 项目 / 序列（快照）----",
        f"SEQ={_sh(eng['seq']['sequence'])}",
        f"FIRST_RESID={eng['seq']['first_resid']}",
        f"RESUME={1 if eng['project']['resume'] else 0}",
        "",
        "# ---- 力场 / 水模型（快照）----",
        f"FF={_sh(eng['forcefield']['ff'])}",
        f"WATER={_sh(eng['forcefield']['water'])}",
        f"TERMINI={_sh(crit)}",
        f"IGNH={1 if eng['forcefield']['ignh'] else 0}",
        "",
        "# ---- 盒子（快照）----",
        f"BOX_TYPE={_sh(eng['box']['type'])}",
        f"BOX_DIST={eng['box']['distance']}",
        f"BOX_CENTER={1 if eng['box']['center'] else 0}",
        "",
        "# ---- 离子（快照）----",
        f"ION_CONC={eng['ions']['conc']}",
        f"ION_PNAME={_sh(eng['ions']['pname'])}",
        f"ION_NNAME={_sh(eng['ions']['nname'])}",
        f"ION_NEUTRALIZE={1 if eng['ions']['neutralize'] else 0}",
        "",
        "# ---- 多拷贝体系（真正生效的是 run_meta.json 的 system 段）----",
        "",
        "# ---- 能量最小化（快照；EM 参数在 mdp/em.mdp 里）----",
        f"EM_INTEGRATOR={_sh(eng['em']['integrator'])}",
        f"EM_TOL={eng['em']['emtol']}",
        "",
        "# ---- 预平衡 / 生产（快照；真正生效的是 mdp/*.mdp）----",
        f"EQ_TEMPERATURE={eng['equil']['temperature']}   # 【生效】tools/qc_balance.py 读它",
        f"EQ_REF_P={eng['equil']['ref_p']}          # 【生效】tools/qc_balance.py 读它",
        f"NVT_PS={eng['equil']['nvt_time']}",
        f"NPT_PS={eng['equil']['npt_time']}",
        f"DT_PS={dt}",
        "",
        "# ---- 随机种子（快照；调度读 run_meta.json）----",
        f"SEED_BASE={seed_base}",
        f"MANUAL_SEED={1 if manual_seed else 0}",
        "",
        "# ---- 压强条件: \"标签:ref_p(bar)\"（快照；调度读 run_meta.json）----",
        "CONDITIONS=(",
    ]
    for c in entries:
        refp = c.get("ref_p", "")
        L.append(f'  "{c["slug"]}:{refp}#{c["kind"]}"')
    L += [
        ")",
        "",
        f"N_REPLICAS={reps}                 # 每个压强条件跑几条（不同随机种子）",
        f"PARALLEL={par}                   # 同时跑几条",
        f"NTOMP={nt}                      # 每条占用几个线程",
        "",
        "# ---- 生产模拟（快照；真正生效的是 mdp/prod_template.mdp）----",
        f"PROD_NS={prod_ns}",
        "",
        "# ---- 分析与出图（ANA_* 是快照；FIG_*【生效】）----",
        f"ANA_DISCARD_NS={eng['analysis']['discard_ns']}",
        f"ANA_STRIDE={eng['analysis']['stride']}",
        f"FIG_TOOL={_sh(eng['figure']['tool'])}          # 【生效】make_figures.sh 读它",
        f"FIG_DPI={eng['figure']['dpi']}                # 【生效】make_figures.sh 读它",
        "",
        "# ---- 运行环境（快照；真正生效的是 run_meta.json 的 runtime 段）----",
        "# 真正的调度由 tools/mdruns.py 负责，它读 04_md/run_meta.json。",
        f"RUNTIME_DEVICE={_sh(rt.get('device', '自动（有 GPU 就用）'))}",
        f"RUNTIME_GPU_ID={rt.get('gpu_id', 0) or 0}",
        f"RUNTIME_NTOMP={rt.get('ntomp', 0) or 0}",
        f"RUNTIME_PARALLEL={rt.get('parallel', 0) or 0}",
        f"RUNTIME_GMX_PATH={_sh(rt.get('gmx_path', ''))}",
        "",
    ]
    _atomic_write_text(os.path.join(md, "config.sh"), "\n".join(L))

    # ---- mdp ----
    written = write_mdp(md, eng)

    # ---- analysis.json（mdanalysis.py 读它）----
    ana = build_analysis_json(cfg, eng, meta_conds)
    _atomic_write_text(os.path.join(md, "analysis.json"),
                       json.dumps(ana, ensure_ascii=False, indent=2))

    # ---- run_meta.json ----
    # 界面读它；tools/mdruns.py（跨平台调度器）也读它。
    # 原先调度全靠 bash `source config.sh`，Python 侧没法复用；现在把调度
    # 真正需要的标量都放进来，mdruns.py 就不用再去解析 bash 文件了。
    try:
        with open(a.config, "rb") as _cf:
            config_sha = hashlib.sha256(_cf.read()).hexdigest()
    except OSError:
        config_sha = ""
    meta = {"schema": 3,
            "project_name": str(eng["project"]["name"] or "ITIM2_MD"),
            "sequence": str(eng["seq"]["sequence"] or ""),
            "first_resid": int(eng["seq"]["first_resid"]),
            "forcefield": dict(eng.get("forcefield") or {}),
            "box": dict(eng.get("box") or {}),
            "ions": dict(eng.get("ions") or {}),
            "system": dict(eng.get("system") or {}),
            "remd": dict(eng.get("remd") or {}),
            "temperature_K": float(eng["equil"]["temperature"]),
            # 断点续跑开关：mdruns.py 读它。关掉时，被中断的那一段会丢弃
            # .cpt 检查点从头重跑（已完成段仍然跳过）。
            "resume": 1 if eng["project"]["resume"] else 0,
            "replicas": reps, "parallel": par, "nthreads": nt,
            "prod_ns": prod_ns, "dt_ps": dt,
            # REMD 时，一个 (条件 × 重复) 是一个“组”，不是 nrep 个任务；
            # 真正的每条轨迹数 = n_tasks × remd.replicas。
            "n_tasks": len(meta_conds) * reps,
            "n_trajectories": len(meta_conds) * reps
                              * (int(eng["remd"]["replicas"]) if eng["remd"]["enabled"] else 1),
            "system_sig": sig, "em_sig": em_sig,
            "signature_style": sig_style,
            "seed_base": seed_base, "manual_seed": 1 if manual_seed else 0,
            "nvt_ps": float(eng["equil"]["nvt_time"]),
            "npt_ps": float(eng["equil"]["npt_time"]),
            "config_yaml": rel_under_root(a.config, root),
            "config_sha256": config_sha,
            "runtime": rt,
            "conditions": meta_conds,
            "condition_schema": 3,
            "structure": eng.get("structure") or {},
            "experiment_cd": eng.get("experiment_cd") or {},
            "beta_mode": str((eng.get("analysis") or {}).get("beta_mode", "E")),
            "force_scan": bool(any(c.get("kind") == "constant_force" for c in meta_conds))}
    try:
        with open(os.path.join(root, "02_structure", "structure_source.json"),
                  encoding="utf-8") as f:
            rec = json.load(f) or {}
        # v1.x 的记录里是绝对路径；统一转成相对工作区根的相对路径存进 run_meta
        for k in ("source_path", "output_path"):
            if isinstance(rec.get(k), str):
                rec[k] = rel_under_root(rec[k], root)
        meta["structure_record"] = rec
    except Exception:
        meta["structure_record"] = {}
    _atomic_write_text(os.path.join(md, "run_meta.json"),
                       json.dumps(meta, ensure_ascii=False, indent=2))

    if not a.quiet:
        print(f"[mdconfig] 条件 {len(meta_conds)} 个 x 重复 {reps} = "
              f"{len(meta_conds)*reps} 条轨迹")
        for c in meta_conds:
            print(f"           {c['slug']:>14s} {c['display']:<28s} {c['tag']}")
        print(f"[mdconfig] 体系指纹 {sig}（序列 {eng['seq']['sequence']} / "
              f"{eng['forcefield']['ff']}+{eng['forcefield']['water']} / "
              f"{eng['box']['type']} {eng['box']['distance']} nm / "
              f"{eng['ions']['conc']} M {eng['ions']['pname']}{eng['ions']['nname']}）")
        print(f"[mdconfig] 已写入 config.sh、analysis.json、run_meta.json 与 mdp/ 下 "
              f"{len(written)} 个 mdp")


if __name__ == "__main__":
    main()
