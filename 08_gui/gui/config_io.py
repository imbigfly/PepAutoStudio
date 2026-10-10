# -*- coding: utf-8 -*-
"""
config.yaml 读写与参数校验

设计要点：界面里下拉框显示的是中文（例如「立方体 cubic」），
但执行引擎需要的是底层取值（例如 cubic）。两者的转换统一放在本模块，
避免散落在界面代码里。
"""
import os
import yaml
from . import schema

# ---------------------------------------------------------------- 显示值 -> 引擎值
FF_MAP    = {"amber14sb": "amber14sb", "amber99sb-ildn": "amber99sb-ildn",
             "charmm27": "charmm27", "oplsaa": "oplsaa"}
WATER_MAP = {"TIP3P": "tip3p", "TIP4P": "tip4p", "TIP4P/Ew": "tip4pew",
             "SPC": "spc", "SPC/E": "spce", "OPC": "opc"}

# 各力场自带哪些水模型文件 —— 实测自本机 GROMACS 2026.3 的 *.ff 目录。
# 选了不在表里的组合，pdb2gmx 会中途报错，所以这里提前拦住。
WATER_OK = {
    "amber14sb":     {"TIP3P", "TIP4P/Ew", "SPC", "SPC/E", "OPC"},
    "amber19sb":     {"TIP3P", "TIP4P/Ew", "SPC", "SPC/E", "OPC"},
    "amber99sb-ildn": {"TIP3P", "TIP4P", "TIP4P/Ew", "SPC", "SPC/E"},
    "charmm27":      {"TIP3P", "TIP4P", "SPC", "SPC/E"},
    "oplsaa":        {"TIP3P", "TIP4P", "TIP4P/Ew", "SPC", "SPC/E"},
}
# AMBER 系力场在 pdb2gmx 里没有端基菜单，不能改用中性端基
FF_NO_TER_MENU = {"amber14sb", "amber19sb", "amber99sb-ildn"}


def _project_root() -> str:
    return os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def _gmx_top_dir():
    """本项目自带 GROMACS 的拓扑库目录（力场 .ff 都在这儿）。找不到返回 None。"""
    cands = [
        os.path.join(_project_root(), "01_setup", "envs", "md", "share", "gromacs", "top"),
        "/usr/local/share/gromacs/top", "/usr/share/gromacs/top",
    ]
    for c in cands:
        if os.path.isdir(c):
            return c
    return None


def ff_has_termini_menu(ff: str):
    """这个力场到底能不能改端基（pdb2gmx -ter 会不会弹菜单）？

    判据：力场目录里有没有 `[ termini ]` 段。GROMACS 只有看到它才会询问端基。
    实测本机 GROMACS 2026.3 的 17 个力场目录里**一个都没有**，所以「中性端基」
    在当前环境下一定跑不通 —— 与其等建体系跑到一半才崩，不如在这里提前拦住。

    返回 True/False；无法判断（找不到拓扑库/力场目录）时返回 None，此时不拦。
    """
    top = _gmx_top_dir()
    if not top:
        return None
    d = os.path.join(top, ff + ".ff")
    if not os.path.isdir(d):
        return None
    try:
        for fn in os.listdir(d):
            p = os.path.join(d, fn)
            if not os.path.isfile(p):
                continue
            try:
                with open(p, errors="replace") as f:
                    for ln in f:
                        if ln.lstrip().startswith("[") and "termini" in ln:
                            return True
            except OSError:
                continue
    except OSError:
        return None
    return False
BOX_MAP   = {"立方体 cubic": "cubic", "十二面体 dodecahedron": "dodecahedron"}
EM_MAP    = {"最陡下降 steep": "steep", "共轭梯度 cg": "cg"}
TERMINI_MAP = {"带电端基 NH3+ / COO-": "charged",
               "中性端基 NH2 / COOH": "neutral",
               "封端 ACE / NME": "capped"}
CATION_MAP = {"Na+": "NA", "K+": "K", "MG2+": "MG", "CA2+": "CA"}
ANION_MAP  = {"Cl-": "CL", "BR-": "BR", "IOD-": "IOD"}


