#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
界面自检 —— 验证"界面上每一个控件都真实有效、且不会改坏参数"。

跑法:
    cd 08_gui && python selftest.py          # 或用 run_selftest.sh
    QT_QPA_PLATFORM=offscreen python selftest.py   # 无窗口环境

覆盖:
  ① 控件回环：全部参数按「默认值 / 边界值 / 极小值」进出编辑器，值必须原样返回
  ② 配置回环：config.yaml 载入 -> 渲染界面 -> 收集 -> 与载入值逐项比对
  ③ 按钮接线：所有按钮都接上了槽函数（菜单型按钮除外，单独验证菜单）
  ④ 渲染一致性：04_md/config.sh 与 mdp/ 是否忠实反映 config.yaml
  ⑤ 外部依赖：gmx / pymol / mdtraj 是否可用
  ⑥ v1.1：条件模型 / pull 索引 / 批次仓库 / Excel / 13 章报告 / 力扫描判定
  ⑦ v1.6：多拷贝装配 / 等效浓度 / 逐链标签 / B+E 口径 / REMD 阶梯
退出码非 0 表示有失败项。
"""
import json, os, subprocess, sys, tempfile, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

FAIL = []
PASS = []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))


def main():
    from gui import qt_compat
    from gui.qt_compat import QtWidgets, QtCore
    from gui.qt_compat import QPushButton, QToolButton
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
            if k == "project.workdir":
                # v2.0：锁定/自动字段，主窗口启动时按 workspace_root() 重写，
                # config.yaml 里不再保存机器相关绝对路径（允许为空）。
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
        if qt_compat.receiver_count(b, b.clicked) == 0:
            dead.append(b.text())
    for b in w.findChildren(QToolButton):
        if b.objectName() in ("InfoIcon", "AdvToggle"):
            n_btn += 1
            if qt_compat.receiver_count(b, b.clicked) == 0:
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
    # v2.0 原生布局：GROMACS 在 env\bin.<SIMD>\，没有 conda 的 bin\gmx 包装脚本；
    # 用产品自己的解析器定位，源码布局和安装布局都成立。
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from mdplatform import env_dir as _env_dir
    from mdplatform.gmx import gmx_bin as _gmx_bin, env_with_gmx as _env_with_gmx
    env = _env_with_gmx(ROOT)
    gmx_exe = _gmx_bin(ROOT, required=False) or "gmx"
    pymol_exe = os.path.join(_env_dir(ROOT), "Scripts", "pymol.exe")
    if not os.path.exists(pymol_exe):
        # 非 Windows 的 conda 环境把 PyMOL 入口放在 bin/ 下
        pymol_exe = os.path.join(_env_dir(ROOT), "bin", "pymol")
    for name, exe, extra in [("gmx", gmx_exe, ["--version"]),
                             ("pymol", pymol_exe, ["-cq", "-d", "print('ok')"])]:
        try:
            p = subprocess.run([exe] + extra, capture_output=True, text=True,
                               env=env, timeout=180)
            check(f"{name} 可执行", p.returncode == 0,
                  "" if p.returncode == 0 else (p.stderr or p.stdout)[-200:])
        except Exception as ex:
            check(f"{name} 可执行", False, str(ex))
    try:
        import mdtraj  # noqa
        check("mdtraj 可导入", True, mdtraj.__version__)
    except Exception as ex:
        check("mdtraj 可导入", False, str(ex))

    print()
    print("=" * 74)
    print("⑥ 运行测速（checkpoint -> ns/day）")
    print("=" * 74)
    try:
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        from mdstatus import log_checkpoint_speed
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as fh:
            fh.write("Started mdrun on rank 0 Sun Oct 18 09:00:00 2026\n")
            fh.write("Writing checkpoint, step 0 at Sun Oct 18 09:00:00 2026\n")
            fh.write("Writing checkpoint, step 300000 at Sun Oct 18 09:05:00 2026\n")
            # 同一秒内连续写的 checkpoint 不能产生假速度
            fh.write("Writing checkpoint, step 300100 at Sun Oct 18 09:05:00 2026\n")
            lp = fh.name
        got = log_checkpoint_speed(lp, 0.002)
        os.unlink(lp)
        # 300000 步 × 0.002 ps = 0.6 ns，300 s -> 172.8 ns/day
        check("checkpoint 测速正确", got is not None and abs(got - 172.8) < 0.2,
              f"{got:.1f} ns/day" if got else "读不到速度")
    except Exception as ex:
        check("checkpoint 测速正确", False, str(ex))

    print()
    print("=" * 74)
    print("⑦ 全流程预计剩余（建模/EM + 预平衡 + 生产）")
    print("=" * 74)
    try:
        import mdstatus as _ms
        old_gpu, old_proc, old_sched = (_ms.gmxmod.gpu_status, _ms.mdrun_procs,
                                        _ms.scheduler_active)
        _ms.gmxmod.gpu_status = lambda *a, **k: {"available": False, "device": "CPU"}
        _ms.mdrun_procs = lambda *a, **k: []
        _ms.scheduler_active = lambda *a, **k: False

        def make_root(built):
            root = tempfile.mkdtemp(prefix="itim2_eta_")
            os.makedirs(os.path.join(root, "04_md"), exist_ok=True)
            meta = {"conditions": [{"slug": "p1", "label": "常压", "ref_p": 1.0}],
                    "replicas": 2, "prod_ns": 100.0, "dt_ps": 0.002,
                    "nvt_ps": 50.0, "npt_ps": 50.0, "parallel": 1,
                    "system_sig": "SYS", "em_sig": "EM"}
            with open(os.path.join(root, "04_md", "run_meta.json"), "w") as f:
                json.dump(meta, f)
            if built:
                sysd = os.path.join(root, "03_system")
                os.makedirs(sysd, exist_ok=True)
                open(os.path.join(sysd, "em.gro"), "w").write("x")
                open(os.path.join(sysd, ".system_sig"), "w").write("SYS")
                open(os.path.join(sysd, ".em_sig"), "w").write("EM")
                with open(os.path.join(sysd, ".build_info.json"), "w") as f:
                    json.dump({"build_s": 120.0, "em_s": 30.0}, f)
                r1 = os.path.join(root, "04_md", "rep1")
                os.makedirs(r1, exist_ok=True)
                open(os.path.join(r1, "nvt.done"), "w").write("25000")
                open(os.path.join(r1, "npt.done"), "w").write("25000")
            return root

        root1 = make_root(False)
        # 故意留下"上一轮已完成"的标记：体系指纹已变，这些标记必须作废，
        # 预计时间要按 预平衡 + 生产 从头算，而不是只算建模。
        r1 = os.path.join(root1, "04_md", "rep1")
        os.makedirs(os.path.join(r1, "p1"), exist_ok=True)
        open(os.path.join(r1, "nvt.done"), "w").write("25000")
        open(os.path.join(r1, "npt.done"), "w").write("25000")
        open(os.path.join(r1, "p1", "prod.done"), "w").write("50000000")
        st1 = _ms.collect(root1, with_speed=False)["summary"]
        check("缺体系时预计剩余包含建模/EM 且旧完成标记作废",
              (st1.get("remain_system_s") or 0) >= 1 and
              (st1.get("remain_equil_s") or 0) > 0 and
              (st1.get("remain_prod_s") or 0) > 0 and
              st1.get("estimate_phase") in ("system", "em"),
              f"{st1.get('remain_text')}（{st1.get('estimate_breakdown_text')}）")

        root2 = make_root(True)
        st2 = _ms.collect(root2, with_speed=False)["summary"]
        check("已建模时预计剩余同时包含预平衡与生产",
              st2.get("remain_equil_s", 0) > 0 and st2.get("remain_prod_s", 0) > 0 and
              st2.get("remain_s") is not None and st2.get("remain_text") != "—",
              f"{st2.get('remain_text')}（{st2.get('estimate_breakdown_text')}）")
        import shutil
        shutil.rmtree(root1, ignore_errors=True)
        shutil.rmtree(root2, ignore_errors=True)
        _ms.gmxmod.gpu_status, _ms.mdrun_procs, _ms.scheduler_active = (
            old_gpu, old_proc, old_sched)
    except Exception as ex:
        check("全流程预计剩余计算", False, str(ex))

    print()
    print("=" * 74)
    print("⑧ 弹窗标题（WSLg 无中文字体）")
    print("=" * 74)
    try:
        from gui.titlefix import english_title
        cases = {
            "参数说明 · 溶质居中": "Parameter Help",
            "关于 肽省心": "About",
            "名词解释": "Glossary",
            "重建体系": "Rebuild System",
            "重建任务": "Rebuild Task",
            "套用预设「快速测试」": "Apply Preset",
            "导出距离时间序列": "Export Distance CSV",
            "已出图": "Plots Ready",
            "ITIM-2 MD Console": "ITIM-2 MD Console",
        }
        bad = [(k, english_title(k), v) for k, v in cases.items()
               if english_title(k) != v]
        check("中文弹窗标题自动转英文", not bad,
              "" if not bad else "；".join(f"{k}->{g} 期望 {w}" for k, g, w in bad))
    except Exception as ex:
        check("中文弹窗标题自动转英文", False, str(ex))

    try:
        from gui.glossary import GLOSSARY, CATEGORY_ORDER
        bad = []
        seen = set()
        for item in GLOSSARY:
            missing = [k for k in ("category", "term", "en", "brief", "detail", "usage")
                       if not item.get(k)]
            if missing:
                bad.append("%s 缺字段 %s" % (item.get("term", "?"), ",".join(missing)))
            if item.get("category") not in CATEGORY_ORDER:
                bad.append("%s 分类未知" % item.get("term", "?"))
            if item.get("term") in seen:
                bad.append("%s 重复" % item.get("term", "?"))
            seen.add(item.get("term"))
        check("名词解释术语表字段完整且无重复", not bad,
              "%d 条" % len(GLOSSARY) if not bad else "；".join(bad[:5]))
    except Exception as ex:
        check("名词解释术语表字段完整且无重复", False, str(ex))

    print()
    print("=" * 74)
    print("⑨ v1.1 条件模型、pull 索引、批次、导出与报告")
    print("=" * 74)
    import glob
    import re
    import shutil
    import pandas as pd
    import yaml

    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import conditions as condmod
    import runstore
    from gui import paths, report

    # ---- 9.1 条件类型回环（含旧配置兼容） ----
    try:
        old = condmod.normalize({"tag": "常压", "ref_p": 1.0}, 100.0)
        semi = condmod.normalize({"kind": "semiisotropic", "tag": "单轴",
                                  "p_xy": 1.0, "p_z": 1.16,
                                  "duration_ns": 50.0})
        force = condmod.normalize({"kind": "constant_force", "tag": "200pN",
                                   "force_pN": 200.0, "geometry": "axial",
                                   "axis": "z", "duration_ns": 50.0})
        ok = (old.get("kind") == "hydrostatic" and old.get("duration_ns") == 100.0 and
              semi.get("kind") == "semiisotropic" and semi.get("p_z") == 1.16 and
              force.get("kind") == "constant_force" and force.get("force_pN") == 200.0 and
              force.get("display", "").find("200") >= 0)
        check("三种条件类型回环 + 旧 ref_p 配置自动视为静水压", ok,
              "%s / %s / %s" % (old.get("display"), semi.get("display"), force.get("display")))
    except Exception as ex:
        check("三种条件类型回环 + 旧 ref_p 配置自动视为静水压", False, str(ex))

    # ---- 9.2 slug 唯一性 ----
    try:
        rows = [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0},
            {"kind": "semiisotropic", "tag": "单轴", "p_xy": 1.0, "p_z": 1.16},
            {"kind": "constant_force", "tag": "0pN", "force_pN": 0.0,
             "geometry": "axial"},
            {"kind": "constant_force", "tag": "200pN", "force_pN": 200.0,
             "geometry": "axial"},
            {"kind": "constant_force", "tag": "600pN", "force_pN": 600.0,
             "geometry": "axial"},
        ]
        slugs = [condmod.normalize(r, 50.0)["slug"] for r in rows]
        check("条件 slug 稳定且互不冲突", len(set(slugs)) == len(rows),
              " / ".join(slugs))
    except Exception as ex:
        check("条件 slug 稳定且互不冲突", False, str(ex))

    # ---- 9.3 mdp 渲染：单轴 ref_p 必须只有 2 个数 ----
    try:
        tpl = open(os.path.join(ROOT, "04_md", "mdp", "prod_template.mdp"),
                   encoding="utf-8").read()
        semi = condmod.normalize({"kind": "semiisotropic", "tag": "单轴",
                                  "p_xy": 1.0, "p_z": 1.16, "duration_ns": 50.0})
        mdp = condmod.apply_to_mdp(tpl, semi)
        ref = re.search(r"^ref_p\s*=\s*([^;\n#]+)", mdp, re.M)
        comp = re.search(r"^compressibility\s*=\s*([^;\n#]+)", mdp, re.M)
        rv = ref.group(1).split() if ref else []
        cv = comp.group(1).split() if comp else []
        ok = (re.search(r"^pcoupltype\s*=\s*semiisotropic\s*$", mdp, re.M) is not None and
              len(rv) == 2 and abs(float(rv[0]) - 1.0) < 1e-9 and
              abs(float(rv[1]) - 1.16) < 1e-9 and len(cv) == 3 and
              re.search(r"^nsteps\s*=\s*25000000\b", mdp, re.M) is not None)
        check("单轴 mdp：ref_p 只有 xy/z 两个值 + 三个压缩系数", ok,
              "ref_p=%s compressibility=%s" % (" ".join(rv), " ".join(cv)))
    except Exception as ex:
        check("单轴 mdp：ref_p 只有 xy/z 两个值 + 三个压缩系数", False, str(ex))

    # ---- 9.4 真正跑 grompp + dump，确认 TPR 里 z 向是 1.16 ----
    try:
        system = os.path.join(ROOT, "03_system")
        # v2.0 原生布局：GROMACS 在 env\bin.<SIMD>\，没有 conda 的 bin\gmx 包装脚本。
        # 统一经 mdplatform 解析可执行文件与环境（源码布局/安装布局都适用）。
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        from mdplatform.gmx import gmx_bin as _gmx_bin2, env_with_gmx as _env_with_gmx2
        gmx_exe = _gmx_bin2(ROOT, required=False) or "gmx"
        tmp = tempfile.mkdtemp(prefix="itim2_semi_tpr_")
        for fn in ("em.gro", "topol.top", "posire.itp", "posre.itp"):
            src = os.path.join(system, fn)
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(tmp, fn))
        semi = condmod.normalize({"kind": "semiisotropic", "tag": "单轴",
                                  "p_xy": 1.0, "p_z": 1.16,
                                  "duration_ns": 0.01})
        mdp = condmod.apply_to_mdp(tpl, semi)
        with open(os.path.join(tmp, "test.mdp"), "w", encoding="utf-8") as f:
            f.write(mdp)
        env = _env_with_gmx2(ROOT)
        gp = subprocess.run([gmx_exe, "grompp",
                             "-f", "test.mdp", "-c", "em.gro", "-p", "topol.top",
                             "-o", "test.tpr", "-maxwarn", "0"],
                            cwd=tmp, capture_output=True, text=True, env=env,
                            timeout=180)
        ok, detail = False, ""
        if gp.returncode != 0:
            detail = (gp.stderr or gp.stdout)[-300:]
        else:
            dp = subprocess.run([gmx_exe, "dump",
                                 "-s", "test.tpr"], cwd=tmp, capture_output=True,
                                text=True, env=env, timeout=180)
            m = re.search(r"ref-p\[\s*2\]=\{\s*([0-9.eE+-]+),\s*([0-9.eE+-]+),"
                          r"\s*([0-9.eE+-]+)\}", dp.stdout or "")
            if m:
                zval = float(m.group(3))
                ok = abs(zval - 1.16) < 1e-4
                detail = "TPR ref-p[z]=%.6g" % zval
            else:
                detail = "gmx dump 没找到 ref-p 矩阵"
        check("单轴条件真 grompp：TPR 中 z 向=1.16 bar", ok, detail)
    except Exception as ex:
        check("单轴条件真 grompp：TPR 中 z 向=1.16 bar", False, str(ex))

    # ---- 9.5 恒力 mdp：pN -> kJ/mol/nm ----
    try:
        force = condmod.normalize({"kind": "constant_force", "tag": "200pN",
                                   "force_pN": 200.0, "geometry": "axial",
                                   "duration_ns": 50.0})
        mdp = condmod.apply_to_mdp(tpl, force)
        m = re.search(r"^pull-coord1-k\s*=\s*([0-9.eE+-]+)", mdp, re.M)
        k = float(m.group(1)) if m else None
        ok = ("pull                = yes" in mdp and
              "pull-coord1-type    = constant-force" in mdp and
              "pull-group1-name    = PullA" in mdp and
              "pull-group2-name    = PullB" in mdp and
              k is not None and abs(k - 200.0 * condmod.PN_TO_KJNM) < 1e-3)
        check("恒力 mdp：200 pN -> 120.443 kJ/mol/nm 且按组名引用", ok,
              "k=%s" % k)
    except Exception as ex:
        check("恒力 mdp：200 pN -> 120.443 kJ/mol/nm 且按组名引用", False, str(ex))

    # ---- 9.6 0 pN 必须生成真正的 pull 对照 ----
    try:
        zero = condmod.normalize({"kind": "constant_force", "tag": "0pN",
                                  "force_pN": 0.0, "geometry": "axial",
                                  "duration_ns": 50.0})
        mdp = condmod.apply_to_mdp(tpl, zero)
        ok = ("pull                = yes" in mdp and
              re.search(r"^pull-coord1-k\s*=\s*0(?:\s|;|$)", mdp, re.M) is not None)
        check("0 pN 生成真正的 pull 对照（不是跳过）", ok)
    except Exception as ex:
        check("0 pN 生成真正的 pull 对照（不是跳过）", False, str(ex))

    # ---- 9.7 真 make_ndx：用残基编号而不是残基索引 ----
    try:
        from mdplatform import gmx as gmxmod
        import pullindex
        gmx = gmxmod.gmx_bin(ROOT)
        struct = os.path.join(ROOT, "03_system", "em.gro")
        tmp = tempfile.mkdtemp(prefix="itim2_pullidx_")
        os.makedirs(os.path.join(tmp, "04_md"), exist_ok=True)
        force = condmod.normalize({"kind": "constant_force", "tag": "200pN",
                                   "force_pN": 200.0, "geometry": "axial"})
        res = pullindex.ensure_pull_index(tmp, gmx, struct, force,
                                          log=lambda *a, **k: None)
        names = dict((n, i) for i, n in pullindex.parse_index_names(res["path"]))
        ok = (res.get("group1") in names and res.get("group2") in names and
              "r 700-701" in res.get("selection", "") and
              "ri " not in res.get("selection", ""))
        check("pull 索引实测：按残基编号 r 生成 PullA/PullB", ok,
              res.get("selection", ""))
    except Exception as ex:
        check("pull 索引实测：按残基编号 r 生成 PullA/PullB", False, str(ex))

    # ---- 9.8 mdconfig 渲染 run_meta（三种条件） ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_meta_")
        cfg = config_io.load(cfgpath)
        cfg["pressure_conditions"] = [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 10.0},
            {"kind": "semiisotropic", "tag": "单轴", "p_xy": 1.0, "p_z": 116.0,
             "duration_ns": 10.0},
            {"kind": "constant_force", "tag": "200pN", "force_pN": 200.0,
             "geometry": "axial", "axis": "z", "duration_ns": 10.0},
        ]
        cfg["run.replicas"] = 1
        cf = os.path.join(tmp, "config.yaml")
        config_io.save(cfg, cf)
        p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "mdconfig.py"),
                            "--config", cf, "--root", tmp, "--quiet"],
                           capture_output=True, text=True, timeout=120)
        meta = json.load(open(os.path.join(tmp, "04_md", "run_meta.json"),
                              encoding="utf-8")) if p.returncode == 0 else {}
        conds = meta.get("conditions") or []
        ana = json.load(open(os.path.join(tmp, "04_md", "analysis.json"),
                             encoding="utf-8")) if p.returncode == 0 else {}
        ok = (p.returncode == 0 and meta.get("condition_schema") == 3 and
              len(conds) == 3 and {c.get("kind") for c in conds} ==
              {"hydrostatic", "semiisotropic", "constant_force"} and
              all(c.get("display") and c.get("duration_ns") == 10.0 for c in conds) and
              ana.get("force_scan") is True and ana.get("hbond") is True)
        check("run_meta/analysis.json 记录三类条件与力扫描开关", ok,
              (p.stderr or p.stdout or "")[-240:] if p.returncode else
              "3 conditions / force_scan=True")
    except Exception as ex:
        check("run_meta/analysis.json 记录三类条件与力扫描开关", False, str(ex))

    # ---- 9.8b 重复数 3 vs run_meta 旧快照：必须标 stale，同步后按 3 次估算 ----
    try:
        import mdstatus as _ms2
        tmp = tempfile.mkdtemp(prefix="itim2_sync3_")
        for d in ("04_md", "03_system", "08_gui"):
            os.makedirs(os.path.join(tmp, d), exist_ok=True)
        cfg = schema.default_config()
        cfg["pressure_conditions"] = [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 100.0}]
        cfg["prod.time"] = 100.0
        cfg["run.replicas"] = 2
        cfg["run.parallel"] = 1
        cfg["run.nthreads"] = 8
        cf = os.path.join(tmp, "08_gui", "config.yaml")
        config_io.save(cfg, cf)

        def _sync():
            return subprocess.run(
                [sys.executable, os.path.join(ROOT, "tools", "mdconfig.py"),
                 "--config", cf, "--root", tmp, "--quiet"],
                capture_output=True, text=True, timeout=120)

        p1 = _sync()
        meta = json.load(open(os.path.join(tmp, "04_md", "run_meta.json"),
                              encoding="utf-8")) if p1.returncode == 0 else {}
        open(os.path.join(tmp, "03_system", "em.gro"), "w").write("x")
        open(os.path.join(tmp, "03_system", ".system_sig"), "w").write(
            meta.get("system_sig", ""))
        open(os.path.join(tmp, "03_system", ".em_sig"), "w").write(
            meta.get("em_sig", ""))
        old = (_ms2.gmxmod.gpu_status, _ms2.mdrun_procs, _ms2.scheduler_active)
        _ms2.gmxmod.gpu_status = lambda *a, **k: {"available": False, "device": "CPU"}
        _ms2.mdrun_procs = lambda *a, **k: []
        _ms2.scheduler_active = lambda *a, **k: False
        try:
            st2 = _ms2.collect(tmp, with_speed=False)
            cfg["run.replicas"] = 3
            config_io.save(cfg, cf)
            st_stale = _ms2.collect(tmp, with_speed=False)
            p3 = _sync()
            meta3 = json.load(open(os.path.join(tmp, "04_md", "run_meta.json"),
                                   encoding="utf-8")) if p3.returncode == 0 else {}
            open(os.path.join(tmp, "03_system", ".system_sig"), "w").write(
                meta3.get("system_sig", ""))
            open(os.path.join(tmp, "03_system", ".em_sig"), "w").write(
                meta3.get("em_sig", ""))
            st3 = _ms2.collect(tmp, with_speed=False)
            ok = (p1.returncode == 0 and p3.returncode == 0 and
                  len(st2.get("tasks") or []) == 2 and
                  st_stale.get("config_stale") is True and
                  int(st_stale.get("config_replicas") or 0) == 3 and
                  any("3" in x and "2" in x for x in
                      (st_stale.get("config_stale_reasons") or [])) and
                  len(st3.get("tasks") or []) == 3 and
                  st3.get("config_stale") is False and
                  (st3["summary"].get("remain_prod_s") or 0) >
                  (st2["summary"].get("remain_prod_s") or 0))
            check("3 次重复：旧 run_meta 标 stale，同步后按 3 次重复估算", ok,
                  "tasks 2→%d, prod_s %.0f→%.0f, reasons=%s" % (
                      len(st3.get("tasks") or []),
                      st2["summary"].get("remain_prod_s") or 0,
                      st3["summary"].get("remain_prod_s") or 0,
                      st_stale.get("config_stale_reasons")))
        finally:
            _ms2.gmxmod.gpu_status, _ms2.mdrun_procs, _ms2.scheduler_active = old
            import shutil as _sh
            _sh.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        check("3 次重复：旧 run_meta 标 stale，同步后按 3 次重复估算", False, str(ex))

    # ---- 9.8c analysis_finalize 前只刷新 analysis.json，不动 run_meta ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_anaonly_")
        for d in ("04_md", "08_gui"):
            os.makedirs(os.path.join(tmp, d), exist_ok=True)
        cfg = schema.default_config()
        cfg["pressure_conditions"] = [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 100.0}]
        cfg["run.replicas"] = 3
        cf = os.path.join(tmp, "08_gui", "config.yaml")
        config_io.save(cfg, cf)
        p0 = subprocess.run(
            [sys.executable, os.path.join(ROOT, "tools", "mdconfig.py"),
             "--config", cf, "--root", tmp, "--quiet"],
            capture_output=True, text=True, timeout=120)
        meta_path = os.path.join(tmp, "04_md", "run_meta.json")
        meta0 = open(meta_path, encoding="utf-8").read()
        cfg["ana.stride"] = 25
        cfg["ana.discard_ns"] = 7.5
        config_io.save(cfg, cf)
        p1 = subprocess.run(
            [sys.executable, os.path.join(ROOT, "tools", "mdconfig.py"),
             "--config", cf, "--root", tmp, "--analysis-only", "--quiet"],
            capture_output=True, text=True, timeout=120)
        ana = json.load(open(os.path.join(tmp, "04_md", "analysis.json"),
                             encoding="utf-8"))
        meta1 = open(meta_path, encoding="utf-8").read()
        ok = (p0.returncode == 0 and p1.returncode == 0 and
              int(ana.get("stride")) == 25 and
              abs(float(ana.get("discard_ns")) - 7.5) < 1e-9 and
              meta0 == meta1)
        check("收尾前仅刷新 analysis.json（不碰 run_meta）", ok,
              "stride=%s discard=%s" % (ana.get("stride"), ana.get("discard_ns")))
        import shutil as _sh
        _sh.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        check("收尾前仅刷新 analysis.json（不碰 run_meta）", False, str(ex))

    # ---- 9.9 校验：力扫描缺 0 pN 对照 ----
    try:
        cfg = config_io.load(cfgpath)
        cfg["pressure_conditions"] = [
            {"kind": "constant_force", "tag": "200pN", "force_pN": 200.0,
             "geometry": "axial", "duration_ns": 50.0},
            {"kind": "constant_force", "tag": "600pN", "force_pN": 600.0,
             "geometry": "axial", "duration_ns": 50.0},
            {"kind": "constant_force", "tag": "1200pN", "force_pN": 1200.0,
             "geometry": "axial", "duration_ns": 50.0},
        ]
        msgs = config_io.validate(cfg)
        ok = any(lv == "warn" and "缺少 0 pN 对照" in m for lv, _, m in msgs)
        check("校验：力扫描缺 0 pN 对照会明确警告", ok)
    except Exception as ex:
        check("校验：力扫描缺 0 pN 对照会明确警告", False, str(ex))

    # ---- 9.10 校验：1.0 vs 1.16 bar 必须是阴性对照 ----
    try:
        cfg = config_io.load(cfgpath)
        cfg["pressure_conditions"] = [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 100.0},
            {"kind": "hydrostatic", "tag": "加压", "ref_p": 1.16, "duration_ns": 100.0},
        ]
        msgs = config_io.validate(cfg)
        text = "\n".join(m for _, _, m in msgs)
        ok = ("阴性对照" in text and "0.008–0.03 pN" in text and
              "1.0 vs 1.16" in text)
        check("校验：1.0 vs 1.16 bar 标为阴性对照并给出合力", ok)
    except Exception as ex:
        check("校验：1.0 vs 1.16 bar 标为阴性对照并给出合力", False, str(ex))

    # ---- 9.11 批次归档：manifest 哈希、只复制、轨迹一并保存 ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_batch_")
        for d in ("08_gui", "04_md/rep1/p1", "05_analysis/data", "06_figures", "07_report"):
            os.makedirs(os.path.join(tmp, d), exist_ok=True)
        cf = os.path.join(tmp, "08_gui", "config.yaml")
        with open(cf, "w", encoding="utf-8") as f:
            f.write("project.name: selftest\n")
        with open(os.path.join(tmp, "04_md", "run_meta.json"), "w", encoding="utf-8") as f:
            json.dump({"conditions": [{"slug": "p1", "kind": "hydrostatic",
                                       "ref_p": 1.0}], "n_tasks": 1}, f)
        with open(os.path.join(tmp, "04_md", "analysis.json"), "w", encoding="utf-8") as f:
            json.dump({"stride": 5}, f)
        with open(os.path.join(tmp, "05_analysis", "data", "demo_rmsd.csv"), "w") as f:
            f.write("time_ps,rmsd_A\n0,1.0\n")
        with open(os.path.join(tmp, "04_md", "rep1", "p1", "prod.xtc"), "wb") as f:
            f.write(b"NOT_A_REAL_TRAJECTORY" * 100)
        old_idle = runstore._idle
        old_gv, old_gpu = runstore.gromacs_version, runstore.gpu_info
        runstore._idle = lambda root: True
        runstore.gromacs_version = lambda root: ""
        runstore.gpu_info = lambda root: {}
        try:
            m = runstore.archive(tmp, label="自检批次", run_id="selftest_batch",
                                 log=lambda *a, **k: None)
        finally:
            runstore._idle = old_idle
            runstore.gromacs_version, runstore.gpu_info = old_gv, old_gpu
        mf = os.path.join(tmp, "runs", "selftest_batch", "manifest.json")
        man = json.load(open(mf, encoding="utf-8")) if os.path.exists(mf) else {}
        batches = runstore.list_batches(tmp)
        ver0 = runstore.verify_manifest(tmp, man)
        artifact_keys = list((man.get("artifacts") or {}).keys())
        ok = (man.get("label") == "自检批次" and
              man.get("schema") == 2 and
              "git_commit" in man and "environment" in man and
              bool(artifact_keys) and
              not any(str(k).startswith("..") for k in artifact_keys) and
              bool(ver0.get("ok")) and
              man.get("config_sha256") == runstore.sha256(cf) and
              m.get("run_id") == "selftest_batch" and
              os.path.exists(os.path.join(tmp, "runs", "selftest_batch",
                                          "04_md", "rep1", "p1", "prod.xtc")) and
              any(b.get("run_id") == "selftest_batch" for b in batches))
        with open(os.path.join(tmp, "04_md", "rep1", "p1", "prod.xtc"), "ab") as f:
            f.write(b"tampered")
        ver1 = runstore.verify_manifest(tmp, man)
        ok = ok and (not ver1.get("ok")) and ver1.get("size_mismatch", 0) >= 1
        check("批次归档：schema 2 manifest + 哈希 + 篡改可见 + 轨迹一并保存", ok,
              "%d 个历史批次" % len(batches))
    except Exception as ex:
        check("批次归档：schema 2 manifest + 哈希 + 篡改可见 + 轨迹一并保存", False, str(ex))

    # ---- 9.12 批次路径切换 ----
    try:
        old_base = paths.active_base()
        tmp = tempfile.mkdtemp(prefix="itim2_paths_")
        paths.set_batch(base_path=tmp)
        ok = (paths.base() == tmp and paths.active_id() == os.path.basename(tmp) and
              paths.is_historical() and paths.data_dir().startswith(tmp))
        paths.set_batch(base_path=old_base)
        check("结果页批次切换只改 paths.base()", ok)
    except Exception as ex:
        try:
            paths.set_batch(base_path=old_base)
        except Exception:
            pass
        check("结果页批次切换只改 paths.base()", False, str(ex))

    # ---- 9.13 Excel：至少 10 个 sheet，缺数据也保留 ----
    try:
        old_base = paths.active_base()
        tmp = tempfile.mkdtemp(prefix="itim2_xlsx_")
        paths.set_batch(base_path=tmp)
        xlsx = os.path.join(tmp, "out.xlsx")
        try:
            _, n = exporters.export_excel(xlsx, tags=[])
        finally:
            paths.set_batch(base_path=old_base)
        import openpyxl
        wb = openpyxl.load_workbook(xlsx, read_only=True)
        need = {"总览", "参数", "RMSD", "RMSF", "二级结构", "氢键_逐帧",
                "盐桥_逐帧", "聚类", "表面静电", "力扫描_逐帧"}
        ok = n >= 10 and need.issubset(set(wb.sheetnames))
        check("Excel 导出：≥10 个 sheet 且缺数据不消失", ok,
              "%d 个 sheet" % n)
    except Exception as ex:
        check("Excel 导出：≥10 个 sheet 且缺数据不消失", False, str(ex))

    # ---- 9.14 报告 12 章齐全 + 口径写清楚 ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_report_")
        ad = os.path.join(tmp, "05_analysis", "data")
        os.makedirs(os.path.join(tmp, "04_md"), exist_ok=True)
        os.makedirs(ad, exist_ok=True)
        with open(os.path.join(tmp, "04_md", "run_meta.json"), "w", encoding="utf-8") as f:
            json.dump({"replicas": 2, "conditions": [
                {"slug": "p1", "kind": "hydrostatic", "tag": "常压", "ref_p": 1.0},
                {"slug": "p1p16", "kind": "hydrostatic", "tag": "加压", "ref_p": 1.16},
            ]}, f)
        with open(os.path.join(ad, "demo_dssp_summary.csv"), "w") as f:
            f.write("H,G,I,E,B,T,S,C\n0.1,0,0,0.1,0,0.2,0.1,0.5\n")
        out = os.path.join(tmp, "report.md")
        report.build_report(ad, {"序列": "TVYSEIRKVDP", "盐浓度": "0.15 mol/L"},
                            out)
        text = open(out, encoding="utf-8").read()
        missing = [n for n in range(1, 13) if ("## %d." % n) not in text]
        ok = (not missing and "阴性对照" in text and "机械恒力" in text and
              "Bell" in text and "APBS" in text)
        check("报告：1–12 章齐全且压力/力学口径明确", ok,
              "缺章 %s" % missing if missing else "12/12")
    except Exception as ex:
        check("报告：1–12 章齐全且压力/力学口径明确", False, str(ex))

    # ---- 9.14b 报告拒绝旧格式/异批次 QC，且不因旧结构崩溃 ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_oldqc_")
        ad = os.path.join(tmp, "05_analysis", "data")
        os.makedirs(os.path.join(tmp, "04_md"), exist_ok=True)
        os.makedirs(ad, exist_ok=True)
        with open(os.path.join(ad, "demo_dssp_summary.csv"), "w") as f:
            f.write("H,G,I,E,B,T,S,C\n0.1,0,0,0.1,0,0.2,0.1,0.5\n")
        with open(os.path.join(ad, "qc_production.json"), "w", encoding="utf-8") as f:
            json.dump({"schema": 1, "root": tmp, "runs": [
                {"tag": "rep1_p1", "energy": {"series": {
                    "temperature_K": {"mean": 300, "sd": None}}}}]}, f)
        data = report.collect(ad)
        ok1 = (data.get("qc") == {} and "旧版格式" in (data.get("qc_issue") or ""))
        out = os.path.join(tmp, "oldqc_report.md")
        report.build_report(ad, {"序列": "TVYSEIRKVDP"}, out)
        text = open(out, encoding="utf-8").read()
        ok2 = ("QC 数据不可用" in text and "rep1_p1" not in text)
        # schema 2 但 root 指向别的批次 -> 也必须拒绝
        with open(os.path.join(ad, "qc_production.json"), "w", encoding="utf-8") as f:
            json.dump({"schema": 2, "complete": True, "root": "/other/batch",
                       "runs": [{"tag": "demo_equil"}]}, f)
        data2 = report.collect(ad)
        ok3 = (data2.get("qc") == {} and
               "其他批次" in (data2.get("qc_issue") or ""))
        check("报告拒绝旧格式/异批次 QC 且不崩溃", ok1 and ok2 and ok3,
              data.get("qc_issue", "") + " / " + data2.get("qc_issue", ""))
        import shutil as _sh
        _sh.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        check("报告拒绝旧格式/异批次 QC 且不崩溃", False, str(ex))

    # ---- 9.14c qc_production 启动清理旧输出并原子写 schema 2 ----
    try:
        import qc_production
        tmp = tempfile.mkdtemp(prefix="itim2_qcpurge_")
        os.makedirs(os.path.join(tmp, "04_md"), exist_ok=True)
        data_dir = os.path.join(tmp, "05_analysis", "data")
        os.makedirs(data_dir, exist_ok=True)
        for name in ("qc_production.json", "qc_production.csv",
                     "replicate_statistics.json"):
            with open(os.path.join(data_dir, name), "w", encoding="utf-8") as f:
                f.write('{"schema": 1, "stale": true}')
        out = qc_production.run(tmp, log=lambda *a, **k: None)
        rs = json.load(open(os.path.join(data_dir, "replicate_statistics.json"),
                            encoding="utf-8"))
        ok = (out.get("schema") == 2 and out.get("complete") is True and
              out.get("n_runs") == 0 and out.get("runs") == [] and
              rs.get("schema") == 2 and
              os.path.exists(os.path.join(data_dir, "qc_production.csv")) and
              json.load(open(os.path.join(data_dir, "qc_production.json"),
                             encoding="utf-8")).get("stale") is None)
        check("生产段 QC 清理旧输出并写 schema 2（空批次也有完整状态）", ok,
              "schema=%s n_runs=%s" % (out.get("schema"), out.get("n_runs")))
        import shutil as _sh
        _sh.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        check("生产段 QC 清理旧输出并写 schema 2（空批次也有完整状态）", False, str(ex))

    # ---- 9.14d GUI 一键收尾流水线包含生产段 QC ----
    try:
        import analysis_finalize
        steps = analysis_finalize.pipeline_steps(ROOT)
        titles = [t for t, _ in steps]
        has_qc = any("qc_production.py" in " ".join(str(x) for x in argv)
                     for _, argv in steps)
        cmd = exporters.analysis_command()
        cmd_txt = " ".join(str(x) for x in cmd)
        ok = ("生产段 QC" in titles and has_qc and
              "analysis_finalize.py" in cmd_txt)
        check("一键收尾：轨迹分析后必经生产段 QC", ok, "、".join(titles))
    except Exception as ex:
        check("一键收尾：轨迹分析后必经生产段 QC", False, str(ex))

    # ---- 9.15 力扫描 go/no-go：不足 2 档不得强行 Bell ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_forcescan_")
        os.makedirs(os.path.join(tmp, "04_md"), exist_ok=True)
        os.makedirs(os.path.join(tmp, "05_analysis", "data"), exist_ok=True)
        meta = {"conditions": [
            {"slug": "f0pn_ax", "kind": "constant_force", "force_pN": 0.0},
            {"slug": "f200pn_ax", "kind": "constant_force", "force_pN": 200.0},
            {"slug": "f600pn_ax", "kind": "constant_force", "force_pN": 600.0},
        ]}
        with open(os.path.join(tmp, "04_md", "run_meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        for rep, n in (("rep1", 6), ("rep2", 5)):
            with open(os.path.join(tmp, "05_analysis", "data",
                                   "%s_f200pn_ax_force_metrics.json" % rep), "w") as f:
                json.dump({"total_ns": 50.0, "n_events": n,
                           "rate_per_ns": n / 50.0}, f)
            with open(os.path.join(tmp, "05_analysis", "data",
                                   "%s_f600pn_ax_force_metrics.json" % rep), "w") as f:
                json.dump({"total_ns": 50.0, "n_events": 0,
                           "rate_per_ns": 0.0}, f)
        p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "forcescan.py"),
                            "--root", tmp], capture_output=True, text=True, timeout=60)
        bell = json.load(open(os.path.join(tmp, "05_analysis", "data",
                                           "force_scan_bell.json"), encoding="utf-8"))
        ok = (p.returncode == 0 and bell.get("go") is False and
              bell.get("bell") is None and "NO-GO" in p.stdout)
        check("力扫描：不足 2 档事件时 NO-GO 且不输出 Bell", ok,
              (p.stdout or p.stderr or "").strip()[-160:])
    except Exception as ex:
        check("力扫描：不足 2 档事件时 NO-GO 且不输出 Bell", False, str(ex))

    # ---- 9.16 结构诊断计划：缺对照必须 needs_input，禁止反推 CD 百分比 ----
    try:
        tmp = tempfile.mkdtemp(prefix="itim2_diag_")
        os.makedirs(os.path.join(tmp, "04_md"), exist_ok=True)
        os.makedirs(os.path.join(tmp, "02_structure"), exist_ok=True)
        with open(os.path.join(tmp, "04_md", "run_meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"project_name": "自检", "sequence": "TVYSEIRKVDP",
                       "first_resid": 700}, f)
        with open(os.path.join(tmp, "02_structure", "ITIM2_from_AF.pdb"), "w") as f:
            f.write("END\n")
        p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "diagnostic_plan.py"),
                            "--root", tmp], capture_output=True, text=True, timeout=60)
        plan = json.load(open(os.path.join(tmp, "07_report", "diagnostic_plan.json"),
                              encoding="utf-8"))
        md = open(os.path.join(tmp, "07_report", "ITIM2_MD_结构诊断计划.md"),
                  encoding="utf-8").read()
        ok = (p.returncode == 0 and plan.get("total_planned_ns") == 1200 and
              plan.get("ready_arms") == 2 and plan.get("needs_input_arms") == 2 and
              "不得构造一个恰好 16.7%" in md and
              all(a.get("status") == "needs_input" for a in plan.get("arms", [])
                  if a.get("id") in ("alpha_helix", "beta_hairpin")))
        check("结构诊断计划：缺螺旋/发夹输入时明确 NEEDS_INPUT 且禁止反推", ok,
              (p.stdout or p.stderr or "").strip()[-160:])
    except Exception as ex:
        check("结构诊断计划：缺螺旋/发夹输入时明确 NEEDS_INPUT 且禁止反推", False, str(ex))

    # ---- 9.17 结构来源与 CD 口径：真实文件记录 + 缺失/不匹配失败关闭 ----
    try:
        tools_dir = os.path.join(ROOT, "tools")
        sys.path.insert(0, tools_dir)
        import shutil
        import structure_source
        import cd_experiment
        tmp = tempfile.mkdtemp(prefix="itim2_trace_")
        os.makedirs(os.path.join(tmp, "02_structure"))
        shutil.copy2(os.path.join(ROOT, "02_structure", "ITIM2_from_AF.pdb"),
                     os.path.join(tmp, "02_structure", "AF.pdb"))
        eng = {"project": {"workdir": tmp},
               "seq": {"sequence": "TVYSEIRKVDP", "first_resid": 700},
               "structure": {"source": "alphafold", "path": "02_structure/AF.pdb",
                             "chain": "A", "role": "diagnostic"},
               "forcefield": {"ff": "amber14sb", "water": "tip3p",
                              "termini": "charged", "ignh": True},
               "box": {"type": "cubic", "distance": 1.0, "center": True},
               "ions": {"conc": 0.15, "pname": "NA", "nname": "CL",
                        "neutralize": True}}
        _, rec = structure_source.prepare_structure(tmp, eng, force=True,
                                                    log=lambda *a, **k: None)
        struct_ok = (abs(float(rec.get("plddt_mean") or 0) - 36.6545) < 0.01 and
                     abs(float((rec.get("initial_dssp") or {}).get("C") or 0) - 100.0) < 0.01)
        bad = json.loads(json.dumps(eng))
        bad["structure"]["path"] = "02_structure/missing.pdb"
        try:
            structure_source.prepare_structure(tmp, bad, force=True,
                                                log=lambda *a, **k: None)
            struct_ok = False
        except structure_source.StructureSourceError:
            pass
        sp = os.path.join(tmp, "cd.csv")
        with open(sp, "w") as f:
            f.write("wavelength_nm,mdeg\n200,1\n210,2\n220,3\n")
        cd = cd_experiment.import_cd(tmp, sp, "", "selftest")
        need = {"浓度", "缓冲液", "温度", "光程", "拟合方法", "参考集", "聚集状态"}
        cd_ok = (cd.get("beta_pct") is None and need.issubset(set(cd.get("missing_metadata") or []))
                 and any("CD 元数据缺少" in w for w in cd.get("warnings") or []))
        check("结构来源记录 pLDDT/DSSP + 缺文件停止；CD 缺项告警不填默认值",
              struct_ok and cd_ok, "pLDDT %.2f" % float(rec.get("plddt_mean") or 0))
    except Exception as ex:
        check("结构来源记录 pLDDT/DSSP + 缺文件停止；CD 缺项告警不填默认值", False, str(ex))

    # =================================================================
    print()
    print("=" * 74)
    print("⑩ v1.6 多拷贝 / REMD 参数、装配与标签")
    print("=" * 74)
    try:
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import shutil
        import assemble_copies
        import remd as remdmod
        import mdlayout
        import build_system
        from gui import report as report_mod

        cfg0 = schema.default_config()
        check("多拷贝/REMD 字段默认值",
              cfg0.get("system.copies") == 1
              and cfg0.get("remd.enabled") is False
              and str(cfg0.get("ana.beta_mode") or "").startswith("仅 E"),
              "copies=%s, remd=%s" % (cfg0.get("system.copies"),
                                      cfg0.get("remd.enabled")))
        cfg = dict(cfg0)
        cfg.update({"system.copies": 4,
                    "system.arrangement": "随机分散（推荐）",
                    "remd.enabled": True, "remd.replicas": 8,
                    "remd.tmin": 298.15, "remd.tmax": 380.0,
                    "ana.beta_mode": "B+E（CD 口径，β-桥 + 扩展 β）"})
        eng = config_io.to_engine(cfg)
        check("参数 -> 引擎：system/remd/beta_mode",
              eng["system"]["copies"] == 4
              and eng["system"]["arrangement"] == "random"
              and eng["remd"]["replicas"] == 8
              and eng["remd"]["ladder"] == "geometric"
              and eng["analysis"]["beta_mode"] == "B+E",
              "copies=%s, repl=%s" % (eng["system"]["copies"],
                                      eng["remd"]["replicas"]))
        # IDP 力场 + TIP4P-D
        cfg_idp = dict(cfg0)
        cfg_idp.update({"ff.forcefield": "AMBER99SB-ILDN-IDP",
                        "ff.water": "TIP4P-D"})
        eng_idp = config_io.to_engine(cfg_idp)
        check("IDP 力场 / TIP4P-D 映射",
              eng_idp["forcefield"]["ff"] == "amber99sb-ildn-idp"
              and eng_idp["forcefield"]["water"] == "tip4p-d",
              "%s / %s" % (eng_idp["forcefield"]["ff"],
                           eng_idp["forcefield"]["water"]))
        cfg_bad = dict(cfg0)
        cfg_bad.update({"ff.forcefield": "amber14sb", "ff.water": "TIP4P-D"})
        bad_w = [m for lv, k, m in config_io.validate(cfg_bad)
                 if lv == "error" and k == "ff.water"]
        check("TIP4P-D 只能配 IDP 力场", bool(bad_w), (bad_w or [""])[0][:70])
        ff_file = os.path.join(ROOT, "tools", "forcefields",
                               "amber99sb-ildn-idp.ff", "tip4p-d.itp")
        ff_txt = open(ff_file, encoding="utf-8").read() if os.path.exists(ff_file) else ""
        check("IDP 力场目录与 TIP4P-D 参数存在",
              "0.58" in ff_txt and "-1.16" in ff_txt,
              ff_file if ff_txt else "缺少 tip4p-d.itp")
        est = config_io.estimate(cfg)
        check("工期估算计入链数与温度副本",
              est["copies"] == 4 and est["remd_replicas"] == 8
              and est["remd_total_ns"] > est["total_ns"],
              "总采样 %.0f ns" % est["remd_total_ns"])

        tmp = tempfile.mkdtemp(prefix="itim_selftest_copy_")
        try:
            gro = os.path.join(ROOT, "03_system", "pep.gro")
            rec = assemble_copies.assemble(
                gro, os.path.join(tmp, "c4.gro"), os.path.join(tmp, "c4.pdb"),
                copies=4, arrangement="random", seed=7,
                log=lambda *a, **k: None)
            with open(os.path.join(tmp, "c4.gro"), encoding="utf-8") as f:
                n_atoms = int(f.read().splitlines()[1].strip())
            check("装配 4 链：原子数 = 4 × 单体",
                  n_atoms == 4 * rec["atoms_per_copy"], f"{n_atoms} 原子")
            vol = rec["box_volume_nm3"]
            check("等效浓度公式 c=1660.539·N/V",
                  abs(rec["effective_conc_mM"] - 1660.539 * 4 / vol) < 0.01,
                  "%.3f mM / %.1f nm³" % (rec["effective_conc_mM"], vol))
            rec2 = assemble_copies.assemble(
                gro, os.path.join(tmp, "c4b.gro"), os.path.join(tmp, "c4b.pdb"),
                copies=4, arrangement="random", seed=7,
                log=lambda *a, **k: None)
            check("同种子装配可复现", rec["centers_nm"] == rec2["centers_nm"],
                  "4 条链质心一致")

            top = os.path.join(tmp, "topol.top")
            with open(top, "w", encoding="utf-8") as f:
                f.write("[ moleculetype ]\nProtein_chain_A 3\n\n"
                        "[ molecules ]\nProtein_chain_A     1\n")
            build_system.Builder._patch_molecule_count(None, top, 4)
            check("拓扑 [molecules] 蛋白计数改为 4",
                  "Protein_chain_A     4" in open(top, encoding="utf-8").read())

            check("温度目录标签",
                  mdlayout.tag_of({"rep": 1, "slug": "p1", "temp": 298.15})
                  == "rep1_p1_T298p15")
            temps = remdmod.temperature_ladder(298.15, 380.0, 8)
            check("REMD 温度阶梯端点与副本数",
                  len(temps) == 8 and abs(temps[0] - 298.15) < 0.01
                  and abs(temps[-1] - 380.0) < 0.01,
                  " / ".join("%g" % t for t in (temps[0], temps[-1])))
            check("交换步数 2 ps / 2 fs = 1000",
                  remdmod.exchange_steps(2.0, 0.002) == 1000)
            sys.path.insert(0, os.path.join(ROOT, "tools"))
            try:
                from mdplatform.gmx import gmx_bin as _gmx_bin3
                _gmx_for_mpi = _gmx_bin3(ROOT, required=False) or "gmx"
            except Exception:
                _gmx_for_mpi = "gmx"
            ok_mpi, detail = remdmod.mpi_support(_gmx_for_mpi)
            check("MPI 能力检测给出明确结论",
                  isinstance(ok_mpi, bool) and bool(detail), detail[:70])

            # 几何校验：客户给的 α-螺旋文件必须被拦住；正常 peptide.pdb 必须通过
            import structure_validate
            alpha = os.path.join(ROOT, "02_structure", "_incoming_20261105",
                                 "TVYSEIRKVDP_alpha_helix.pdb")
            if os.path.exists(alpha):
                bad = structure_validate.validate_pdb(alpha)
                check("非法 α-螺旋结构被几何校验拦截",
                      not bad["ok"] and any("N–CA" in e or "缺少侧链" in e
                                            for e in bad["errors"]),
                      (bad["errors"] or [""])[0][:60])
            beta = os.path.join(ROOT, "02_structure", "_incoming_20261106",
                                "TVYSEIRKVDP_beta_hairpin.pdb")
            if os.path.exists(beta):
                bad_b = structure_validate.validate_pdb(beta)
                check("主链 180° 共线被几何校验拦截",
                      not bad_b["ok"] and any("180" in e for e in bad_b["errors"]),
                      (bad_b["errors"] or [""])[0][:70])
            good = structure_validate.validate_pdb(
                os.path.join(ROOT, "02_structure", "peptide.pdb"))
            check("合法起始结构通过几何校验",
                  good["ok"], "%d 残基 / %d 链" % (good["n_residues"], good["n_chains"]))

            fake = (
                "Replica exchange statistics\n"
                "Repl                Empirical Transition Matrix\n"
                "Repl       1       2\n"
                "Repl  0.6667  0.3333  0\n"
                "Repl  0.3333  0.6667  1\n"
            )
            parsed = remdmod.parse_exchange_log(fake)
            check("REMD 转移矩阵解析：接受率 = 1 - 平均对角",
                  parsed["acceptance"] is not None
                  and abs(parsed["acceptance"] - 1 / 3) < 0.01,
                  "%.1f%%" % (100 * (parsed["acceptance"] or 0)))

            d = os.path.join(tmp, "data")
            os.makedirs(d)
            open(os.path.join(d, "x_dssp_summary.csv"), "w").close()
            open(os.path.join(d, "x_chain1_dssp_summary.csv"), "w").close()
            check("报告轨迹标签排除逐链文件",
                  report_mod._tags(d) == ["x"], str(report_mod._tags(d)))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        traceback.print_exc()
        check("v1.6 多拷贝/REMD 自检", False, str(ex))

    print()
    print("=" * 74)
    print("⑪ 执行环境适配（本机 / WSL2）")
    print("=" * 74)
    try:
        if os.path.join(ROOT, "tools") not in sys.path:
            sys.path.insert(0, os.path.join(ROOT, "tools"))
        from mdplatform import execenv

        check("Windows -> WSL 路径转换",
              execenv.win_to_wsl(r"D:\DNA-TEST-LOCAL\04_md")
              == "/mnt/d/DNA-TEST-LOCAL/04_md",
              execenv.win_to_wsl(r"D:\DNA-TEST-LOCAL\04_md"))
        check("WSL -> Windows 路径转换",
              execenv.wsl_to_win("/mnt/d/DNA-TEST-LOCAL/04_md")
              == r"D:\DNA-TEST-LOCAL\04_md",
              execenv.wsl_to_win("/mnt/d/DNA-TEST-LOCAL/04_md"))
        try:
            execenv.win_to_wsl(r"\\server\share\project")
            unc_ok = False
        except execenv.ExecEnvError:
            unc_ok = True
        check("网络盘不能用于 WSL 工作区", unc_ok)

        check("执行环境模式：中文值映射",
              execenv.normalize_mode("WSL2（REMD 虚拟环境）") == "wsl"
              and execenv.normalize_mode("本机（Windows 原生）") == "native"
              and execenv.normalize_mode("自动（按任务选择）") == "auto")
        check("执行环境模式：auto + Windows + REMD -> WSL",
              execenv.effective_kind("auto", True, "windows") == "wsl"
              and execenv.effective_kind("auto", False, "windows") == "native"
              and execenv.effective_kind("native", True, "windows") == "native")

        script = execenv.shell_script(
            ["python", "x.py"], cwd="/mnt/d/x",
            env={"PEPEASE_EXEC_ENV": "wsl", "PATH": "/opt/engine/bin"})
        check("WSL 启动脚本保留 PATH 展开与显式环境变量",
              "export PEPEASE_EXEC_ENV=wsl" in script
              and "export PATH=/opt/engine/bin:$PATH" in script
              and "cd /mnt/d/x" in script)

        cfg0 = schema.default_config()
        cfg0["remd.enabled"] = True
        for label, want in (("自动（按任务选择）", "wsl"),
                            ("本机（Windows 原生）", "native"),
                            ("WSL2（REMD 虚拟环境）", "wsl")):
            c = dict(cfg0)
            c["runtime.exec_env"] = label
            if sys.platform.startswith("win"):
                got = config_io.effective_exec_env(c)
                check("运行环境校验：%s" % label, got == want, got)
        if sys.platform.startswith("win"):
            c = dict(cfg0); c["runtime.exec_env"] = "本机（Windows 原生）"
            errs = [m for lv, _, m in config_io.validate(c) if lv == "error"]
            check("Windows + REMD + 本机：明确报错",
                  any("Windows 原生" in m for m in errs))
            c["runtime.exec_env"] = "自动（按任务选择）"
            errs = [m for lv, _, m in config_io.validate(c) if lv == "error"
                    and ("REMD" in m or "Windows 原生" in m or "执行环境" in m)]
            check("Windows + REMD + 自动：不再拦截", not errs, str(errs[:1]))

        # 体系指纹的跨平台写法：现有 .system_sig 用哪种写法，就沿用哪种，
        # 避免 D:\... 与 /mnt/d/... 的差异触发重建/归档。
        import shutil
        import mdconfig as mdconfig_mod
        from signatures import system_signature
        td = tempfile.mkdtemp(prefix="itim2_sig_")
        try:
            os.makedirs(os.path.join(td, "03_system"))
            eng = config_io.to_engine(cfg0)
            eng["project"]["workdir"] = td
            native = system_signature(eng, "native")
            wsl_sig = system_signature(eng, "wsl")
            with open(os.path.join(td, "03_system", ".system_sig"), "w") as f:
                f.write(native)
            got, style = mdconfig_mod._choose_system_sig(eng, td, "wsl")
            check("体系指纹：沿用现有本机写法", got == native and style == "native",
                  "%s/%s" % (got, style))
            if wsl_sig == native:
                # 原生 Linux 上两种路径写法归一化后相同，WSL 用例无从区分
                print("  [SKIP] 体系指纹：原生 Linux 上 WSL/本机签名相同")
            else:
                with open(os.path.join(td, "03_system", ".system_sig"), "w") as f:
                    f.write(wsl_sig)
                got, style = mdconfig_mod._choose_system_sig(eng, td, "native")
                check("体系指纹：沿用现有 WSL 写法", got == wsl_sig and style == "wsl",
                      "%s/%s" % (got, style))
        finally:
            shutil.rmtree(td, ignore_errors=True)
    except Exception as ex:
        traceback.print_exc()
        check("执行环境适配自检", False, str(ex))

    print()
    print("=" * 74)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  ✗ " + f)
    print("=" * 74)
    return 1 if FAIL else 0


if __name__ == "__main__":
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        rc = main()
    except Exception:
        traceback.print_exc()
        rc = 2
    try:
        outdir = os.path.join(HERE, "test_report")
        os.makedirs(outdir, exist_ok=True)
        with open(os.path.join(outdir, "selftest.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "started": started,
                "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
                "pass": len(PASS),
                "fail": len(FAIL),
                "total": len(PASS) + len(FAIL),
                "failed_items": list(FAIL),
                "version": __import__("gui").__version__,
            }, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except Exception:
        traceback.print_exc()
    sys.exit(rc)
