# -*- coding: utf-8 -*-
"""
config.yaml 读写与参数校验

设计要点：界面里下拉框显示的是中文（例如「立方体 cubic」），
但执行引擎需要的是底层取值（例如 cubic）。两者的转换统一放在本模块，
避免散落在界面代码里。
"""
import os
import sys
import yaml

from . import runtime

sys.path.insert(0, os.path.join(runtime.project_root(), "tools"))
try:
    import conditions as condmod
except Exception:
    condmod = None
from . import schema

# ---------------------------------------------------------------- 显示值 -> 引擎值
FF_MAP    = {"amber14sb": "amber14sb", "amber99sb-ildn": "amber99sb-ildn",
             "AMBER99SB-ILDN-IDP": "amber99sb-ildn-idp",
             "charmm27": "charmm27", "oplsaa": "oplsaa"}
WATER_MAP = {"TIP3P": "tip3p", "TIP4P": "tip4p", "TIP4P/Ew": "tip4pew",
             "TIP4P-D": "tip4p-d",
             "SPC": "spc", "SPC/E": "spce", "OPC": "opc"}

# 各力场自带哪些水模型文件 —— 实测自本机 GROMACS 2026.3 的 *.ff 目录。
# 选了不在表里的组合，pdb2gmx 会中途报错，所以这里提前拦住。
WATER_OK = {
    "amber14sb":     {"TIP3P", "TIP4P/Ew", "SPC", "SPC/E", "OPC"},
    "amber19sb":     {"TIP3P", "TIP4P/Ew", "SPC", "SPC/E", "OPC"},
    "amber99sb-ildn": {"TIP3P", "TIP4P", "TIP4P/Ew", "SPC", "SPC/E"},
    "amber99sb-ildn-idp": {"TIP3P", "TIP4P", "TIP4P/Ew", "TIP4P-D",
                           "SPC", "SPC/E"},
    "charmm27":      {"TIP3P", "TIP4P", "SPC", "SPC/E"},
    "oplsaa":        {"TIP3P", "TIP4P", "TIP4P/Ew", "SPC", "SPC/E"},
}
# AMBER 系力场在 pdb2gmx 里没有端基菜单，不能改用中性端基
FF_NO_TER_MENU = {"amber14sb", "amber19sb", "amber99sb-ildn",
                  "amber99sb-ildn-idp"}


def _project_root() -> str:
    return runtime.project_root()