_POS_AA = set("KR")     # 赖氨酸、精氨酸：生理 pH 下带 +1
_NEG_AA = set("DE")     # 天冬氨酸、谷氨酸：带 -1


def net_charge(sequence: str, termini: str = "charged") -> int:
    """按生理 pH 从序列估算净电荷。

    只数 K/R（+1）与 D/E（-1）。两端若都是带电端基，N 端 +1、C 端 -1 正好抵消，
    所以端基设置不改变总电荷；换成中性端基同样是抵消的。

    之前界面上「净电荷（自动计算）」其实是个写死的 0，改了序列也不会变——
    这会让下游的加离子/控温组判断用错值，所以这里改成真算。
    """
    s = (sequence or "").strip().upper()
    q = sum(1 for a in s if a in _POS_AA) - sum(1 for a in s if a in _NEG_AA)
    if termini == "capped":
        pass  # ACE/NME 封端：两端都不带电
    return int(q)


def has_ions(engine_cfg: dict) -> bool:
    """这个体系里到底会不会出现离子？

    两种来源：① 显式给了盐浓度；② 开了中和且肽段净电荷不为 0。
    两者都不成立 -> 纯水体系，GROMACS 不会定义「Water_and_ions」这个索引组，
    控温组只能写「Water」。（写错会让 grompp 直接报 Group ... was not found）
    """
    ion = (engine_cfg or {}).get("ions") or {}
    conc = float(ion.get("conc", 0.0) or 0.0)
    neut = bool(ion.get("neutralize", False))
    q = float(((engine_cfg or {}).get("seq") or {}).get("net_charge", 0) or 0)
    return conc > 0.0 or (neut and abs(q) > 1e-9)


def tc_grps(engine_cfg: dict) -> str:
    """控温组名（必须与体系里真实存在的组一致）。"""
    return "Protein Water_and_ions" if has_ions(engine_cfg) else "Protein Water"


def _as_int(v, default=0):
    """把 '0' / 0 / '-1' / '' 这类值安全地转成 int。"""
    try:
        return int(float(str(v).strip() or default))
    except (TypeError, ValueError):
        return default


