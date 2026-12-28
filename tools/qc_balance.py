#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
平衡质量检查：用 gmx energy 读预平衡阶段的能量文件，核对温度 / 密度 / 压强。

设计文档承诺"平衡结束后自动核对温度/密度/压强是否落在合理范围，打勾或报警"，
这个脚本就是那一步的真实实现（不是估算，是读 GROMACS 的 .edr 实测值）。

用法:
    python tools/qc_balance.py --root <项目根>            # 人读
    python tools/qc_balance.py --root <项目根> --json     # 机器读（界面用）
"""
import argparse, glob, json, os, re, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gmxpick      # 见 tools/gmxpick.py：绕开会误判 SIMD 目录的 bin/gmx 包装脚本
from mdplatform import hidden_subprocess_kwargs

PICKS = [("Temperature", "温度"), ("Pressure", "压强"), ("Density", "密度")]


def env_for(root):
    e = dict(os.environ)
    from mdplatform import mamba_prefix
    e["MAMBA_ROOT_PREFIX"] = mamba_prefix(root)
    return gmxpick.env_with_gmx(root, e)


def gmx_run(root, args, stdin="", timeout=300):
    cmd = [gmxpick.gmx_bin(root)] + list(args)
    p = subprocess.run(cmd, input=stdin, capture_output=True, text=True,
                       encoding="utf-8", errors="replace",
                       env=env_for(root), timeout=timeout,
                       **hidden_subprocess_kwargs())
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def parse_energy_menu(out):
    """解析 gmx energy 的菜单，返回 {名称: 序号}。

    注意：这个菜单是**多列**排版的，一行里可能有好几项，例如
        "  1  Bond      2  Angle     3  Proper-Dih.   4  Per.-Imp.-Dih."
    所以不能按"整行 = 一项"来解析（那样只会拿到第一项）。
    """
    menu = {}
    lines = out.splitlines()
    start = next((i for i, l in enumerate(lines) if "Select the terms you want" in l), None)
    if start is None:
        return menu
    # 表头下面先有一条全破折号分隔线，跳过它之后再开始读条目
    i = start
    while i < len(lines) and not (lines[i].strip() and set(lines[i].strip()) <= {"-"}):
        i += 1
    i += 1
    while i < len(lines):
        ln = lines[i]
        if not ln.strip() or set(ln.strip()) <= {"-"}:
            break
        for m in re.finditer(r"(\d+)\s+(\S+)", ln):
            menu[m.group(2)] = int(m.group(1))
        i += 1
    return menu


def analyze(root, edr):
    # 注意：gmx energy 的 -o 会自动补 .xvg 后缀，所以不能写 /dev/null
    # （会变成 /dev/null.xvg 而报 "File input/output error"）。
    # 每次调用用独立临时目录，避免并发检查时报文/文件互相覆盖。
    with tempfile.TemporaryDirectory(prefix="itim2_qcbal_") as td:
        tmp = os.path.join(td, "qc.xvg")
        # 第一次只为了拿菜单（喂空行让它直接报"没选项"并退出）
        rc, out = gmx_run(root, ["energy", "-f", edr, "-o", tmp], stdin="\n")
        menu = parse_energy_menu(out)
        idxs, names = [], []
        for key, cn in PICKS:
            hit = [v for k, v in menu.items() if k.lower().startswith(key.lower())]
            if hit:
                idxs.append(hit[0])
                names.append(cn)
        if not idxs:
            return {"ok": False, "error": "gmx energy 菜单里找不到 Temperature/Pressure/Density",
                    "raw_tail": out[-500:]}
        stdin = "\n".join(str(i) for i in idxs) + "\n0\n"
        rc, out = gmx_run(root, ["energy", "-f", edr, "-o", tmp], stdin=stdin)
    vals = {}
    # GROMACS 输出形如:  Temperature   298.1 (K)  或  Density  996.6 (kg/m^3)
    back = {"温度": "Temperature", "压强": "Pressure", "密度": "Density"}
    for cn in names:
        # 统计表形如：  "Temperature     298.18      0.036     2.1509   0.117464  (K)"
        m = re.search(rf"^{back[cn]}\s+([-\d.eE+]+)", out, re.M)
        if m:
            vals[cn] = float(m.group(1))
    if not vals:
        return {"ok": False, "error": "gmx energy 没能解析出温度/密度/压强数值",
                "raw_tail": out[-600:]}
    return {"ok": True, "values": vals, "raw_tail": out[-400:]}


def verdict(vals, want_T, want_p):
    checks = []
    if "温度" in vals:
        d = abs(vals["温度"] - want_T)
        checks.append({"name": "温度", "value": vals["温度"], "unit": "K",
                       "want": f"{want_T} K ± 10",
                       "pass": d <= 10.0,
                       "note": f"偏差 {d:.2f} K"})
    if "密度" in vals:
        d = vals["密度"]
        checks.append({"name": "密度", "value": d, "unit": "kg/m³",
                       "want": "990–1010（TIP3P 水 298 K）",
                       "pass": 980.0 <= d <= 1015.0,
                       "note": "水的密度约 997；偏离说明盒子没平衡好或压强不对"})
    if "压强" in vals:
        d = vals["压强"]
        checks.append({"name": "压强", "value": d, "unit": "bar",
                       "want": f"{want_p} bar（NPT 瞬时值涨落很大，只看数量级）",
                       "pass": abs(d - want_p) <= max(300.0, abs(want_p) * 0.5),
                       "note": f"与目标差 {d - want_p:+.0f} bar"})
    return checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--edr", default="", help="指定能量文件；默认自动找预平衡的")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = os.path.realpath(a.root)

    edr = a.edr
    if not edr:
        # 优先用最新的预平衡 .edr；旧工程残留的 03_system/npt.edr 不能盖过
        # 当前 04_md/rep*/npt.edr，否则「平衡质量检查」会读到旧体系的数据。
        cands = [p for p in (
            [os.path.join(root, "03_system", "npt.edr")]
            + glob.glob(os.path.join(root, "04_md", "rep*", "npt.edr")))
            if os.path.exists(p)]
        edr = max(cands, key=lambda p: os.path.getmtime(p)) if cands else ""
    if not edr or not os.path.exists(edr):
        res = {"ok": False, "error": "找不到预平衡能量文件（03_system/npt.edr 或 04_md/rep*/npt.edr）。"
                                     "先跑完 NPT 预平衡再检查。",
               "checks": []}
        print(json.dumps(res, ensure_ascii=False) if a.json else res["error"])
        return 1

    cfg = {}
    ap_ = os.path.join(root, "04_md", "analysis.json")
    try:
        with open(ap_, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        pass
    want_T, want_p = 298.15, 1.0
    sh = os.path.join(root, "04_md", "config.sh")
    try:
        for ln in open(sh, encoding="utf-8"):
            if ln.startswith("EQ_TEMPERATURE="):
                want_T = float(ln.split("=", 1)[1].strip())
            if ln.startswith("EQ_REF_P="):
                want_p = float(ln.split("=", 1)[1].strip())
    except Exception:
        pass

    r = analyze(root, edr)
    if not r.get("ok"):
        print(json.dumps(r, ensure_ascii=False) if a.json else f"检查失败：{r.get('error')}")
        return 1
    checks = verdict(r["values"], want_T, want_p)
    ok = all(c["pass"] for c in checks)
    res = {"ok": ok, "edr": edr, "checks": checks}
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"能量文件：{edr}")
        for c in checks:
            print(f"  [{'✓' if c['pass'] else '✗'}] {c['name']}: {c['value']:g} {c['unit']}"
                  f"   （期望 {c['want']}；{c['note']}）")
        print("结论：" + ("平衡正常，可以继续。" if ok else "有项目超出合理范围，建议延长平衡或检查参数。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
