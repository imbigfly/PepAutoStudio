# -*- coding: utf-8 -*-
"""实验条件模型：静水压 / 单轴应力 / 机械恒力。

三种物理量必须严格分开，不能都叫“加压”：
  hydrostatic     各向同性 barostat，四面均匀挤压（复刻原方案 1.0/1.16 bar）
  semiisotropic   固定实验室轴的单轴压缩（xy 与 z 分开）
  constant_force  pull 恒力，对肽段两端施加 pN 级机械力

本模块是条件字段、文件名 slug、mdp 片段渲染的唯一真相源。
GUI / mdconfig / mdruns / mdstatus 都从这里取口径，避免各写一份走岔。
"""
import math
import re

KINDS = ("hydrostatic", "semiisotropic", "constant_force")
KIND_CN = {"hydrostatic": "静水压（各向同性）",
           "semiisotropic": "单轴应力（固定实验室轴）",
           "constant_force": "轴向恒力（机械拉伸）"}
GEOMETRIES = ("axial", "lab-axis")
AXES = ("z", "x", "y")

# 1 pN = 0.602214076 kJ/mol/nm（1 kJ/mol/nm = 1.66054 pN）
PN_TO_KJNM = 0.602214076
KBAR_PER_BAR = 0.001          # 1 bar = 0.1 MPa = 100 kPa？不，1 bar = 100 kPa = 0.1 MPa
# 单轴压差提示阈值（bar）：低于此值在 100 ns 内通常不可分辨
SEMI_DIFF_WARN_BAR = 100.0