def to_engine(cfg: dict) -> dict:
    """把界面配置转换成执行引擎可直接使用的字典。"""
    g = cfg.get
    _seq = (g("seq.sequence", "") or "").strip().upper()
    _term = TERMINI_MAP.get(g("ff.termini"), "charged")
    return {
        "project": {
            "name": g("project.name", "ITIM2_MD"),
            "workdir": g("project.workdir") or os.getcwd(),
            "resume": bool(g("project.resume", True)),
        },
        "seq": {
            "sequence": _seq,
            "first_resid": int(g("seq.first_resid", 700)),
            # 由序列现算，不信任界面里存的那个数（它可能是改序列之前的旧值）
            "net_charge": net_charge(_seq, _term),
        },
        "forcefield": {
            "ff": FF_MAP.get(g("ff.forcefield"), "amber14sb"),
            "water": WATER_MAP.get(g("ff.water"), "tip3p"),
            "termini": TERMINI_MAP.get(g("ff.termini"), "charged"),
            "ignh": bool(g("ff.ignh", True)),
        },
        "box": {
            "type": BOX_MAP.get(g("box.type"), "cubic"),
            "distance": float(g("box.distance", 1.0)),
            "center": bool(g("box.center", True)),
        },
        "ions": {
            "conc": float(g("ion.conc", 0.0)),
            "pname": CATION_MAP.get(g("ion.cation"), "NA"),
            "nname": ANION_MAP.get(g("ion.anion"), "CL"),
            "neutralize": bool(g("ion.neutralize", True)),
        },
        "em": {
            "integrator": EM_MAP.get(g("em.integrator"), "steep"),
            "emtol": float(g("em.emtol", 1000.0)),
            "emstep": float(g("em.emstep", 0.01)),
            "nsteps": int(g("em.nsteps", 50000)),
        },
        "equil": {
            "temperature": float(g("eq.temperature", 298.15)),
            "tcoupl": g("eq.tcoupl", "V-rescale"),
            "tau_t": float(g("eq.tau_t", 0.1)),
            "nvt_time": float(g("eq.nvt_time", 500.0)),
            "pcoupl": g("eq.pcoupl", "C-rescale"),
            "ref_p": float(g("eq.ref_p", 1.0)),
            "tau_p": float(g("eq.tau_p", 2.0)),
            "compress": float(g("eq.compress", 4.5e-5)),
            "npt_time": float(g("eq.npt_time", 500.0)),
        },
        "common": {
            "dt": float(g("common.dt", 0.002)),
            "constraints": g("common.constraints", "h-bonds"),
            "coulombtype": g("common.coulombtype", "PME"),
            "rcoulomb": float(g("common.rcoulomb", 1.0)),
            "rvdw": float(g("common.rvdw", 1.0)),
            "dispcorr": g("common.dispcorr", "EnerPres"),
            "nstlist": int(g("common.nstlist", 20)),
            "pbc": g("common.pbc", "xyz"),
        },
        "prod": {
            "time_ns": float(g("prod.time", 100.0)),
            "nstxout_ps": float(g("prod.nstxout", 5.0)),
            "pcoupl": g("prod.pcoupl", "Parrinello-Rahman"),
            "tau_p": float(g("prod.tau_p", 5.0)),
            "nstenergy_ps": float(g("prod.nstenergy", 5.0)),
            "nstlog": int(g("prod.nstlog", 25000)),
        },
        "run": {
            "replicas": int(g("run.replicas", 1)),
            "seed_mode": g("run.seed_mode", "自动（按重复编号递增）"),
            "seed": int(g("run.seed", 42) or 42),
            "nthreads": int(g("run.nthreads", 4)),
            "parallel": int(g("run.parallel", 2)),
        },
        "analysis": {
            "discard_ns": float(g("ana.discard_ns", 5.0)),
            "stride": int(g("ana.stride", 10)),
            "ss_method": g("ana.ss_method", "DSSP 八类（H G I E B T S C）"),
            "items": list(g("ana.items", []) or []),
        },
        "figure": {
            "tool": g("fig.tool", "PyMOL"),
            "dpi": int(g("fig.dpi", 300)),
        },
        "pressure_conditions": list(cfg.get("pressure_conditions", [])),
        "dist_pairs": list(cfg.get("dist_pairs", [])),
        # 运行环境（跨平台）：device/gpu_id/ntomp/parallel/gmx_path/mdrun_flags。
        # 界面按扁平键 "runtime.xxx" 读写，这里拼成嵌套 dict 给引擎用。
        "runtime": runtime_dict(cfg),
    }


RUNTIME_KEYS = ("device", "gpu_id", "ntomp", "parallel", "gmx_path", "mdrun_flags")


def runtime_dict(cfg: dict) -> dict:
    """runtime.* 的扁平键 -> dict（兼容嵌套 runtime: 写法）。"""
    nested = cfg.get("runtime")
    out = dict(nested) if isinstance(nested, dict) else {}
    for k in RUNTIME_KEYS:
        v = cfg.get("runtime." + k)
        if v is not None:
            out[k] = v
    return out


