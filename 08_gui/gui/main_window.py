# -*- coding: utf-8 -*-
"""主窗口"""
import os, sys, json, time, traceback
from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import Qt, QProcess

from . import schema, config_io, md_bridge, exporters, results, build_stamp
from .theme import QSS
from .pages import build_pages, MonitorPage, ResultPage
from . import report as report_mod

NAV = [(p.pid, f"{p.num}  {p.title}") for p in schema.ALL_PAGES] + [
    ("p7", "7  运行监控"), ("p8", "8  结果与报告")]


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ITIM-2 分子模拟配置台")
        self.resize(1280, 860)

        root = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self.current_cfg_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
        # 启动时必须载入已有的 config.yaml。
        # 否则界面会显示"出厂默认值"，而点「开始运行」又会把当前界面值写回 config.yaml，
        # 结果是：只是打开界面点一下运行，就把之前确认好的参数静默覆盖掉了。
        self._boot_loaded = None
        try:
            if os.path.exists(self.current_cfg_path):
                self.cfg = config_io.load(self.current_cfg_path)
                self._boot_loaded = self.current_cfg_path
            else:
                self.cfg = schema.default_config()
        except Exception:
            self.cfg = schema.default_config()
        self.cfg["project.workdir"] = root
        self.proc = None
        self.timer = None
        self._logpos = {}

        self._menubar()

        root_w = QtWidgets.QWidget(); root_w.setObjectName("Root")
        v = QtWidgets.QVBoxLayout(root_w)
        v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        v.addWidget(self._toolbar())

        body_w = QtWidgets.QWidget()
        body = QtWidgets.QHBoxLayout(body_w); body.setContentsMargins(0, 0, 0, 0); body.setSpacing(0)
        self.nav = QtWidgets.QListWidget(); self.nav.setObjectName("Nav")
        self.nav.setFixedWidth(190)
        for _pid, label in NAV:
            self.nav.addItem(label)
        self.nav.currentRowChanged.connect(self._switch)
        body.addWidget(self.nav)

        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right); rv.setContentsMargins(0, 0, 0, 0); rv.setSpacing(0)
        self.stack = QtWidgets.QStackedWidget()
        self.pages = build_pages(self.cfg)
        for pid, _ in NAV[:len(schema.ALL_PAGES)]:
            self.stack.addWidget(self._scroll(self.pages[pid]))
        self.monitor = MonitorPage(); self.stack.addWidget(self.monitor)
        self.result = ResultPage(); self.stack.addWidget(self._scroll(self.result))
        rv.addWidget(self.stack, 1)

        # 校验面板
        vp = QtWidgets.QWidget(); vv = QtWidgets.QVBoxLayout(vp)
        vv.setContentsMargins(16, 4, 16, 8)
        lab = QtWidgets.QLabel("参数校验"); lab.setObjectName("CardTitle")
        vv.addWidget(lab)
        from .widgets import ValidationPanel
        self.val = ValidationPanel(); vv.addWidget(self.val)
        rv.addWidget(vp)
        body.addWidget(right, 1)
        v.addWidget(body_w, 1)
        self.setCentralWidget(root_w)

        # 信号
        self.monitor.start_clicked.connect(self.start_run)
        self.monitor.stop_clicked.connect(self.stop_run)
        self.monitor.pause_clicked.connect(self.pause_run)
        self.result.export_report.connect(self.export_report)
        self.result.export_fig.connect(self.export_fig)
        self.result.export_csv.connect(self.export_csv)
        self.result.run_analysis.connect(self.run_analysis)
        self.result.refresh_clicked.connect(self._refresh_results)
        self.monitor.build_clicked.connect(self.rebuild_system)
        self.monitor.qc_clicked.connect(self.quality_check)

        self._refresh_validation()
        self.monitor.append_log("[就绪] 参数已载入，可点击右上角「校验参数」或「开始运行」。")
        if self._boot_loaded:
            n_cond = len(self.cfg.get("pressure_conditions", []) or [])
            n_rep = int(self.cfg.get("run.replicas", 1) or 1)
            self.monitor.append_log(
                f"[配置] 已载入 {self._boot_loaded}："
                f"压强条件 {n_cond} 组 × 重复 {n_rep} 条 = {n_cond * n_rep} 条轨迹，"
                f"每条 {self.cfg.get('prod.time')} ns")
        self._restore_running_state()
        self._refresh_results()

    # ---------------------------------------------------------- 预设动作
    def _preset_actions(self, parent):
        """构造「套用预设」的三个动作（工具栏下拉菜单与菜单栏共用）。"""
        acts = []
        for i, (pname, pdata) in enumerate(schema.PRESETS.items(), start=1):
            act = QtWidgets.QAction(pname, parent)
            act.setToolTip(pdata.get("desc", ""))
            act.setStatusTip(pdata.get("desc", ""))
            # macOS 上 Qt 的 Ctrl 即 Command；菜单里会显示成 ⌘1 / ⌘2 / ⌘3
            act.setShortcut(QtGui.QKeySequence(f"Ctrl+{i}"))
            act.triggered.connect(lambda _c=False, n=pname: self.apply_preset(n))
            acts.append(act)
        return acts

    def _menubar(self):
        """菜单栏：预设也能从这里套用（快捷键 ⌘1 / ⌘2 / ⌘3）。"""
        mb = self.menuBar()
        m = mb.addMenu("预设")
        for act in self._preset_actions(m):
            m.addAction(act)
        m2 = mb.addMenu("运行")
        for text, slot, key in [
            ("开始运行", self.start_run, "Ctrl+R"),
            ("暂停 / 继续", self.pause_run, "Ctrl+P"),
            ("停止", self.stop_run, ""),
        ]:
            a = QtWidgets.QAction(text, m2)
            if key:
                a.setShortcut(QtGui.QKeySequence(key))
            a.triggered.connect(lambda _c=False, f=slot: f())
            m2.addAction(a)
        return mb

    # ---------------------------------------------------------- UI
    def _toolbar(self):
        bar = QtWidgets.QFrame(); bar.setObjectName("Toolbar")
        h = QtWidgets.QHBoxLayout(bar); h.setContentsMargins(16, 10, 16, 10); h.setSpacing(9)
        t = QtWidgets.QLabel("ITIM-2 分子模拟配置台"); t.setObjectName("AppTitle")
        s = QtWidgets.QLabel(build_stamp.version_label()); s.setObjectName("AppSub")
        s.setToolTip("版本号 · 打包时间（时间来自 08_gui/BUILD_INFO.json）")
        h.addWidget(t); h.addWidget(s); h.addStretch(1)
        # 预设模板：一键套用整套参数（设计文档承诺的功能，这里真正落地）
        self.preset_btn = QtWidgets.QToolButton()
        self.preset_btn.setObjectName("Preset")
        self.preset_btn.setText("套用预设 ▾")
        self.preset_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.preset_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self.preset_btn.setCursor(QtCore.Qt.PointingHandCursor)
        pmenu = QtWidgets.QMenu(self.preset_btn)
        for act in self._preset_actions(pmenu):
            pmenu.addAction(act)
        self.preset_btn.setMenu(pmenu)
        self.preset_btn.setToolTip("一键套用整套参数（也可以从菜单栏「预设」，或按 ⌘1 / ⌘2 / ⌘3）")
        h.addWidget(self.preset_btn)

        for text, slot, name in [
            ("导入配置", self.import_cfg, ""),
            ("导出 config.yaml", self.export_cfg, ""),
            ("校验参数", self._refresh_validation, ""),
            ("重建体系", self.rebuild_system, ""),
            ("▶ 开始运行", self.start_run, "Primary")]:
            b = QtWidgets.QPushButton(text)
            if name: b.setObjectName(name)
            b.clicked.connect(slot)
            h.addWidget(b)
        return bar

    # ---------------------------------------------------------- 预设模板
    def apply_preset(self, name):
        """套用预设：改参数 + 换压强条件表，然后重建界面并刷新校验。"""
        preset = schema.PRESETS.get(name)
        if not preset:
            return
        if QtWidgets.QMessageBox.question(
                self, f"套用预设「{name}」",
                (preset.get("desc", "") + "\n\n这会覆盖当前的参数与压强条件表，"
                 "但不会改动已经写好的 config.yaml，直到你点「开始运行」。\n\n确定套用吗？"),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        ) != QtWidgets.QMessageBox.Yes:
            return
        self.cfg.update(preset.get("overrides", {}))
        if preset.get("pressure_rows") is not None:
            self.cfg["pressure_conditions"] = [dict(r) for r in preset["pressure_rows"]]
        if preset.get("dist_rows") is not None:
            self.cfg["dist_pairs"] = [dict(r) for r in preset["dist_rows"]]
        self.pages = build_pages(self.cfg)
        for i, (pid, _lbl) in enumerate(NAV[:len(schema.ALL_PAGES)]):
            self.stack.removeWidget(self.stack.widget(i))
            self.stack.insertWidget(i, self._scroll(self.pages[pid]))
        self.nav.setCurrentRow(0)
        cfg = self._refresh_validation()
        self.monitor.append_log(
            f"[预设] 已套用「{name}」：{len(cfg.get('pressure_conditions', []))} 个压强条件 × "
            f"{cfg.get('run.replicas')} 重复，每条 {cfg.get('prod.time')} ns。"
            f"\n[预设] 点「开始运行」才会真正写进执行层。")

    def _scroll(self, w):
        sc = QtWidgets.QScrollArea(); sc.setWidgetResizable(True)
        inner = QtWidgets.QWidget()
        il = QtWidgets.QVBoxLayout(inner)
        il.setContentsMargins(22, 18, 22, 22)
        il.addWidget(w)
        sc.setWidget(inner)
        return sc

    def _switch(self, row):
        self.stack.setCurrentIndex(row)

    # ---------------------------------------------------------- 配置收集
    def collect(self):
        cfg = {}
        for pid, page in self.pages.items():
            try:
                page.collect(cfg)
            except Exception:
                pass
        cfg.setdefault("pressure_conditions", self.cfg.get("pressure_conditions", []))
        cfg.setdefault("dist_pairs", self.cfg.get("dist_pairs", []))
        # 净电荷由序列现算并回填到只读框——界面上写着「自动计算」，就得真的是自动的
        try:
            q = config_io.net_charge(cfg.get("seq.sequence"),
                                     config_io.TERMINI_MAP.get(cfg.get("ff.termini"), "charged"))
            cfg["seq.net_charge"] = q
            self._sync_net_charge(q)
        except Exception:
            pass
        return cfg

    def _sync_net_charge(self, value):
        """把算出来的净电荷写回第 1 页那个只读输入框。"""
        page = self.pages.get("p1")
        if not page:
            return
        txt = str(int(value))
        for r in getattr(page, "rows", []):
            w = getattr(r, "w", None)
            if w is None or not hasattr(w, "text"):
                continue
            try:
                if r.key() == "seq.net_charge" and w.text() != txt:
                    w.setText(txt)
                    return
            except Exception:
                continue

    def _refresh_validation(self):
        cfg = self.collect()
        self.cfg = cfg
        res = config_io.validate(cfg)
        self.val.show_results(res)
        n_err = sum(1 for lv, _, _ in res if lv == "error")
        n_warn = sum(1 for lv, _, _ in res if lv == "warn")
        self.monitor.append_log(f"[校验] 错误 {n_err} 项，警告 {n_warn} 项")
        # 更新结果页列名
        names = [str(r.get("tag", f"条件{i+1}")) for i, r in enumerate(cfg.get("pressure_conditions", []))]
        self.result.set_conditions(names)
        self._populate_tasks(cfg)
        return cfg

    def _populate_tasks(self, cfg):
        rows = []
        reps = int(cfg.get("run.replicas", 1) or 1)
        conds = cfg.get("pressure_conditions", []) or []
        for cond in conds:
            for rep in range(1, reps + 1):
                rows.append({"cond": f"{cond.get('tag','')} ({cond.get('ref_p','')} bar)",
                             "rep": f"#{rep}", "status": "待运行",
                             "progress": "—", "speed": "—", "eta": "—"})
        self.task_rows = rows
        self.monitor.set_tasks(rows)

    # ---------------------------------------------------------- 导入导出
    def import_cfg(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "导入配置", "", "YAML (*.yaml *.yml)")
        if not p: return
        try:
            self.cfg = config_io.load(p)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导入失败", str(e)); return
        # 迁移友好：在别人机器上导出的配置，工作目录在本机多半不存在，
        # 直接自动改回本机项目根目录，免得跑到一半才发现路径错了。
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        wd = str(self.cfg.get("project.workdir") or "").strip()
        if not os.path.isdir(wd):
            self.cfg["project.workdir"] = root
            self.monitor.append_log(
                f"[配置] 原工作目录在本机不存在：{wd or '(空)'}\n"
                f"[配置] 已自动改为本机项目根目录：{root}")
        # 重建页面
        self._rebuild_pages()
        self.monitor.append_log(f"[配置] 已导入 {p}")

    def export_cfg(self):
        cfg = self._refresh_validation()
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "导出配置", self.current_cfg_path,
                                                     "YAML (*.yaml)")
        if not p: return
        config_io.save(cfg, p)
        self.current_cfg_path = p
        self.monitor.append_log(f"[配置] 已导出 {p}")

    def _rebuild_pages(self):
        while self.stack.count():
            w = self.stack.widget(0); self.stack.removeWidget(w)
        self.pages = build_pages(self.cfg)
        for pid, _ in NAV[:len(schema.ALL_PAGES)]:
            self.stack.addWidget(self._scroll(self.pages[pid]))
        self.stack.addWidget(self.monitor)
        self.stack.addWidget(self._scroll(self.result))

    # ---------------------------------------------------------- 运行
    def _md_root(self):
        return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    def _build_task_rows(self):
        """按 run_meta.json 重建监控页任务表（rep 外层、条件内层，与 status 输出一致）"""
        meta = md_bridge.read_meta()
        rows = []
        if meta:
            for rep in range(1, int(meta.get("replicas", 1)) + 1):
                for c in meta.get("conditions", []):
                    rows.append({"cond": f"{c.get('label') or c.get('slug')} ({c.get('ref_p')} bar)",
                                 "rep": f"#{rep}", "status": "待运行",
                                 "progress": "—", "speed": "—", "eta": "—"})
        self.task_rows = rows
        self.monitor.set_tasks(rows)

    def _restore_running_state(self):
        """界面打开时，如果后台已有任务在跑，自动接上监控。"""
        try:
            self._poll()
        except Exception:
            return
        st = md_bridge.status() or {}
        if st.get("engine") in ("running", "paused"):
            self.monitor.btn_run.setEnabled(False)
            self.monitor.btn_pause.setEnabled(True)
            self.monitor.btn_stop.setEnabled(True)
            self.monitor.btn_pause.setText("\u25b6 继续" if st.get("engine") == "paused" else "\u23f8 暂停")
            self.monitor.append_log("[恢复] 检测到后台已有任务在运行，已接上监控")
            if self.timer is None:
                self.timer = QtCore.QTimer(self)
                self.timer.timeout.connect(self._poll)
            self.timer.start(5000)
        elif st.get("summary", {}).get("n_done", 0) > 0:
            self.monitor.append_log("[提示] 检测到已有历史轨迹，点「开始运行」可继续未完成的部分")

    def start_run(self):
        cfg = self._refresh_validation()
        errs = [m for lv, _, m in config_io.validate(cfg) if lv == "error"]
        if errs:
            QtWidgets.QMessageBox.warning(self, "参数有误",
                "存在下列错误，无法开始运行：\n\n" + "\n".join("• " + e for e in errs[:8]))
            return

        path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
        config_io.save(cfg, path)
        self.current_cfg_path = path
        self.nav.setCurrentRow(len(schema.ALL_PAGES) + 0)

        self.monitor.log.clear()
        self.monitor.append_log(f"[配置] 已保存 {path}")

        ok, msg = md_bridge.sync_config(path)
        for ln in (msg or "").splitlines():
            self.monitor.append_log("[参数] " + ln)
        # 注意：ok 是"返回码"整数，0 表示成功。
        # 写成 if not ok: 会把成功（0）当成失败，导致「开始运行」永远弹
        # "参数同步失败" 而根本不启动计算。
        if ok != 0:
            QtWidgets.QMessageBox.critical(self, "参数同步失败", msg or "未知错误")
            return

        self._build_task_rows()
        code, out = md_bridge.start()
        for ln in (out or "").splitlines():
            self.monitor.append_log("[调度] " + ln)
        if code != 0:
            QtWidgets.QMessageBox.warning(self, "无法启动", out or "启动失败")
            return

        self.monitor.btn_run.setEnabled(False)
        self.monitor.btn_pause.setEnabled(True)
        self.monitor.btn_pause.setText("\u23f8 暂停")
        self.monitor.btn_stop.setEnabled(True)
        self.monitor.lbl_status.setText("运行中…")
        self._logpos = {}
        if self.timer is None:
            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self._poll)
        self.timer.start(5000)
        self._poll()

    def pause_run(self):
        st = md_bridge.status() or {}
        if st.get("engine") == "paused":
            md_bridge.resume()
            self.monitor.btn_pause.setText("\u23f8 暂停")
            self.monitor.append_log("[继续] 已恢复计算")
        else:
            md_bridge.pause()
            self.monitor.btn_pause.setText("\u25b6 继续")
            self.monitor.append_log("[暂停] 进程已冻结，CPU 占用归零，内存保留")
        self._poll()

    def stop_run(self):
        if self.timer:
            self.timer.stop()
        code, out = md_bridge.stop()
        for ln in (out or "").splitlines():
            self.monitor.append_log("[停止] " + ln)
        self.monitor.append_log("[停止] 已写下检查点；下次点「开始运行」会从断点续跑")
        self.monitor.btn_run.setEnabled(True)
        self.monitor.btn_pause.setEnabled(False)
        self.monitor.btn_stop.setEnabled(False)
        self.monitor.lbl_status.setText("已停止")
        self._poll()

    _STATE_CN = {"not_started": "待运行", "equilibration": "预平衡", "pending": "待运行",
                 "running": "运行中", "paused": "已暂停", "done": "已完成",
                 "interrupted": "已中断（可续跑）"}

    def _poll(self):
        st = md_bridge.status()
        if not st:
            return
        tasks = st.get("tasks", [])
        if self.monitor.table.rowCount() != len(tasks):
            self._build_task_rows()

        eng = st.get("engine", "stopped")
        self.monitor.lbl_status.setText(
            {"running": "运行中…", "paused": "已暂停", "stopped": "已停止"}.get(eng, eng))
        self.monitor.lbl_dev.setText(self._device_line(st))
        self.monitor.lbl_dev.setToolTip(((st.get("gpu") or {}).get("detail") or ""))

        for i, t in enumerate(tasks):
            spd = f"{t['speed']:.1f} ns/d" if t.get("speed") else "—"
            self.monitor.update_task(
                i,
                cond=f"{t['label']} ({t['ref_p']} bar)",
                rep=f"#{t['rep']}",
                status=self._STATE_CN.get(t["state"], t["state"]),
                progress=f"{t['ns']:.2f} / {t['total_ns']:g} ns",
                speed=spd,
                eta=t.get("eta_text", "—"))

        s = st.get("summary", {})
        self.monitor.prog.setValue(int(s.get("pct", 0)))
        extra = f"   合计 {s['speed_sum_ns_day']} ns/d" if s.get("speed_sum_ns_day") else ""
        self.monitor.lbl_prog_val.setText(
            f"{s.get('total_ns_done', 0):.1f}/{s.get('total_ns_all', 0):g} ns "
            f"({s.get('pct', 0):.1f}%){extra}")
        self.monitor.lbl_time.setText(self._time_line(st))

        self._tail_logs(st)

        # 后台引擎还在跑，就别停轮询器：任务表可能因为"延长时长"而从完成态
        # 退回进行中（.done 里的步数小于新目标），停了表就再也刷新不了了。
        if eng == "running" and self.timer is not None and not self.timer.isActive():
            self.timer.start(5000)

        all_done = bool(s.get("n_total")) and s.get("n_done", 0) >= s["n_total"]
        if all_done and eng == "running":
            # 表说"都完成了"但引擎仍在跑：通常是调长时长后的延长任务刚起，
            # 日志还没刷出新步数。继续轮询，不在这里下"完成"的结论。
            if not getattr(self, "_extend_noted", False):
                self._extend_noted = True
                self.monitor.append_log("[进行中] 检测到后台仍在计算（可能是时长调长后的延长任务），"
                                        "等新进度刷出来再更新")
        elif all_done:
            self._extend_noted = False
            if self.timer:
                self.timer.stop()
            self.monitor.append_log("[完成] 全部轨迹已跑完，可以到「结果与报告」页生成报告")
            self.monitor.btn_run.setEnabled(True)
            self.monitor.btn_pause.setEnabled(False)
            self.monitor.btn_stop.setEnabled(False)
            self.monitor.lbl_status.setText("已完成")

    @staticmethod
    def _device_line(st):
        """监控页那一行「设备: …」：CPU / GPU 型号 + 利用率 + 显存。"""
        g = st.get("gpu") or {}
        if not (g.get("available") or g.get("gmx")):
            return "设备: 未检测"
        if not g.get("available"):
            return "设备: CPU（不用 GPU）"
        txt = f"设备: GPU {g.get('device', '')}".strip()
        u = g.get("usage")
        if u:
            txt += (f" · 利用率 {u['util_pct']:.0f}%"
                    f" · 显存 {u['mem_used_mb'] / 1024:.1f}/{u['mem_total_mb'] / 1024:.1f} GB")
        return txt

    @staticmethod
    def _human_dur(sec):
        """把秒数说成人话（与 tools/mdstatus.py 的 human_dur 保持同一口径）"""
        sec = int(round(float(sec)))
        if sec < 0:
            sec = 0
        d, rem = divmod(sec, 86400)
        h, rem = divmod(rem, 3600)
        m = rem // 60
        if d:
            return f"{d} 天 {h} 小时"
        if h:
            return f"{h} 小时 {m} 分"
        if m:
            return f"{m} 分"
        return f"{sec} 秒"

    def _time_line(self, st):
        """「已运行 / 预计剩余」那一行的文案"""
        s = st.get("summary", {}) or {}
        eng = st.get("engine", "stopped")
        total, done = int(s.get("n_total") or 0), int(s.get("n_done") or 0)
        complete = total > 0 and done >= total
        bits = []
        if complete:
            bits.append("✅ 全部完成")
        elif eng == "paused":
            bits.append("⏸ 已暂停")
        elif eng == "stopped" and (s.get("total_ns_done") or 0) > 0:
            bits.append("⏹ 已停止")

        if (s.get("elapsed_s") or 0) > 0:
            bits.append(f"已运行 {s.get('elapsed_text', '—')}")
            if (s.get("paused_s") or 0) >= 60:
                bits.append(f"其中暂停 {self._human_dur(s['paused_s'])}")
        elif eng == "running":
            bits.append("已运行 刚开始")

        if not complete:
            if s.get("remain_text", "—") != "—":
                bits.append(f"预计剩余 {s['remain_text']}")
                if eng == "running" and s.get("eta_text", "—") != "—":
                    bits.append(f"预计 {s['eta_text']} 完成")
            elif eng == "running":
                bits.append("预计剩余 正在测速…")
        return " · ".join(bits)

    def _tail_logs(self, st):
        """把每条轨迹新增的日志行推到监控页"""
        md = os.path.join(self._md_root(), "04_md")
        for t in st.get("tasks", []):
            key = f"{t['rep']}:{t['slug']}"
            # 新布局在 04_md/rep<N>/<slug>/prod.log；mdstatus 的 JSON 里带 prefix。
            # 旧布局（rep<N>/prod_<slug>.log）用 prefix 兜底时也自然兼容。
            base = t.get("prefix") or os.path.join(
                md, f"rep{t['rep']}", f"prod_{t['slug']}")
            p = base + ".log"
            if not os.path.exists(p):
                continue
            pos = self._logpos.get(key, 0)
            try:
                size = os.path.getsize(p)
                if size < pos:
                    pos = 0
                if size == pos:
                    continue
                with open(p, errors="replace") as f:
                    f.seek(pos)
                    chunk = f.read()
                self._logpos[key] = size
            except OSError:
                continue
            for ln in chunk.splitlines():
                if ln.strip():
                    self.monitor.append_log(f"[rep{t['rep']}/{t['slug']}] {ln}")

    # ---------------------------------------------------------- 分析 / 导出
    def _refresh_results(self):
        """把 05_analysis / 06_figures / 07_report 里已有的结果刷到第 8 页。"""
        d = exporters.data_dir()
        tags = exporters.analysis_tags()
        self.result.set_conditions(tags or [])
        self.result.charts.refresh(d, tags)

        # 关键数字总览
        try:
            rows = results.summary_rows(tags)
        except Exception:
            rows = []
        brief = (f"已分析 {len(tags)} 条轨迹：{'、'.join(tags)}　（数据目录 05_analysis/data）"
                 if tags else "")
        self.result.set_overview(rows, brief)

        # 交付物清单 + 报告预览
        try:
            files = results.deliverables()
        except Exception:
            files = []
        self.result.set_deliverables(files)
        try:
            self.result.set_reports(results.reports())
        except Exception:
            pass

        if not tags:
            self.result.set_data_state(
                "尚未运行分析 —— 点下面「▶ 运行分析（轨迹 → 数据）」从轨迹算出数据。")
            return
        self.result.set_data_state(
            f"已分析 {len(tags)} 条轨迹：{'、'.join(tags)}　"
            f"（数据目录 05_analysis/data）")
        try:
            import pandas as pd
        except Exception:
            return
        for c, tag in enumerate(tags):
            f = os.path.join(d, f"{tag}_dssp_summary.csv")
            try:
                row = pd.read_csv(f).iloc[0].to_dict()
            except Exception:
                continue
            self.result.set_ss(c, [float(row.get(k, 0.0) or 0.0)
                                   for k in ("H", "G", "I", "E", "B", "T", "S", "C")])

    def run_analysis(self):
        """后台跑 tools/mdanalysis.py，输出实时回显到监控页日志。"""
        if self._busy():
            QtWidgets.QMessageBox.information(self, "分析进行中",
                                              "上一轮分析还没结束，请稍候。")
            return
        if not exporters.has_production():
            r = QtWidgets.QMessageBox.question(
                self, "还没有生产轨迹",
                "生产模拟还没开始，04_md 下没有可分析的轨迹。\n\n"
                "现在只有平衡阶段（NVT/NPT）的轨迹，可以先用它跑一遍完整流程做演示"
                "（去水 → RMSD/RMSF/Rg/SASA/距离/DSSP → 出图 → 报告），"
                "确认链路没问题。\n\n要现在跑这个演示吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if r != QtWidgets.QMessageBox.Yes:
                self.monitor.append_log(
                    "[分析] 已取消：等生产模拟跑完后再来分析。")
                return
            cmd = exporters.demo_command()
            self.nav.setCurrentRow(len(schema.ALL_PAGES))
            self.monitor.append_log("[分析] （演示模式：使用平衡阶段轨迹）")
            self.monitor.append_log("[分析] " + " ".join(cmd))
            self._start_analysis_process(cmd)
            return
        force = False
        if exporters.analysis_tags():
            r = QtWidgets.QMessageBox.question(
                self, "已有分析数据",
                "检测到 05_analysis/data 里已有分析结果。\n\n"
                "「是」＝ 全部重新计算（覆盖旧结果）\n"
                "「否」＝ 只补算还缺的轨迹",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            force = (r == QtWidgets.QMessageBox.Yes)
        cmd = exporters.analysis_command(force=force)
        self.nav.setCurrentRow(len(schema.ALL_PAGES))       # 跳到运行监控页看日志
        self.monitor.append_log("[分析] " + " ".join(cmd))
        self._start_analysis_process(cmd)

    def _start_analysis_process(self, cmd):
        self.monitor.append_log("[分析] 开始（去水 → RMSD/RMSF/Rg/SASA/距离/DSSP）…")
        # on_done 传 None，表示"用 _analysis_done 自带的完成处理"。
        # 千万不要传 self._analysis_done 自己 —— 那会变成自己调自己（曾经就这么崩过）。
        self._start_stream(cmd, "分析", None)

    # ---- 通用：后台跑命令并把输出实时打到监控页 ----
    def _start_stream(self, cmd, tag, on_done=None):
        self._ana_buf = ""
        self._ana_tag = tag
        self._ana_done_cb = on_done
        self._ana = QtCore.QProcess(self)
        self._ana.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        self._ana.readyReadStandardOutput.connect(self._read_analysis)
        self._ana.finished.connect(self._analysis_done)
        self._ana.errorOccurred.connect(
            lambda e: self.monitor.append_log(f"[{tag}] 进程错误：{e}"))
        self._ana.start(cmd[0], cmd[1:])

    def _busy(self):
        return (getattr(self, "_ana", None) is not None
                and self._ana.state() != QtCore.QProcess.NotRunning)

    def rebuild_system(self):
        """按当前界面参数重建 03_system（幂等：参数没变直接跳过）。"""
        if self._busy():
            QtWidgets.QMessageBox.information(self, "有任务在跑", "先等当前任务结束。")
            return
        cfg = self._refresh_validation()
        if self._boot_loaded is not None:
            config_io.save(cfg, self.current_cfg_path)
            md_bridge.sync_config(self.current_cfg_path)
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("重建体系")
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setText("按当前界面参数重建分子体系？")
        box.setInformativeText(
            "会依次执行：建模 → 拓扑 → 加盒 → 溶剂化 → 加离子 → 能量最小化。\n\n"
            "「强制重建」＝ 先归档已有的 04_md/rep* 轨迹，从头重来。\n"
            "「按需重建」＝ 参数没变就直接跳过，参数变了才重建（推荐）。")
        btn_force = box.addButton("强制重建", QtWidgets.QMessageBox.YesRole)
        btn_auto = box.addButton("按需重建（推荐）", QtWidgets.QMessageBox.NoRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is not btn_force and clicked is not btn_auto:
            self.monitor.append_log("[体系] 已取消，未做任何改动。")
            return
        force = (clicked is btn_force)
        self.nav.setCurrentRow(len(schema.ALL_PAGES))
        cmd = exporters.build_system_command(force=force)
        self.monitor.append_log("[体系] " + " ".join(cmd))
        self._start_stream(cmd, "体系", self._generic_done)

    def quality_check(self):
        """平衡质量检查：读预平衡的能量文件，核对温度/密度/压强。"""
        self.monitor.append_log("[检查] 正在读取能量文件（gmx energy）…")
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res = exporters.run_qc()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if not res.get("ok") and res.get("error"):
            self.monitor.append_log("[检查] 失败：" + str(res["error"]))
            QtWidgets.QMessageBox.warning(self, "质量检查失败", str(res["error"]))
            return
        lines = []
        for c in res.get("checks", []):
            mark = "✓" if c["pass"] else "✗"
            self.monitor.append_log(
                f"[检查] {mark} {c['name']}: {c['value']:g} {c.get('unit','')}"
                f"（期望 {c['want']}；{c.get('note','')}）")
            lines.append(f"{mark} {c['name']}：{c['value']:g} {c.get('unit','')}\n"
                         f"    期望 {c['want']}\n    {c.get('note','')}")
        ok = res.get("ok")
        self.monitor.append_log("[检查] 结论：" + ("正常，可以继续" if ok else "有项目超出范围"))
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("平衡质量检查")
        box.setIcon(QtWidgets.QMessageBox.Information if ok
                    else QtWidgets.QMessageBox.Warning)
        box.setText("平衡正常 ✓" if ok else "有项目超出合理范围 ⚠")
        box.setInformativeText("\n\n".join(lines) or "（没有可判断的项目）")
        box.exec_()

    def _generic_done(self, code, _status=None):
        tag = getattr(self, "_ana_tag", "任务")
        if code == 0:
            self.monitor.append_log(f"[{tag}] 完成（退出码 0）")
        else:
            self.monitor.append_log(f"[{tag}] 结束，但有失败（退出码 {code}），请看上方日志")
        if tag == "体系":
            self._refresh_results()

    def _read_analysis(self):
        try:
            data = bytes(self._ana.readAllStandardOutput()).decode("utf-8", "replace")
        except Exception:
            return
        self._ana_buf += data
        while "\n" in self._ana_buf:
            ln, self._ana_buf = self._ana_buf.split("\n", 1)
            if ln.strip():
                self.monitor.append_log(f"[{getattr(self, '_ana_tag', '分析')}] " + ln.rstrip())

    def _analysis_done(self, code, _status=None):
        tag = getattr(self, "_ana_tag", "分析")
        if self._ana_buf.strip():
            self.monitor.append_log(f"[{tag}] " + self._ana_buf.strip())
        self._ana_buf = ""
        # 先取走并清空回调，回调里万一再触发一次 finished 也不会重复执行。
        # 判空只能用 None —— 不能写 `cb is not self._analysis_done`：
        # Python 的绑定方法每次访问都会新建对象，那个比较恒为真，守卫等于没有，
        # 结果就是回调调自己 → RecursionError → PyQt5 abort() → 整个界面凭空消失。
        cb, self._ana_done_cb = getattr(self, "_ana_done_cb", None), None
        if cb is not None:
            cb(code)
            return
        self._refresh_results()
        if code == 0:
            self.monitor.append_log("[分析] 完成，结果已写入 05_analysis/data")
            QtWidgets.QMessageBox.information(
                self, "分析完成", "结果已写入 05_analysis/data，第 8 页表格已更新。")
        else:
            self.monitor.append_log(f"[分析] 结束，但有失败（退出码 {code}），请看上方日志")

    def export_csv(self):
        if not exporters.analysis_tags():
            r = QtWidgets.QMessageBox.question(
                self, "还没有分析数据",
                "05_analysis/data 里还没有距离数据，导出会是空的。\n\n现在运行分析吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if r == QtWidgets.QMessageBox.Yes:
                self.run_analysis()
            return
        default = os.path.join(exporters.root(), "07_report",
                               f"ITIM2_距离时间序列_{time.strftime('%Y%m%d_%H%M')}.csv")
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出距离时间序列", default, "CSV (*.csv)")
        if not p:
            return
        try:
            path, n_tag, n_row = exporters.export_distances_csv(p)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导出失败", str(e))
            return
        self.monitor.append_log(f"[导出] {n_tag} 条轨迹 / {n_row} 行 -> {path}")
        QtWidgets.QMessageBox.information(
            self, "已导出", f"{n_tag} 条轨迹、共 {n_row} 行\n\n{path}")

    def export_fig(self):
        outdir = QtWidgets.QFileDialog.getExistingDirectory(
            self, "选择图片输出目录", exporters.figures_dir())
        if not outdir:
            return
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        done = []
        try:
            frames = exporters.prepare_frames(log=self.monitor.append_log)
            if not frames:
                raise RuntimeError("找不到可用的结构帧：既没有生产轨迹，也没有平衡结构。")
            for pdb in frames:
                tag = os.path.basename(pdb)[:-4] if pdb.endswith(".pdb") else os.path.basename(pdb)
                png = os.path.join(outdir, f"{tag}.png")
                self.monitor.append_log(f"[出图] {tag} ...")
                exporters.render_figure(pdb, png, log=self.monitor.append_log)
                done.append(png)
                self.monitor.append_log(f"[出图] 已生成 {png}")
        except Exception as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(self, "出图失败", str(e))
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        QtWidgets.QMessageBox.information(
            self, "已出图", f"共 {len(done)} 张：\n\n" + "\n".join(done))

    # ---------------------------------------------------------- 报告
    def export_report(self):
        cfg = self._refresh_validation()
        eng0 = config_io.to_engine(cfg)
        proj = str(eng0["project"]["name"] or "ITIM2_MD").strip() or "ITIM2_MD"
        adir = os.path.join(cfg.get("project.workdir") or ".", "05_analysis", "data")
        out = os.path.join(cfg.get("project.workdir") or ".", "07_report",
                           f"{proj}_分析报告_{time.strftime('%Y%m%d_%H%M')}.md")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        eng = eng0
        summary = {
            "项目名称": proj,
            "序列": eng["seq"]["sequence"],
            "力场 / 水模型": f"{eng['forcefield']['ff']} / {eng['forcefield']['water']}",
            "盒子": f"{eng['box']['type']}，边界 {eng['box']['distance']} nm",
            "盐浓度": f"{eng['ions']['conc']} mol/L",
            "温度": f"{eng['equil']['temperature']} K",
            "预平衡": f"NVT {eng['equil']['nvt_time']} ps + NPT {eng['equil']['npt_time']} ps",
            "生产时长": f"{eng['prod']['time_ns']} ns × {len(eng['pressure_conditions'])} 条件 × {eng['run']['replicas']} 重复",
            "压强条件": "；".join(f"{c.get('tag')}={c.get('ref_p')} bar" for c in eng["pressure_conditions"]),
            "重复次数": eng["run"]["replicas"],
        }
        if not exporters.analysis_tags():
            r = QtWidgets.QMessageBox.question(
                self, "还没有分析数据",
                "报告里的表格会是空的（只含模拟参数与方法学说明）。\n\n"
                "建议先点「运行分析」。要现在运行吗？\n"
                "「否」＝ 仍然直接生成空表报告",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if r == QtWidgets.QMessageBox.Yes:
                self.run_analysis()
                return
        report_mod.build_report(adir, summary, out, title=f"{proj} · 分子动力学模拟分析报告")
        self.monitor.append_log(f"[报告] 已生成 {out}")
        QtWidgets.QMessageBox.information(self, "报告已生成", out)


def _log_gui_error(text):
    root = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         "..", ".."))
    d = os.path.join(root, "logs")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "gui_errors.log"), "a", encoding="utf-8") as f:
        f.write("\n===== %s =====\n%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))


def install_excepthook():
    """把槽函数里没接住的异常变成"看得见的报错"，而不是让整个界面凭空消失。

    PyQt5 的默认行为是：槽里抛出未捕获异常 → 打印 traceback → 调 qFatal() → abort。
    用户看到的只有系统弹的"「ITIM-2 分子模拟配置台」意外退出"，没有任何线索。
    实测：只要 sys.excepthook 被换成非默认实现，PyQt5 就不再 abort，所以这里
    既写日志又弹中文提示框（弹框延后到事件循环空闲时，避免在深递归的残余栈上开窗口）。
    """
    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            _log_gui_error(text)
        except Exception:
            pass

        def show():
            try:
                QtWidgets.QMessageBox.critical(
                    None, "界面内部错误（已拦下，程序没有退出）",
                    "刚才那一步出了个内部错误。程序**没有**退出，你可以接着用，\n"
                    "但这一步的结果可能不完整。\n\n"
                    "完整堆栈已写入  logs/gui_errors.log\n\n"
                    + text.strip()[-1200:])
            except Exception:
                pass

        try:
            QtCore.QTimer.singleShot(0, show)
        except Exception:
            pass

    sys.excepthook = hook


def app_icon_path():
    """找 app 图标。

    优先用 .app 包里的（双击启动走这条），其次用 build/icon 下生成的那份
    （直接跑 run_gui.sh 时用）。找不到就返回 None，界面照常工作。
    """
    gui_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands = [os.path.join(gui_dir, "build", "icon", "AppIcon.icns"),
             os.path.join(gui_dir, "build", "icon", "AppIcon_1024.png")]
    try:
        for name in sorted(os.listdir(gui_dir)):
            if name.endswith(".app"):
                cands.insert(0, os.path.join(gui_dir, name, "Contents",
                                             "Resources", "AppIcon.icns"))
    except OSError:
        pass
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def run():
    install_excepthook()
    app = QtWidgets.QApplication(sys.argv)
    app.setStyleSheet(QSS)
    app.setApplicationName("ITIM-2 分子模拟配置台")
    # macOS 上 QApplication 的图标就是 Dock 图标。
    # 不加这一句，从 .app 双击启动时活动程序坞会显示一个通用图标。
    _icon = app_icon_path()
    if _icon:
        app.setWindowIcon(QtGui.QIcon(_icon))
    w = MainWindow(); w.show()
    sys.exit(app.exec_())
