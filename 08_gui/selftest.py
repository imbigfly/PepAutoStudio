#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
界面自检 —— 验证"界面上每一个控件都真实有效、且不会改坏参数"。

跑法:
    cd 08_gui && python selftest.py          # 或用 run_selftest.sh
    QT_QPA_PLATFORM=offscreen python selftest.py   # 无窗口环境

覆盖:
  ① 控件回环：55 个参数按「默认值 / 边界值 / 极小值」进出编辑器，值必须原样返回
  ② 配置回环：config.yaml 载入 -> 渲染界面 -> 收集 -> 与载入值逐项比对
  ③ 按钮接线：所有按钮都接上了槽函数（菜单型按钮除外，单独验证菜单）
  ④ 渲染一致性：04_md/config.sh 与 mdp/ 是否忠实反映 config.yaml
  ⑤ 外部依赖：gmx / pymol / mdtraj 是否可用
退出码非 0 表示有失败项。
"""
import os, subprocess, sys, tempfile, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

FAIL = []
PASS = []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))


def main():
    from PyQt5 import QtWidgets, QtCore
    from PyQt5.QtWidgets import QPushButton, QToolButton
    from gui import schema, config_io, md_bridge, exporters
    from gui.widgets import FieldEditor
    from gui.main_window import MainWindow

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)

    print("=" * 74)
    print("① 控件回环（值进去 -> 出来必须一样）")
    print("=" * 74)
    bad = []
    for f in schema.all_fields():
        probes = [f.default]
        if f.widget == "float":
            base = float(f.default or 0.0)
            probes += [base * 3 + 1.0, base / 7.0 if base else 0.0, 0.0]
            if f.vmin is not None:
                probes.append(float(f.vmin))
            if f.vmax is not None:
                probes.append(float(f.vmax))
        elif f.widget == "int":
            if f.vmin is not None:
                probes.append(int(f.vmin))
            if f.vmax is not None:
                probes.append(int(f.vmax))
        for pv in probes:
            try:
                ed = FieldEditor(f, pv)
                got = ed.value()
            except Exception as ex:
                bad.append(f"{f.key}={pv!r} 抛异常 {ex}")
                continue
            # 期望值：先按控件声明范围夹紧，再按控件小数位数取整
            # （范围限制与显示精度是控件的固有契约，不属于"改坏参数"）
            if isinstance(pv, str) and f.widget != "multi":
                same = (got == pv)
            elif isinstance(pv, bool):
                same = (got == pv)
            elif isinstance(pv, (int, float)) and not isinstance(pv, bool):
                exp = float(pv)
                if f.vmin is not None:
                    exp = max(exp, float(f.vmin))
                if f.vmax is not None:
                    exp = min(exp, float(f.vmax))
                if f.widget == "float":
                    exp = round(exp, ed.w.decimals())
                else:
                    exp = int(round(exp))
                try:
                    same = abs(float(got) - exp) <= max(abs(exp) * 1e-9, 1e-12)
                except (TypeError, ValueError):
                    same = False
                if not same:
                    bad.append(f"{f.key}: 输入 {pv!r} 期望 {exp!r} -> 读回 {got!r}")
                continue
            else:
                same = (got == pv)
            if not same:
                bad.append(f"{f.key}: 输入 {pv!r} -> 读回 {got!r}")
    check(f"{len(list(schema.all_fields()))} 个参数 × 多组取值回环", not bad,
          "" if not bad else f"{len(bad)} 处不一致：" + "；".join(bad[:6]))

    print()
    print("=" * 74)
    print("② 配置回环（config.yaml -> 界面 -> 再收集）")
    print("=" * 74)
    cfgpath = os.path.join(HERE, "config.yaml")
    if os.path.exists(cfgpath):
        loaded = config_io.load(cfgpath)
        w = MainWindow()
        collected = w.collect()
        diff = []
        for k in loaded:
            if k in ("pressure_conditions", "dist_pairs"):
                continue
            a, b = loaded[k], collected.get(k)
            if isinstance(a, float) and isinstance(b, (int, float)):
                if abs(a - b) > max(abs(a) * 1e-9, 1e-12):
                    diff.append(f"{k}: {a!r} != {b!r}")
            elif a != b:
                diff.append(f"{k}: {a!r} != {b!r}")
        check("载入 config.yaml 后界面不改动任何参数", not diff,
              "" if not diff else f"{len(diff)} 处漂移：" + "；".join(diff[:6]))
        check("压强条件表载入", len(collected.get("pressure_conditions", [])) ==
              len(loaded.get("pressure_conditions", [])),
              f"{len(collected.get('pressure_conditions', []))} 行")
        check("原子对距离表载入", len(collected.get("dist_pairs", [])) ==
              len(loaded.get("dist_pairs", [])),
              f"{len(collected.get('dist_pairs', []))} 行")
    else:
        w = MainWindow()
        check("载入 config.yaml", False, "文件不存在")

    print()
    print("=" * 74)
    print("③ 按钮接线")
    print("=" * 74)
    dead = []
    n_btn = 0
    for b in w.findChildren(QPushButton):
        n_btn += 1
        if b.receivers(b.clicked) == 0:
            dead.append(b.text())
    for b in w.findChildren(QToolButton):
        if b.objectName() in ("InfoIcon", "AdvToggle"):
            n_btn += 1
            if b.receivers(b.clicked) == 0:
                dead.append(b.text())
    check(f"{n_btn} 个按钮/图标全部接线", not dead, "；".join(dead[:6]))
    ms = [x for x in w.findChildren(QToolButton) if x.objectName() == "MultiSelect"]
    check("多选控件（分析项目）走弹出菜单", bool(ms) and ms[0].menu() is not None
          and len(ms[0].menu().actions()) == 6,
          f"{len(ms)} 个多选控件")
    check("预设模板可套用", len(schema.PRESETS) >= 3,
          "、".join(schema.PRESETS.keys()))

    print()
    print("=" * 74)
    print("④ 渲染一致性（config.yaml -> 04_md/config.sh + mdp/）")
    print("=" * 74)
    code, out = md_bridge.sync_config(cfgpath if os.path.exists(cfgpath)
                                      else os.path.join(HERE, "config.yaml"))
    check("mdconfig 渲染成功", code == 0, out.splitlines()[-1] if out else "")
    if code == 0:
        md = os.path.join(ROOT, "04_md")
        sh = open(os.path.join(md, "config.sh"), encoding="utf-8").read()
        cfg = config_io.load(cfgpath)
        must = {
            "SEQ=": str(cfg.get("seq.sequence")),
            "N_REPLICAS=": str(int(cfg.get("run.replicas"))),
            "PARALLEL=": str(int(cfg.get("run.parallel"))),
            "NTOMP=": str(int(cfg.get("run.nthreads"))),
            "PROD_NS=": repr(float(cfg.get("prod.time"))),
        }
        miss = []
        for k, v in must.items():
            line = [l for l in sh.splitlines() if l.startswith(k)]
            if not line or v not in line[0]:
                miss.append(f"{k}{v}")
        check("config.sh 反映界面参数", not miss, "；".join(miss))
        prod = open(os.path.join(md, "mdp", "prod_template.mdp"), encoding="utf-8").read()
        want_ns = float(cfg.get("prod.time"))
        nsteps = int(want_ns * 1000 / float(cfg.get("common.dt")))
        check("prod mdp 的 nsteps 与界面时长一致", f"nsteps              = {nsteps}" in prod,
              f"期望 {nsteps} 步 = {want_ns} ns")
        nvt = open(os.path.join(md, "mdp", "nvt.mdp"), encoding="utf-8").read()
        check("nvt mdp 的温度与界面一致",
              f"ref_t               = {float(cfg.get('eq.temperature'))} " in nvt)
        npt = open(os.path.join(md, "mdp", "npt.mdp"), encoding="utf-8").read()
        check("npt mdp 的压缩系数未被抹成 0",
              "compressibility     = 0.0" not in npt,
              [l for l in npt.splitlines() if "compressibility" in l][0].strip())
        aj = os.path.join(md, "analysis.json")
        check("analysis.json 含原子对表", os.path.exists(aj) and
              '"pairs"' in open(aj, encoding="utf-8").read())

    print()
    print("=" * 74)
    print("⑤ 外部依赖")
    print("=" * 74)
    env = dict(os.environ)
    env["MAMBA_ROOT_PREFIX"] = os.path.join(ROOT, "01_setup", "mamba")
    mamba = os.path.join(ROOT, "01_setup", "bin", "micromamba")
    for name, cmd in [("gmx", ["gmx", "--version"]),
                      ("pymol", ["pymol", "-cq", "-d", "print('ok')"])]:
        try:
            p = subprocess.run([mamba, "run", "-p", os.path.join(ROOT, "01_setup", "envs", "md")]
                               + cmd, capture_output=True, text=True, env=env, timeout=120)
            check(f"{name} 可执行", p.returncode == 0)
        except Exception as ex:
            check(f"{name} 可执行", False, str(ex))
    try:
        import mdtraj  # noqa
        check("mdtraj 可导入", True, mdtraj.__version__)
    except Exception as ex:
        check("mdtraj 可导入", False, str(ex))

    print()
    print("=" * 74)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  ✗ " + f)
    print("=" * 74)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