# ------------------------------------------------------------------ 校验
def validate(cfg: dict):
    """返回 [(级别, 参数键, 提示文字)]，级别 ∈ {'error','warn','info'}"""
    out = []
    val = {f.key: cfg.get(f.key, f.default) for f in schema.all_fields()}

    def add(lv, key, msg):
        out.append((lv, key, msg))

    # --- 逐字段范围校验 ---
    for f in schema.all_fields():
        v = val.get(f.key, f.default)
        if f.widget in ("int", "float") and not f.locked:
            try:
                x = float(v)
            except (TypeError, ValueError):
                add("error", f.key, f"「{f.label}」必须是数字，当前值为 “{v}”")
                continue
            if f.vmin is not None and x < f.vmin:
                add("error", f.key, f"「{f.label}」不能小于 {f.vmin}（当前 {x}）")
            if f.vmax is not None and x > f.vmax:
                add("error", f.key, f"「{f.label}」不能大于 {f.vmax}（当前 {x}）")
        if f.widget == "text" and f.key == "seq.sequence":
            seq = str(v or "").strip().upper()
            bad = sorted(set(seq) - set("ACDEFGHIKLMNPQRSTVWY"))
            if not seq:
                add("error", f.key, "「氨基酸序列」不能为空")
            elif bad:
                add("error", f.key, f"「氨基酸序列」含非法字符：{' '.join(bad)}")
        if f.widget == "text" and f.key == "project.name":
            if not str(v or "").strip():
                add("error", f.key, "「项目名称」不能为空")
        if f.key == "project.workdir":
            p = str(v or "").strip()
            if not p:
                add("warn", f.key, "「工作目录」为空，将使用当前目录")
            else:
                projroot = os.path.realpath(
                    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
                if os.path.realpath(p) != projroot:
                    add("info", f.key,
                        f"「工作目录」配置为 {p}，与本项目实际位置 {projroot} 不一致；"
                        "所有步骤一律按项目实际位置执行（此项已锁定为自动值）。")

    # --- 力场 × 水模型 / 端基兼容性（照本机 GROMACS 实测目录） ---
    ff = str(val.get("ff.forcefield", "amber14sb"))
    wat = str(val.get("ff.water", "TIP3P"))
    ok_w = WATER_OK.get(ff)
    if ok_w is not None and wat not in ok_w:
        add("error", "ff.water",
            f"力场 {ff} 不带 {wat} 水模型（可用：{'、'.join(sorted(ok_w))}）。"
            f"继续运行会在 pdb2gmx 阶段失败，请改水模型或换力场。")
    if ff not in FF_MAP:
        add("error", "ff.forcefield", f"未知力场 {ff}")

    term = str(val.get("ff.termini", "带电端基 NH3+ / COO-"))
    if term.startswith("封端"):
        add("error", "ff.termini",
            "「封端 ACE / NME」无法由当前流程自动完成：需要端基残基预先存在于输入结构里。"
            "请改选「带电端基」或「中性端基」。")
    elif term.startswith("中性"):
        has_menu = ff_has_termini_menu(ff)
        if has_menu is False:
            add("error", "ff.termini",
                f"实测本机 GROMACS 的力场 {ff} 没有端基菜单（力场目录里没有任何 "
                f"[ termini ] 定义），pdb2gmx 不会询问端基，改成中性端基跑不通。\n"
                f"请改回「带电端基 NH3+ / COO-」——这也是 pH 7 下物理上正确的选择。")

    # --- 跨字段依赖 ---
    dt = float(val.get("common.dt", 0.002) or 0.002)
    cons = val.get("common.constraints", "h-bonds")
    if dt > 0.002 and cons == "none":
        add("error", "common.dt",
            "积分步长大于 2 fs 时必须启用键长约束（h-bonds），否则体系会崩溃")
    if dt > 0.002:
        add("warn", "common.dt",
            f"步长 {dt} ps 大于 2 fs。除非启用了氢质量重分配，否则结果不可信")

    # --- 压强条件的物理性提示 ---
    rows = cfg.get("pressure_conditions") or []
    if not rows:
        add("error", "pressure_conditions", "至少需要 1 组压强条件")
    kinds = set()
    for r in rows:
        try:
            p = float(r.get("ref_p", 1.0))
        except (TypeError, ValueError):
            add("error", "pressure_conditions", f"压强值 “{r.get('ref_p')}” 不是数字")
            continue
        if p <= 0:
            add("error", "pressure_conditions", f"压强必须为正数（当前 {p} bar）")
        elif p < 0.9:
            kinds.add("low")
        elif p > 100:
            kinds.add("high")
        else:
            kinds.add("normal")
    if "low" in kinds and "high" not in kinds:
        add("warn", "pressure_conditions",
            "当前只有「低于常压」的条件。低于 1 atm 属于减压，"
            "11 肽受到的实际作用力比热噪声还小 3 个数量级，几乎不可能产生构象差异。"
            "建议补充一个 1000–5000 bar 的高压条件做对照。")
    if "high" in kinds and "normal" not in kinds:
        add("warn", "pressure_conditions", "缺少 1 bar 常压对照组")

    # --- 采样量 ---
    reps = int(val.get("run.replicas", 1))
    if reps < 3:
        add("warn", "run.replicas",
            f"重复次数 = {reps}。单条轨迹无法区分「真实效应」与「随机涨落」，"
            "建议至少 3 条以给出误差棒。")

    total_ns = float(val.get("prod.time", 100.0)) * len(rows) * max(reps, 1)
    if total_ns > 1000:
        add("warn", "prod.time", f"总模拟量达 {total_ns:.0f} ns，按当前算力预计需要数周")

    # --- 分析参数 vs 轨迹长度 ---
    discard = float(val.get("ana.discard_ns", 5.0) or 0.0)
    prod_ns = float(val.get("prod.time", 100.0) or 100.0)
    if discard >= prod_ns:
        add("error", "ana.discard_ns",
            f"「丢弃平衡段」{discard} ns 不小于「生产时长」{prod_ns} ns，"
            "分析时会一帧都不剩。请调小丢弃时长，或延长生产模拟。")
    elif prod_ns > 0 and discard / prod_ns > 0.5:
        add("warn", "ana.discard_ns",
            f"丢弃平衡段占生产时长的 {discard / prod_ns * 100:.0f}%，"
            "留给统计的采样量偏少，误差棒会比较宽。")

    # --- 温度 ---
    T = float(val.get("eq.temperature", 298.15))
    if abs(T - 298.15) > 1e-6:
        add("info", "eq.temperature",
            f"温度为 {T} K。方案原值为 298.15 K（25 ℃）；"
            "若想贴近人体生理（37 ℃）应设为 310.15 K")

    if not any(lv == "error" for lv, _, _ in out):
        add("info", "general", "所有参数校验通过，可以开始运行")
    return out


# ------------------------------------------------------------------ 工期估算
def estimate(cfg: dict, ns_per_day: float = 53.0) -> dict:
    rows = cfg.get("pressure_conditions") or []
    reps = int(cfg.get("run.replicas", 1) or 1)
    t = float(cfg.get("prod.time", 100.0) or 100.0)
    par = max(int(cfg.get("run.parallel", 1) or 1), 1)
    nthreads = max(int(cfg.get("run.nthreads", 4) or 4), 1)
    n_runs = len(rows) * reps
    total_ns = n_runs * t

    # 并行效率：以 8 线程为基准，粗略按线程数折算单条速度
    # （指数 0.85 是经验值；ns_per_day 默认值 53.0 按本机实测标定——
    #   本项目推荐配置 2 条并发 × 4 线程 代入后得 ≈3.4 天，与实测合计 58.8 ns/day 吻合）
    base = ns_per_day * (nthreads / 8.0) ** 0.85
    days = (t / base) * (n_runs / par) if base > 0 else float("inf")
    # 轨迹体积：实测本体系（21,000 原子）XTC 压缩后每帧约 75 KB，
    # 即 100 ns / 5 ps = 20,000 帧 ≈ 1.5 GB/条（原先按 1.2 MB/帧估，偏大约 16 倍）
    frames = t * 1000.0 / float(cfg.get("prod.nstxout", 5.0) or 5.0)
    return {"n_conditions": len(rows), "replicas": reps, "n_runs": n_runs,
            "total_ns": total_ns, "days": days, "speed_per_run": base,
            "est_gb": frames * n_runs * 0.000075}


# ------------------------------------------------------------------ 读写
def save(cfg: dict, path: str):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("# ITIM-2 分子模拟配置  (由图形界面生成)\n")
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False, indent=2)


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    base = schema.default_config()
    base.update(data)
    return base