def _f(v, default=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def _s(v, default=""):
    return str(v if v is not None else default).strip()


def normalize(row, default_duration=None):
    """把界面/配置文件里的一行条件补全成标准 dict。

    旧配置只有 {tag, ref_p, note}，自动视为 hydrostatic，完全向后兼容。
    """
    r = dict(row or {})
    kind = _s(r.get("kind") or "hydrostatic").lower()
    if kind in ("pressure", "hydro", "静水压", "各向同性"):
        kind = "hydrostatic"
    if kind in ("semi", "uniaxial", "单轴", "单轴应力"):
        kind = "semiisotropic"
    if kind in ("force", "pull", "恒力", "机械力", "constant-force"):
        kind = "constant_force"
    if kind not in KINDS:
        kind = "hydrostatic"

    out = {"kind": kind,
           "tag": _s(r.get("tag")) or KIND_CN[kind],
           "note": _s(r.get("note"))}
    # 显式 duration_ns 必须保留；只有缺省时才回落到全局生产时长。
    # 旧实现只在传了 default_duration 时才读条件自带的时长，导致
    # normalize(row) 这类调用会把每条轨迹各自的时长悄悄丢掉。
    own_duration = _f(r.get("duration_ns"))
    if own_duration is not None:
        out["duration_ns"] = own_duration
    elif default_duration is not None:
        out["duration_ns"] = float(default_duration)

    if kind == "hydrostatic":
        out["ref_p"] = _f(r.get("ref_p"), 1.0)
    elif kind == "semiisotropic":
        out["p_xy"] = _f(r.get("p_xy"), 1.0)
        out["p_z"] = _f(r.get("p_z"), 1.16)
        # 兼容只填了 ref_p 的旧行：把 ref_p 当作 z 向压强
        if _f(r.get("p_z")) is None and _f(r.get("ref_p")) is not None:
            out["p_z"] = _f(r.get("ref_p"))
        out["ref_p"] = out["p_z"]
    else:
        out["force_pN"] = _f(r.get("force_pN"), 0.0)
        out["geometry"] = _s(r.get("geometry") or "axial").lower()
        if out["geometry"] not in GEOMETRIES:
            out["geometry"] = "axial"
        axis = _s(r.get("axis") or "z").lower()
        out["axis"] = axis if axis in AXES else "z"
        out["ref_p"] = _f(r.get("ref_p"), 1.0)
        out["pull_groups"] = r.get("pull_groups") or {
            "group1": "PullA", "group2": "PullB",
            "res1": 700, "res1_end": 701, "res2": 709, "res2_end": 710}
    out["slug"] = slug_for(out)
    out["display"] = display(out)
    return out


def slug_for(cond):
    """条件 -> 文件名安全、稳定唯一的标签。"""
    if not isinstance(cond, dict):
        cond = {"kind": "hydrostatic", "ref_p": cond}
    kind = _s(cond.get("kind") or "hydrostatic").lower()
    if kind == "semiisotropic":
        a = ("%g" % _f(cond.get("p_xy"), 1.0)).replace(".", "p").replace("-", "m")
        b = ("%g" % _f(cond.get("p_z"), 1.16)).replace(".", "p").replace("-", "m")
        return "sx%s_z%s" % (a, b)
    if kind == "constant_force":
        f = _f(cond.get("force_pN"), 0.0)
        g = "ax" if _s(cond.get("geometry") or "axial") != "lab-axis" else "lab"
        return "f%gpn_%s" % (f, g)
    return "p" + ("%g" % _f(cond.get("ref_p"), 1.0)).replace(".", "p").replace("-", "m")


def display(cond):
    kind = _s(cond.get("kind") or "hydrostatic").lower()
    if kind == "semiisotropic":
        return "单轴 xy %.4g / z %.4g bar" % (_f(cond.get("p_xy"), 1.0),
                                               _f(cond.get("p_z"), 1.16))
    if kind == "constant_force":
        g = "轴向" if _s(cond.get("geometry") or "axial") != "lab-axis" else "实验室轴"
        return "%s恒力 %.4g pN" % (g, _f(cond.get("force_pN"), 0.0))
    return "静水压 %.4g bar" % _f(cond.get("ref_p"), 1.0)


def duration_ns(cond, default):
    return _f(cond.get("duration_ns"), float(default))


def _set_line(text, key, value):
    """替换 mdp 里某个键的值（保留行尾注释），不存在则追加。"""
    pat = re.compile(r"^(\s*%s\s*=\s*)([^;\n#]*)((?:[;#].*)?)$" % re.escape(key), re.M)
    if pat.search(text):
        return pat.sub(lambda m: m.group(1) + str(value) + m.group(3), text, count=1)
    return text.rstrip() + "\n%s = %s\n" % (key, value)


def _get_line(text, key, default=None):
    m = re.search(r"^\s*%s\s*=\s*([^;\n#]*)" % re.escape(key), text, re.M)
    if not m:
        return default
    return m.group(1).strip()


def barostat_lines(cond):
    """返回需要覆盖的 (键, 值) 列表；None 表示不覆盖。"""
    kind = _s(cond.get("kind") or "hydrostatic").lower()
    if kind == "semiisotropic":
        return [("pcoupltype", "semiisotropic"),
                # GROMACS 的 semiisotropic 只接受两个 ref_p：xy 与 z。
                # 写成三个值时 grompp 不一定报错，但 TPR 中 z 向会被解析成
                # 第三个值（实测会把 1.16 变成 1.0），属于静默改错条件。
                ("ref_p", "%.10g %.10g" % (
                    _f(cond.get("p_xy"), 1.0), _f(cond.get("p_z"), 1.16)))]
    if kind == "constant_force":
        return [("pcoupltype", "isotropic"),
                ("ref_p", "%.10g" % _f(cond.get("ref_p"), 1.0))]
    return [("pcoupltype", "isotropic"),
            ("ref_p", "%.10g" % _f(cond.get("ref_p"), 1.0))]


def pull_block(cond):
    """GROMACS pull 恒力片段。0 pN 也生成（作为真正的 0 力对照）。"""
    if _s(cond.get("kind")).lower() != "constant_force":
        return ""
    force = _f(cond.get("force_pN"), 0.0)
    k = force * PN_TO_KJNM
    geom = _s(cond.get("geometry") or "axial").lower()
    groups = cond.get("pull_groups") or {}
    g1 = _s(groups.get("group1") or "PullA")
    g2 = _s(groups.get("group2") or "PullB")
    L = ["", "; --- 机械恒力（pull constant-force）---",
         "pull                = yes", "pull-ngroups        = 2",
         "pull-group1-name    = %s" % g1,
         "pull-group2-name    = %s" % g2,
         "pull-ncoords        = 1",
         "pull-coord1-type    = constant-force"]
    if geom == "lab-axis":
        axis = _s(cond.get("axis") or "z").lower()
        vec = {"x": "1 0 0", "y": "0 1 0", "z": "0 0 1"}.get(axis, "0 0 1")
        L += ["pull-coord1-geometry = direction",
              "pull-coord1-vec      = %s" % vec]
    else:
        L += ["pull-coord1-geometry = distance"]
    L += ["pull-coord1-groups   = 1 2",
          "pull-coord1-init     = 0",
          "pull-coord1-rate     = 0",
          "pull-coord1-k        = %.6g   ; %.6g pN × 0.602214076" % (k, force),
          "pull-coord1-start    = no"]
    return "\n".join(L) + "\n"


def apply_to_mdp(text, cond, default_duration=None):
    """把条件写进生产 mdp 模板。

    模板里保留 __PULL__ 占位符；不在模板里硬编码任何条件参数。
    """
    for key, val in barostat_lines(cond):
        text = _set_line(text, key, val)

    # 半各向同性需要三个压缩系数
    if _s(cond.get("kind")).lower() == "semiisotropic":
        c = _get_line(text, "compressibility", "4.5e-5")
        c = c.split()[0] if c else "4.5e-5"
        text = _set_line(text, "compressibility", "%s %s %s" % (c, c, c))

    # 条件自带时长时覆盖 nsteps
    dur = _f(cond.get("duration_ns"))
    if dur is not None and dur > 0:
        dt = _f(_get_line(text, "dt", "0.002"), 0.002)
        text = _set_line(text, "nsteps", str(max(1, int(round(dur * 1000.0 / dt)))))

    pull = pull_block(cond)
    if "__PULL__" in text:
        text = text.replace("__PULL__", pull)
    elif pull:
        text = text.rstrip() + "\n" + pull
    return text


def force_scan_conditions(preset="pilot"):
    """力扫描条件表。

    pilot  只用于确定合理力区间，重复数由第 5 页配置（通常 2）。
    formal 仍为同一组力档，但界面预设会把重复数设为 10；事件数不足仍不得外推。
    """
    if preset in ("pilot", "formal"):
        rows = [{"kind": "constant_force", "tag": "0pN对照", "force_pN": 0.0,
                 "geometry": "axial", "duration_ns": 50.0,
                 "note": "0 pN 对照，必须与力条件同批次同分析口径"}]
        for f in (200.0, 600.0, 1200.0):
            rows.append({"kind": "constant_force", "tag": "%gpN" % f,
                         "force_pN": f, "geometry": "axial",
                         "duration_ns": 50.0,
                         "note": ("机械拉伸试点（不是垂直生理压力）" if preset == "pilot"
                                  else "机械拉伸正式重复（加速实验，不是生理压力）")})
        return rows
    return []


def summary(rows, default_duration=100.0):
    """条件表的统计口径（界面工期预估 / 报告参数页共用）。"""
    total_ns = 0.0
    for r in rows or []:
        c = normalize(r, default_duration)
        total_ns += duration_ns(c, default_duration)
    return {"n_conditions": len(rows or []), "total_ns": total_ns}