def _engine_path(value) -> str:
    """界面选文件得到的是 Windows 绝对路径；在 WSL 里执行时转成 /mnt/...。

    只在 PEPEASE_EXEC_ENV=wsl（适配层注入）时转换；本机路径原样保留。
    """
    p = str(value or "").strip()
    if not p:
        return p
    if os.environ.get("PEPEASE_EXEC_ENV", "").strip().lower() != "wsl":
        return p
    is_win = (p.startswith("\\\\") or
              (len(p) > 2 and p[1] == ":" and p[2] in "\\/"))
    if not is_win:
        return p
    try:
        tools = os.path.join(_project_root(), "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        from mdplatform import execenv
        return execenv.win_to_wsl(p)
    except Exception:
        return p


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
                with open(p, encoding="utf-8", errors="replace") as f:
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
STRUCTURE_MAP = {"AlphaFold 预测模型": "alphafold",
                 "上传 PDB/CIF": "upload",
                 "伸展链（仅诊断对照）": "extended"}
ARRANGEMENT_MAP = {"随机分散（推荐）": "random",
                   "平行 β 片层": "parallel_sheet",
                   "反平行 β 片层": "antiparallel_sheet"}
BETA_MODE_MAP = {"仅 E（严格 DSSP 扩展链）": "E",
                 "B+E（CD 口径，β-桥 + 扩展 β）": "B+E"}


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
        "structure": {
            "source": STRUCTURE_MAP.get(g("structure.source"),
                                         str(g("structure.source", "") or "").strip()),
            "path": _engine_path(g("structure.path", "")),
            "chain": str(g("structure.chain", "") or "").strip(),
            "role": str(g("structure.role", "production") or "production").strip(),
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
        "system": {
            "copies": max(1, int(g("system.copies", 1) or 1)),
            "arrangement": ARRANGEMENT_MAP.get(g("system.arrangement"), "random"),
            "target_conc_mM": float(g("system.target_conc_mM", 0.0) or 0.0),
            "assembly_seed": int(g("system.assembly_seed", 2026) or 2026),
            "min_sep_nm": float(g("system.min_sep_nm", 0.45) or 0.45),
            "sheet_spacing_nm": float(g("system.sheet_spacing_nm", 0.48) or 0.48),
        },
        "remd": {
            "enabled": bool(g("remd.enabled", False)),
            "replicas": max(2, int(g("remd.replicas", 16) or 16)),
            "tmin": float(g("remd.tmin", 298.15) or 298.15),
            "tmax": float(g("remd.tmax", 380.0) or 380.0),
            "ladder": "linear" if g("remd.ladder") == "线性分布" else "geometric",
            "exchange_ps": float(g("remd.exchange_ps", 2.0) or 2.0),
            "ensemble": "NPT" if str(g("remd.ensemble", "")).startswith("NPT") else "NVT",
            "equil_nvt_ps": float(g("remd.equil_nvt_ps", 50.0) or 0.0),
            "equil_npt_ps": float(g("remd.equil_npt_ps", 50.0) or 0.0),
            "ntomp": max(0, int(g("remd.ntomp", 0) or 0)),
            "concurrent": max(1, int(g("remd.concurrent", 1) or 1)),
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
            "label": str(g("run.label", "") or "").strip(),
            "replicas": int(g("run.replicas", 3)),
            "seed_mode": g("run.seed_mode", "自动（按重复编号递增）"),
            "seed": int(g("run.seed", 42) or 42),
            "nthreads": int(g("run.nthreads", 4)),
            "parallel": int(g("run.parallel", 2)),
        },
        "analysis": {
            "discard_ns": float(g("ana.discard_ns", 5.0)),
            "stride": int(g("ana.stride", 10)),
            "ss_method": g("ana.ss_method", "DSSP 八类（H G I E B T S C）"),
            "beta_mode": BETA_MODE_MAP.get(g("ana.beta_mode"),
                                              "E"),
            "items": list(g("ana.items", []) or []),
            "hbond": bool(g("ana.hbond", True)),
            "saltbridge": bool(g("ana.saltbridge", True)),
            "cluster": bool(g("ana.cluster", True)),
            "electrostatics": bool(g("ana.electrostatics", True)),
            "apbs_frames": int(g("ana.apbs_frames", 3) or 0),
        },
        "figure": {
            "tool": g("fig.tool", "PyMOL"),
            "dpi": int(g("fig.dpi", 300)),
        },
        "pressure_conditions": [
            condmod.normalize(r, float(g("prod.time", 100.0)))
            if condmod else dict(r)
            for r in (cfg.get("pressure_conditions") or [])
        ],
        "dist_pairs": list(cfg.get("dist_pairs", [])),
        # 运行环境（跨平台）：device/gpu_id/ntomp/parallel/gmx_path/mdrun_flags。
        # 界面按扁平键 "runtime.xxx" 读写，这里拼成嵌套 dict 给引擎用。
        "runtime": runtime_dict(cfg),
        "experiment_cd": {
            "enabled": bool(g("cd.enabled", False)),
            "spectrum_path": _engine_path(g("cd.spectrum_path", "")),
            "metadata_path": _engine_path(g("cd.metadata_path", "")),
            "notes": str(g("cd.notes", "") or "").strip(),
        },
    }


RUNTIME_KEYS = ("device", "gpu_id", "ntomp", "parallel", "gmx_path", "mdrun_flags",
                "exec_env", "wsl_distro", "wsl_env_root", "wsl_env_prefix",
                "wsl_gmx_path", "wsl_python", "wsl_micromamba", "wsl_mamba_root")

EXEC_ENV_MAP = {
    "自动（按任务选择）": "auto",
    "本机（Windows 原生）": "native",
    "WSL2（REMD 虚拟环境）": "wsl",
}


def runtime_dict(cfg: dict) -> dict:
    """runtime.* 的扁平键 -> dict（兼容嵌套 runtime: 写法）。"""
    nested = cfg.get("runtime")
    out = dict(nested) if isinstance(nested, dict) else {}
    for k in RUNTIME_KEYS:
        v = cfg.get("runtime." + k)
        if v is not None:
            out[k] = v
    # 界面下拉是中文；引擎只认 auto/native/wsl
    out["exec_env"] = EXEC_ENV_MAP.get(
        str(out.get("exec_env") or "").strip(),
        str(out.get("exec_env") or "auto").strip().lower() or "auto")
    return out


def effective_exec_env(cfg: dict) -> str:
    """按当前配置 + 平台推断实际执行环境（与引擎侧 execenv 规则一致）。"""
    mode = EXEC_ENV_MAP.get(
        str(cfg.get("runtime.exec_env") or "").strip(),
        "auto")
    if mode == "wsl":
        return "wsl" if sys.platform.startswith("win") else "native"
    if mode == "native":
        return "native"
    return "wsl" if (bool(cfg.get("remd.enabled")) and
                     sys.platform.startswith("win")) else "native"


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
                projroot = runtime.workspace_root()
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

    # --- 初始结构来源：缺文件就停，绝不静默回退直链 ---
    src_label = str(val.get("structure.source", "AlphaFold 预测模型"))
    src = STRUCTURE_MAP.get(src_label, src_label)
    if src not in ("alphafold", "upload", "extended"):
        add("error", "structure.source", f"未知结构来源：{src_label}")
    if src == "extended":
        add("warn", "structure.source",
            "当前明确选择「伸展链」：它可用于方法学诊断，但初始结构本身没有 β-折叠。"
            "若目标是解释 CD 中的 β 信号，应改用 AlphaFold 或上传结构。")
    elif src in ("alphafold", "upload"):
        p = str(val.get("structure.path", "") or "").strip()
        if not p:
            add("error", "structure.path", "已选择 AlphaFold/上传结构，但结构文件路径为空")
        else:
            pp = os.path.expandvars(os.path.expanduser(p))
            if not os.path.isabs(pp):
                pp = os.path.join(str(val.get("project.workdir", "") or "."), pp)
            if not os.path.isfile(pp):
                add("error", "structure.path",
                    f"结构文件不存在：{pp}。构建会停止；不会改用直链。")
            elif not pp.lower().endswith((".pdb", ".ent", ".cif", ".mmcif")):
                add("warn", "structure.path", "结构文件扩展名不是常见的 PDB/CIF 格式，仍会尝试读取。")
    role = str(val.get("structure.role", "production") or "production")
    if role not in ("production", "diagnostic"):
        add("error", "structure.role", "结构角色只能是 production 或 diagnostic")
    elif role == "diagnostic":
        add("info", "structure.role",
            "当前是诊断/方法学对照结构；报告会把它与正式生产结论分开。")

    # --- CD 实验数据：可选，但启用后路径与元数据必须真实存在 ---
    if bool(val.get("cd.enabled", False)):
        work = str(val.get("project.workdir", "") or ".")
        for key, label in (("cd.spectrum_path", "CD 原始谱"),
                           ("cd.metadata_path", "CD 元数据")):
            p = str(val.get(key, "") or "").strip()
            if not p:
                add("error", key, f"已启用 CD 数据，但「{label}」路径为空")
                continue
            pp = os.path.expandvars(os.path.expanduser(p))
            if not os.path.isabs(pp):
                pp = os.path.join(work, pp)
            if not os.path.isfile(pp):
                add("error", key, f"{label}文件不存在：{pp}")
        add("info", "cd.enabled",
            "CD 百分比与 DSSP 百分比是不同测量；报告只做口径与趋势对照，不会直接相减。")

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

    # --- 实验条件的物理性提示（三种物理量严格分开） ---
    rows = cfg.get("pressure_conditions") or []
    if not rows:
        add("error", "pressure_conditions", "至少需要 1 组实验条件")
    kinds = set()
    force_vals = []
    semis = []
    for r in rows:
        if condmod is None:
            c = dict(r)
        else:
            c = condmod.normalize(r, float(val.get("prod.time", 100.0)))
        kind = c.get("kind", "hydrostatic")
        kinds.add(kind)
        label = c.get("tag") or c.get("display") or kind
        if kind == "hydrostatic":
            p = c.get("ref_p")
            if p is None:
                add("error", "pressure_conditions", f"「{label}」静水压不是数字")
                continue
            if p <= 0:
                add("error", "pressure_conditions", f"压强必须为正数（当前 {p} bar）")
            elif p < 0.9:
                add("warn", "pressure_conditions",
                    f"「{label}」低于常压（{p} bar）：这是减压，11 肽受到的实际作用力"
                    "比热噪声还小 3 个数量级，几乎不可能产生构象差异。")
            elif 0.9 <= p <= 1.2:
                add("info", "pressure_conditions",
                    f"「{label}」是常压量级（{p} bar）。1.0 vs 1.16 bar 的合力只有"
                    "约 0.008–0.03 pN，比室温热噪声（≈4.1 pN·nm）小 100–500 倍，"
                    "100 ns 内大概率不可分辨——请把它当作阴性对照，不要强行解释差异。")
            elif p > 1000:
                add("warn", "pressure_conditions",
                    f"「{label}」= {p} bar 是强压缩条件，会显著改变体系，"
                    "不是生理条件；只能作为机制对照。")
        elif kind == "semiisotropic":
            pxy, pz = c.get("p_xy"), c.get("p_z")
            semis.append((label, pxy, pz))
            if pxy is None or pz is None or pxy <= 0 or pz <= 0:
                add("error", "pressure_conditions",
                    f"「{label}」单轴应力需要正的 p_xy 与 p_z")
            elif abs(pz - pxy) < (condmod.SEMI_DIFF_WARN_BAR if condmod else 100.0):
                add("warn", "pressure_conditions",
                    f"「{label}」xy/z 压差只有 {abs(pz-pxy):.4g} bar，"
                    "远低于 100 bar；100 ns 内大概率不可分辨。"
                    "这是方向性压力实验的阴性对照，不是有效刺激。")
                add("info", "pressure_conditions",
                    "单轴压缩是固定实验室轴的方向性压缩，肽段取向仍然自由；"
                    "它不是“肽段坐标系下始终垂直于肽链”的压力。")
        else:
            f = c.get("force_pN", 0.0)
            force_vals.append(f)
            if f < 0:
                add("error", "pressure_conditions", f"「{label}」力不能为负")
            elif 0 < f < 10:
                add("warn", "pressure_conditions",
                    f"「{label}」= {f} pN 低于/接近热噪声（≈4 pN），"
                    "在 ns–µs 尺度很难看到构象变化。")
            elif f > 2000:
                add("warn", "pressure_conditions",
                    f"「{label}」= {f} pN 会强制解折叠，属于破坏性机械实验，"
                    "不能当作生理条件。")
            if c.get("geometry") == "axial":
                add("info", "pressure_conditions",
                    f"「{label}」是沿肽链端到端的机械拉伸，不是垂直于肽段的压力。")
    if "constant_force" in kinds and 0.0 not in force_vals:
        add("warn", "pressure_conditions",
            "力扫描缺少 0 pN 对照。没有 0 pN 就无法区分“力导致的转变”与"
            "“本来就有的热涨落”，Bell 拟合也不可信。")
    if "constant_force" in kinds and len(set(force_vals)) < 3:
        add("warn", "pressure_conditions",
            "有效力档位少于 3 档，无法做 ln k vs F 的 Bell 拟合。"
            "建议先做 200/600/1200 pN 三档 + 0 pN 对照。")
    if "semiisotropic" in kinds and "hydrostatic" not in kinds:
        add("warn", "pressure_conditions",
            "只有单轴应力条件，缺少 1 bar 静水压基准；无法判断方向性压缩的净效应。")

    # --- 多拷贝体系（寡聚体） ---
    copies = int(val.get("system.copies", 1) or 1)
    conc = float(val.get("system.target_conc_mM", 0.0) or 0.0)
    arrangement = str(val.get("system.arrangement", "随机分散（推荐）"))
    if copies > 1:
        add("info", "system.copies",
            f"多拷贝体系：{copies} 条同序列链。等效浓度会在体系构建后按实际盒子体积"
            "写入日志和报告；不要把它当成 CD 的 µM 级实验浓度。")
        if "片层" in arrangement:
            add("warn", "system.arrangement",
                "片层模式把所有链预先摆成 β 片层，是“已聚集”阳性对照，"
                "不能用来证明 β 是自发形成的；报告会把两种模式分开写。")
        if copies >= 8:
            add("info", "system.copies",
                f"N={copies} 时原子数约按 {copies} 倍增长，机时也会显著增加；"
                "建议先做 4 链试点，再决定是否扩到 8/16。")
    if conc > 0:
        volume = 1660.5 * copies / conc          # nm^3
        edge = volume ** (1.0 / 3.0)
        atoms = volume * 100.0                   # 水约 33.4 个/nm^3 × 3 原子 + 肽
        if edge > 20.0 or atoms > 500000:
            add("error", "system.target_conc_mM",
                f"目标浓度 {conc:g} mM + {copies} 条链需要边长约 {edge:.1f} nm 的盒子"
                f"（约 {atoms/1e6:.1f} 百万原子），本机不可行。"
                "请把「目标浓度」设为 0，让软件按可算的盒子构建，再在报告里看等效浓度。")
        elif conc < 1.0 and copies >= 4:
            add("warn", "system.target_conc_mM",
                f"目标浓度 {conc:g} mM 属于 µM 量级，配 {copies} 条链需要边长 "
                f"{edge:.1f} nm 的盒子；单机通常跑不动。建议设为 0，按等效浓度口径报告。")
        elif edge < 4.0:
            add("warn", "system.target_conc_mM",
                f"目标浓度 {conc:g} mM 对应边长 {edge:.1f} nm 的盒子，"
                "可能小于肽段自身尺寸 + 两倍截断；请同时检查「边界距离 d」。")

    # --- 副本交换 REMD ---
    remd_on = bool(val.get("remd.enabled", False))
    exec_label = str(val.get("runtime.exec_env", "") or "自动（按任务选择）")
    exec_mode = EXEC_ENV_MAP.get(exec_label, "auto")
    if exec_mode == "wsl" and not sys.platform.startswith("win"):
        add("error", "runtime.exec_env",
            "「WSL2（REMD 虚拟环境）」只在 Windows 上可用；"
            "当前平台请改回「自动」或「本机」。")
    if remd_on and sys.platform.startswith("win"):
        if exec_mode == "native":
            add("error", "runtime.exec_env",
                "当前执行环境固定为「本机（Windows 原生）」，但 Windows 原生 "
                "GROMACS 没有外部 MPI（微软 MS-MPI 仅 2.0，GROMACS 要求 3.0+），"
                "REMD 的 -multidir 无法启动。\n"
                "请把「执行环境」改为「自动（按任务选择）」或"
                "「WSL2（REMD 虚拟环境）」，或关闭 REMD。")
        else:
            add("info", "remd.enabled",
                "已启用 REMD：整批任务（参数同步、后台调度、状态、暂停/停止、"
                "收尾分析）将切换到 WSL2 虚拟环境执行；开始前会自动检测 "
                "WSL 里的 MPI 版 GROMACS，缺失时可一键安装/修复。")
    elif remd_on:
        add("info", "remd.enabled",
            "已启用 REMD：当前平台需要 MPI 版 GROMACS；"
            "开始前会用 envcheck 检查外部 MPI 与 mpirun。")
    elif exec_mode == "wsl" and sys.platform.startswith("win"):
        add("info", "runtime.exec_env",
            "已固定使用 WSL2：即使关闭 REMD，整批任务也会在 WSL 里执行。")
    if remd_on:
        nrep = int(val.get("remd.replicas", 8) or 8)
        tmin = float(val.get("remd.tmin", 298.15) or 298.15)
        tmax = float(val.get("remd.tmax", 380.0) or 380.0)
        dt = float(val.get("common.dt", 0.002) or 0.002)
        ex_ps = float(val.get("remd.exchange_ps", 2.0) or 2.0)
        if tmax <= tmin:
            add("error", "remd.tmax",
                f"最高温度 {tmax:g} K 必须大于最低温度 {tmin:g} K")
        else:
            if str(val.get("remd.ladder", "")).startswith("线性"):
                temps = [tmin + i * (tmax - tmin) / (nrep - 1) for i in range(nrep)]
            else:
                ratio = (tmax / tmin) ** (1.0 / (nrep - 1))
                temps = [tmin * ratio ** i for i in range(nrep)]
            gaps = [temps[i + 1] - temps[i] for i in range(len(temps) - 1)]
            add("info", "remd.replicas",
                f"REMD 温度阶梯：{' / '.join('%.2f' % t for t in temps)} K；"
                f"相邻温差 {min(gaps):.2f}–{max(gaps):.2f} K。")
            if max(gaps) > 8.0:
                add("warn", "remd.replicas",
                    f"相邻最大温差 {max(gaps):.1f} K 偏大。本机实测 20 K 间隔的交换接受率为 0；"
                    "建议用 16 副本（298–380 K 约 5.5 K 间隔），或降低最高温度。")
            if nrep < 8:
                add("warn", "remd.replicas",
                    f"温度副本数只有 {nrep}；REMD 的采样增益依赖足够的温度覆盖。"
                    "本机建议 16 个副本。")
        if str(val.get("remd.ensemble", "")).startswith("NPT"):
            add("warn", "remd.ensemble",
                "NPT REMD 会在副本间交换不同体积的构象，体积/压力一致性更难保证；"
                "默认建议 NVT。报告会写明这一限制。")
        steps = ex_ps / dt
        if abs(steps - round(steps)) > 1e-6 or int(round(steps)) % 100 != 0:
            add("error", "remd.exchange_ps",
                f"交换间隔 {ex_ps:g} ps 换算为 {steps:.2f} 步，必须同时是整数步、"
                "且能被 nstcalcenergy=100 整除。请改成 0.2 ps 的整数倍（如 2.0）。")
        total_ns = (float(val.get("prod.time", 100.0) or 100.0)
                    * len(rows) * max(int(val.get("run.replicas", 1) or 1), 1)
                    * nrep)
        if total_ns > 2000:
            add("warn", "remd.replicas",
                f"REMD 总采样量约 {total_ns:.0f} ns（{nrep} 副本 × 条件 × 重复）。"
                "本机按当前速度可能需要数周；建议先做 8 副本 × 10 ns 试点。")
        if int(val.get("run.parallel", 1) or 1) > 1:
            add("info", "run.parallel",
                "REMD 开启时，「同时运行条数」会被忽略；组内副本已经并行，"
                "并发由「同时运行组数」控制。")

    # --- 采样量 ---
    reps = int(val.get("run.replicas", 3))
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
    reps = int(cfg.get("run.replicas", 3) or 3)
    default_t = float(cfg.get("prod.time", 100.0) or 100.0)
    par = max(int(cfg.get("run.parallel", 1) or 1), 1)
    nthreads = max(int(cfg.get("run.nthreads", 4) or 4), 1)
    copies = max(int(cfg.get("system.copies", 1) or 1), 1)
    remd_on = bool(cfg.get("remd.enabled", False))
    nrep = max(int(cfg.get("remd.replicas", 8) or 8), 2) if remd_on else 1
    n_runs = len(rows) * reps
    durations = []
    for r in rows:
        c = condmod.normalize(r, default_t) if condmod else dict(r)
        durations.append(float(c.get("duration_ns") or default_t))
    total_ns = sum(durations) * reps
    total_ns_aggregate = total_ns * copies
    remd_total_ns = total_ns * nrep if remd_on else 0.0

    # 原子数近似：水约 33.4 个/nm³ × 3 原子；肽段按 187 原子/链估。
    conc = float(cfg.get("system.target_conc_mM", 0.0) or 0.0)
    if conc > 0:
        volume = 1660.5 * copies / conc
        est_atoms = int(volume * 100.0 + copies * 187)
        box_edge = volume ** (1.0 / 3.0)
    else:
        volume = 0.0
        est_atoms = 0
        box_edge = 0.0

    # 并行效率：以 8 线程为基准；多拷贝按 copies^0.9 折算单条速度。
    base = ns_per_day * (nthreads / 8.0) ** 0.85 / (copies ** 0.9)
    nstxout = float(cfg.get("prod.nstxout", 5.0) or 5.0)
    frames = sum(d * 1000.0 / nstxout for d in durations)

    if remd_on:
        ntomp_rep = int(cfg.get("remd.ntomp", 0) or 0)
        if ntomp_rep <= 0:
            ntomp_rep = max(1, nthreads // nrep)
        speed_rep = ns_per_day * (ntomp_rep / 8.0) ** 0.85 / (copies ** 0.9)
        concurrent = max(int(cfg.get("remd.concurrent", 1) or 1), 1)
        # 组内副本并行；墙钟取单副本时长，不把各温度相加。
        days = (sum(d / speed_rep for d in durations) * reps / concurrent
                if speed_rep > 0 else float("inf"))
        est_gb = frames * reps * copies * nrep * 0.000075
        speed_out = speed_rep
    else:
        days = (sum(d / base for d in durations) * reps / par
                if base > 0 else float("inf"))
        est_gb = frames * reps * copies * 0.000075
        speed_out = base

    return {"n_conditions": len(rows), "replicas": reps, "n_runs": n_runs,
            "copies": copies, "n_chains": copies * n_runs,
            "remd": remd_on, "remd_replicas": nrep,
            "remd_total_ns": remd_total_ns,
            "total_ns": total_ns, "total_ns_aggregate": total_ns_aggregate,
            "days": days, "speed_per_run": speed_out,
            "durations": durations,
            "est_atoms": est_atoms,
            "box_edge_nm": box_edge,
            "target_conc_mM": conc,
            "est_gb": est_gb}


# ------------------------------------------------------------------ 读写
def save(cfg: dict, path: str):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("# 肽省心 分子模拟配置  (由图形界面生成)\n")
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False, indent=2)


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    base = schema.default_config()
    legacy_structure = "structure.source" not in data
    base.update(data)
    # 旧配置从未声明结构来源。为了不静默改变历史批次，迁移时明确锁定为伸展链；
    # 页面会显示该项，校验区也会提示用户改选 AlphaFold/上传结构。
    if legacy_structure:
        base["structure.source"] = "伸展链（仅诊断对照）"
    # v2.0：工作目录是"自动字段"，config.yaml 不再保存机器相关绝对路径
    # （空值合法）。载入时立刻落到当前工作区根，后续所有相对路径解析
    # （structure.path 等）和校验都有确定基准，不会退化为相对 CWD。
    if not str(base.get("project.workdir") or "").strip():
        base["project.workdir"] = runtime.workspace_root()
    return base
