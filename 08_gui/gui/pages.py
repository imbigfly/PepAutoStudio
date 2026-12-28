# -*- coding: utf-8 -*-
"""界面页面：6 个参数页 + 运行监控 + 结果与报告（v1.2 视觉重构）

原则：
  · 一页只放一件事，参数按「分组卡片」排布，高级参数在同一张卡里折叠；
  · 页面之间靠左侧步骤导航切换，顶部只放全局动作；
  · 监控页与结果页用标签页分区，避免一条长页面从头滚到尾。
"""
import os
import sys

from .qt_compat import QtCore, QtGui, QtWidgets
from .qt_compat import Qt
from .theme import scaled_qss
from . import schema, results
from .config_io import estimate
from .widgets import (Card, ParamRow, AdvancedGroup, EditableTable,
                      PageHeader, StatTile, banner, ConditionKindsDialog)


class ParamPage(QtWidgets.QWidget):
    """通用参数页：按 schema 自动渲染卡片 + 参数行（含 ⓘ 提示）"""
    changed = QtCore.Signal()
    step_nav = QtCore.Signal(str)

    def __init__(self, page: schema.Page, values: dict, parent=None):
        super().__init__(parent)
        self.page = page
        self.rows = []

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        self.header = PageHeader(page.num, page.title, page.hint)
        outer.addWidget(self.header)

        for g in page.groups:
            basic = [f for f in g.fields if not f.advanced]
            adv = [f for f in g.fields if f.advanced]
            c = Card(g.title, g.note)
            first = True
            for f in basic:
                if not first:
                    c.add_sep()
                first = False
                r = ParamRow(f, values.get(f.key))
                r.editor.changed.connect(self.changed)
                self.rows.append(r)
                c.add(r)
            if adv:
                if not first:
                    c.add_sep()
                ag = AdvancedGroup(adv, values)
                c.add(ag)
                for r in ag.rows:
                    r.editor.changed.connect(self.changed)
                self.rows.append(ag)
            outer.addWidget(c)

        outer.addStretch(1)

        # 底部步骤导航：让「下一步做什么」一眼可见（只是切页，不改任何参数）
        idx = [x.pid for x in schema.ALL_PAGES].index(page.pid)
        foot = QtWidgets.QHBoxLayout()
        foot.setSpacing(8)
        cnt = QtWidgets.QLabel(f"第 {page.num} 步 · 共 {len(schema.ALL_PAGES) + 2} 步")
        cnt.setObjectName("GroupNote")
        foot.addWidget(cnt)
        foot.addStretch(1)
        if idx > 0:
            prev = schema.ALL_PAGES[idx - 1]
            b = QtWidgets.QPushButton(f"←  上一步：{prev.title}")
            b.clicked.connect(lambda _c=False, pid=prev.pid: self.step_nav.emit(pid))
            foot.addWidget(b)
        if idx < len(schema.ALL_PAGES) - 1:
            nxt = schema.ALL_PAGES[idx + 1]
            b = QtWidgets.QPushButton(f"下一步：{nxt.title}  →")
            b.setObjectName("Primary")
            b.clicked.connect(lambda _c=False, pid=nxt.pid: self.step_nav.emit(pid))
            foot.addWidget(b)
        else:
            b = QtWidgets.QPushButton("下一步：运行监控  →")
            b.setObjectName("Primary")
            b.clicked.connect(lambda _c=False: self.step_nav.emit("p7"))
            foot.addWidget(b)
        outer.addLayout(foot)

    def collect(self, into: dict):
        for r in self.rows:
            if isinstance(r, AdvancedGroup):
                for x in r.rows:
                    into[x.key()] = x.value()
            else:
                into[r.key()] = r.value()
        return into


class ProductionPage(ParamPage):
    """生产模拟页：额外的「压强条件表」与「任务量预估」"""

    env_check_clicked = QtCore.Signal()
    env_install_clicked = QtCore.Signal()

    def __init__(self, page, values, cfg, parent=None):
        self.cfg = cfg
        super().__init__(page, values, parent)
        lay = self.layout()

        # ---- 压强条件（本页核心，放在最前面） ----
        card = Card("压强 / 力学条件", "每一行 = 一条独立轨迹；类型决定读哪几列")
        card.add(banner(
            "<b>三种条件不能混用。</b>静水压（各向同性）复刻原方案 1.0 / 1.16 bar；"
            "单轴应力（semiisotropic）是固定实验室轴的方向性压缩；"
            "恒力（pull）是机械拉伸，不是“垂直生理压力”。<br>"
            "1.0 vs 1.16 bar 的合力只有约 0.008–0.03 pN，比热噪声小 100–500 倍，"
            "100 ns 内大概率不可分辨——它是<b>阴性对照</b>，不要强行解释差异。"))
        card.v.addSpacing(10)
        self.pressure_table = EditableTable(
            schema.PRESSURE_COLUMNS, cfg.get("pressure_conditions"),
            enable_map={
                "hydrostatic": ["tag", "ref_p", "duration_ns", "note"],
                "semiisotropic": ["tag", "p_xy", "p_z", "duration_ns", "note"],
                "constant_force": ["tag", "force_pN", "geometry", "axis",
                                   "duration_ns", "note"],
            })
        self.pressure_table.add_header_info(
            "kind", "点击查看静水压、单轴应力和恒力拉伸的区别")
        self.pressure_table.header_clicked.connect(self._show_condition_kinds)
        self.pressure_table.changed.connect(self.pressure_table.sync_enabled)
        self.pressure_table.changed.connect(self._refresh_estimate)
        self.btn_force_preset = QtWidgets.QPushButton("力扫描试点（4 档）")
        self.btn_force_preset.setToolTip(
            "0 / 200 / 600 / 1200 pN，只用于确定合理力区间；会替换当前条件表")
        self.btn_force_preset.clicked.connect(self._load_force_preset)
        self.btn_force_formal = QtWidgets.QPushButton("力扫描正式（×10）")
        self.btn_force_formal.setToolTip(
            "同一组力档，改为 10 条独立重复；200–1200 pN 是机械加速实验，不是生理压力")
        self.btn_force_formal.clicked.connect(self._load_force_formal)
        self.pressure_table.hint.setText(
            "点表头「类型 ⓘ」查看三种条件说明；灰色列是当前类型用不到的列，程序只读取对应列")
        self.pressure_table.add_tool(self.btn_force_preset)
        self.pressure_table.add_tool(self.btn_force_formal)
        card.add(self.pressure_table)
        lay.insertWidget(1, card)

        # ---- 任务量与工期 ----
        est = Card("任务量与工期预估", "按当前条件表实时计算，改一行就重算")
        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(10)
        self.tile_runs = StatTile("轨迹总数", "—", "条件 × 重复")
        self.tile_ns = StatTile("总模拟时长", "—", "所有轨迹相加")
        self.tile_days = StatTile("预计总机时", "—", "按本机实测速度")
        self.tile_size = StatTile("预计占用空间", "—", "按 5 ps 保存间隔")
        for t in (self.tile_runs, self.tile_ns, self.tile_days, self.tile_size):
            tiles.addWidget(t, 1)
        # 重复次数变化会直接改变“条件 × 重复”的轨迹总数和总时长。
        for r in self.rows:
            if not isinstance(r, AdvancedGroup) and r.key() == "run.replicas":
                r.editor.changed.connect(self._refresh_estimate)
                break
        est.v.addLayout(tiles)
        est.v.addSpacing(10)
        self.est_label = QtWidgets.QLabel()
        self.est_label.setObjectName("GroupNote")
        self.est_label.setWordWrap(True)
        est.add(self.est_label)
        lay.insertWidget(lay.count() - 1, est)
        self._refresh_estimate()

        # ---- REMD 运行环境（本机 / WSL2） ----
        env = Card("REMD 运行环境", "本机普通任务 / WSL2 虚拟环境 REMD；开始前会再次自检")
        self.env_status = QtWidgets.QLabel(
            "未检测：点「检测环境」确认本机或 WSL2 里的 GROMACS / MPI 是否就绪。")
        self.env_status.setObjectName("GroupNote")
        self.env_status.setWordWrap(True)
        env.add(self.env_status)
        env.v.addSpacing(8)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.btn_env_check = QtWidgets.QPushButton("检测环境")
        self.btn_env_check.setToolTip(
            "检测当前执行环境：Python 依赖、GROMACS 版本、外部 MPI、CUDA、工作区可写")
        self.btn_env_check.clicked.connect(lambda: self.env_check_clicked.emit())
        self.btn_env_install = QtWidgets.QPushButton("安装/修复 REMD 环境")
        self.btn_env_install.setToolTip(
            "在 WSL2 的 ~/.pepease/runtime 下安装 Python 分析环境与 MPI+CUDA 版 "
            "GROMACS；约 3–5 GB，需要联网，不改 Windows 原生环境")
        self.btn_env_install.clicked.connect(lambda: self.env_install_clicked.emit())
        if not sys.platform.startswith("win"):
            self.btn_env_install.setEnabled(False)
        row.addWidget(self.btn_env_check)
        row.addWidget(self.btn_env_install)
        row.addStretch(1)
        env.v.addLayout(row)
        lay.insertWidget(lay.count() - 1, env)
        # 参数一改，上次检测结论就可能过期
        self.changed.connect(self._mark_env_stale)

    def _mark_env_stale(self):
        if hasattr(self, "env_status"):
            self.env_status.setText("配置已修改：请重新点「检测环境」。")

    def set_environment_status(self, text, ok=None):
        """由主窗口在检测/安装后更新状态文字。"""
        if not hasattr(self, "env_status"):
            return
        self.env_status.setText(text)
        self.env_status.setToolTip(text)
        if ok is True:
            self.env_status.setStyleSheet("color: #1b7f3a;")
        elif ok is False:
            self.env_status.setStyleSheet("color: #b3261e;")
        else:
            self.env_status.setStyleSheet("")

    def collect(self, into: dict):
        super().collect(into)
        into["pressure_conditions"] = self.pressure_table.rows()
        return into

    def _show_condition_kinds(self, key):
        if key == "kind":
            ConditionKindsDialog(self.window()).exec()

    def _load_force_preset(self):
        from conditions import force_scan_conditions
        rows = force_scan_conditions("pilot")
        self._apply_force_rows(rows)

    def _load_force_formal(self):
        from conditions import force_scan_conditions
        rows = force_scan_conditions("formal")
        self._apply_force_rows(rows)
        self._set_param("run.replicas", 10)
        self._refresh_estimate()

    def _apply_force_rows(self, rows):
        self.pressure_table.table.setRowCount(0)
        for r in rows:
            self.pressure_table.add_row(r, emit=False)
        self.pressure_table.changed.emit()
        self._refresh_estimate()

    def _set_param(self, key, value):
        for r in self.rows:
            if isinstance(r, AdvancedGroup):
                for x in r.rows:
                    if x.key() == key:
                        x.editor.set_value(value)
                        return True
            elif r.key() == key:
                r.editor.set_value(value)
                return True
        return False

    def _refresh_estimate(self):
        cfg = self.collect({})
        e = estimate(cfg)
        copies = int(e.get("copies") or 1)
        nremd = int(e.get("remd_replicas") or 1)
        runs_text = (f"{e['n_runs']} 条 × {copies} 链" if copies > 1
                     else f"{e['n_runs']} 条")
        detail = f"{e['n_conditions']} 条件 × {e['replicas']} 重复"
        if copies > 1:
            detail += f" × {copies} 链"
        if nremd > 1:
            detail += f" × {nremd} 温度副本"
        self.tile_runs.set_value(runs_text, detail)
        if nremd > 1:
            self.tile_ns.set_value(
                f"{e['total_ns']:.0f} ns",
                f"每副本；总采样 {e['remd_total_ns']:.0f} ns")
        else:
            self.tile_ns.set_value(f"{e['total_ns']:.0f} ns", "全部轨迹合计")
        self.tile_days.set_value(f"≈ {e['days']:.1f} 天",
                                 f"单条/单副本约 {e['speed_per_run']:.1f} ns/天")
        self.tile_size.set_value(f"≈ {e['est_gb']:.1f} GB", "轨迹文件")
        extra = []
        if copies > 1:
            extra.append(f"多拷贝按 {copies}^0.9 折算速度；等效浓度在体系构建后显示")
        if nremd > 1:
            extra.append(f"REMD {nremd} 个温度副本已计入机时")
        if e.get("box_edge_nm"):
            extra.append(f"目标浓度盒边长约 {e['box_edge_nm']:.1f} nm")
        self.est_label.setText(
            f"说明：机时按单条 {e['speed_per_run']:.1f} ns/天估算（本机 CPU 实测口径），"
            f"GPU 会明显更快；实际以运行监控页的实测速度为准。"
            + ("　" + "；".join(extra) if extra else ""))


class AnalysisPage(ParamPage):
    """分析页：额外的「原子对距离表」"""

    def __init__(self, page, values, cfg, parent=None):
        super().__init__(page, values, parent)
        lay = self.layout()
        card = Card("关注的原子对距离", "对应交付物 ③⑤ — 这些距离随时间的分布")
        self.dist_table = EditableTable(schema.DIST_COLUMNS, cfg.get("dist_pairs"),
                                        stretch_last=False)
        card.add(self.dist_table)
        lay.insertWidget(1, card)

    def collect(self, into: dict):
        super().collect(into)
        into["dist_pairs"] = self.dist_table.rows()
        return into


# =====================================================================
# 第 7 页  运行监控
# =====================================================================
class MonitorPage(QtWidgets.QWidget):
    start_clicked = QtCore.Signal()
    stop_clicked = QtCore.Signal()
    pause_clicked = QtCore.Signal()
    qc_clicked = QtCore.Signal()
    build_clicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)

        self.header = PageHeader(
            7, "运行监控", "实时进度、预计剩余时间与日志；随时可以暂停、继续或停止。")
        v.addWidget(self.header)

        # ---- 操作条 ----
        bar = QtWidgets.QFrame()
        bl = QtWidgets.QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 2)
        # 间距 8→6：Qt6 的按钮最小宽度（QSS padding + 字体度量）比 Qt5 宽约 8px，
        # 5 个按钮挤在 1024×720@130% 时会横向溢出 8px；间距收紧 2px 视觉无感。
        bl.setSpacing(6)
        self.btn_run = QtWidgets.QPushButton("▶  开始运行")
        self.btn_run.setObjectName("Primary")
        self.btn_pause = QtWidgets.QPushButton("‖  暂停")
        self.btn_stop = QtWidgets.QPushButton("■  停止")
        self.btn_stop.setObjectName("Danger")
        self.btn_build = QtWidgets.QPushButton("重建任务")
        self.btn_build.setToolTip(
            "用当前参数重建体系：参数没变会自动跳过；体系参数变了会归档旧轨迹并从头计算。\n"
            "参数没变但想从零重跑，可在弹窗里勾选“强制从零重建”。")
        self.btn_qc = QtWidgets.QPushButton("平衡质量检查")
        self.btn_qc.setToolTip("用 gmx energy 读取预平衡的能量文件，核对温度/密度/压强")
        for b in (self.btn_run, self.btn_pause, self.btn_stop, self.btn_build, self.btn_qc):
            bl.addWidget(b)
        self.btn_run.clicked.connect(self.start_clicked)
        self.btn_pause.clicked.connect(self.pause_clicked)
        self.btn_stop.clicked.connect(self.stop_clicked)
        self.btn_build.clicked.connect(self.build_clicked)
        self.btn_qc.clicked.connect(self.qc_clicked)
        self.btn_pause.setEnabled(False); self.btn_stop.setEnabled(False)
        bl.addStretch(1)
        self.lbl_batch = QtWidgets.QLabel("批次：当前工作区")
        self.lbl_batch.setObjectName("GroupNote")
        # 字号放大/窗口偏窄时优先压缩本标签，保证一排按钮不把页面撑出横向滚动
        self.lbl_batch.setMinimumWidth(0)
        self.lbl_batch.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                     QtWidgets.QSizePolicy.Preferred)
        bl.addWidget(self.lbl_batch)
        v.addWidget(bar)

        # ---- 关键数字 ----
        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(10)
        self.tile_state = StatTile("运行状态", "空闲", "等待开始")
        self.lbl_status = self.tile_state.val
        self.tile_prog = StatTile("总进度", "0%", "0 / 0 ns")
        self.tile_time = StatTile("已运行 / 预计剩余", "—", "开始后自动估算")
        self.tile_dev = StatTile("计算设备", "未检测", "CPU / GPU")
        self.lbl_dev = self.tile_dev.val
        self.lbl_dev_sub = self.tile_dev.sub
        for t in (self.tile_state, self.tile_prog, self.tile_time, self.tile_dev):
            tiles.addWidget(t, 1)
        v.addLayout(tiles)

        # ---- 进度条 ----
        pw = QtWidgets.QHBoxLayout()
        pw.setSpacing(10)
        self.lbl_prog = QtWidgets.QLabel("总体进度")
        self.lbl_prog.setObjectName("GroupNote")
        self.prog = QtWidgets.QProgressBar()
        self.prog.setValue(0)
        self.lbl_prog_val = QtWidgets.QLabel("0 / 0 ns (0%)")
        self.lbl_prog_val.setObjectName("GroupNote")
        pw.addWidget(self.lbl_prog)
        pw.addWidget(self.prog, 1)
        pw.addWidget(self.lbl_prog_val)
        v.addLayout(pw)

        self.lbl_time = QtWidgets.QLabel("")
        self.lbl_time.setObjectName("BannerInfo")
        self.lbl_time.setWordWrap(True)
        v.addWidget(self.lbl_time)

        self.lbl_force = QtWidgets.QLabel("力扫描：—")
        self.lbl_force.setObjectName("GroupNote")
        self.lbl_force.setWordWrap(True)
        v.addWidget(self.lbl_force)

        # ---- 标签页：任务 / 日志 ----
        tabs = QtWidgets.QTabWidget()
        tabs.setDocumentMode(True)
        t1 = QtWidgets.QWidget()
        l1 = QtWidgets.QVBoxLayout(t1)
        l1.setContentsMargins(0, 10, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["条件", "类型", "重复", "状态", "进度", "速度", "预计剩余"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setHighlightSections(False)
        _th = self.table.horizontalHeader()
        _th.setStretchLastSection(False)
        for _i, _w in enumerate([240, 92, 62, 152, 180, 105, 120]):
            self.table.setColumnWidth(_i, _w)
        _th.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.setMinimumHeight(240)
        l1.addWidget(self.table)
        tabs.addTab(t1, "任务队列")

        t2 = QtWidgets.QWidget()
        l2 = QtWidgets.QVBoxLayout(t2)
        l2.setContentsMargins(0, 10, 0, 0)
        l2.setSpacing(8)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setObjectName("Log")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(240)
        l2.addWidget(self.log, 1)
        hb = QtWidgets.QHBoxLayout()
        self.btn_log_clear = QtWidgets.QPushButton("清空显示")
        self.btn_log_copy = QtWidgets.QPushButton("复制全部")
        self.btn_log_clear.clicked.connect(self.log.clear)
        self.btn_log_copy.clicked.connect(self._copy_log)
        hb.addWidget(self.btn_log_clear); hb.addWidget(self.btn_log_copy)
        hb.addStretch(1)
        note = QtWidgets.QLabel("日志只影响显示，不会删除磁盘上的记录")
        note.setObjectName("GroupNote")
        hb.addWidget(note)
        l2.addLayout(hb)
        tabs.addTab(t2, "运行日志")
        v.addWidget(tabs, 1)

    def _copy_log(self):
        QtWidgets.QApplication.clipboard().setText(self.log.toPlainText())

    def append_log(self, text):
        self.log.appendPlainText(text)
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def set_tasks(self, tasks):
        self.table.setRowCount(len(tasks))
        for r, t in enumerate(tasks):
            for c, key in enumerate(["cond", "kind", "rep", "status", "progress",
                                     "speed", "eta"]):
                it = QtWidgets.QTableWidgetItem(str(t.get(key, "")))
                self.table.setItem(r, c, it)
        self.table.horizontalHeader().setStretchLastSection(False)

    _STATE_COLOR = {"运行中": "#1d4ed8", "已完成": "#067647", "已暂停": "#b45309",
                    "已中断（可续跑）": "#b45309", "待运行": "#64748b",
                    "预平衡": "#1d4ed8"}

    def update_task(self, row, **kw):
        mapping = {"cond": 0, "kind": 1, "rep": 2, "status": 3,
                   "progress": 4, "speed": 5, "eta": 6}
        for k, val in kw.items():
            if k in mapping:
                it = self.table.item(row, mapping[k])
                if it is None:
                    it = QtWidgets.QTableWidgetItem("")
                    self.table.setItem(row, mapping[k], it)
                it.setText(str(val))
                if k == "status":
                    color = self._STATE_COLOR.get(str(val))
                    if color:
                        it.setForeground(QtGui.QColor(color))


# =====================================================================
# 第 8 页  结果与报告
# =====================================================================
class ResultPage(QtWidgets.QWidget):
    export_csv = QtCore.Signal()
    export_fig = QtCore.Signal()
    export_report = QtCore.Signal()
    export_excel = QtCore.Signal()
    export_md = QtCore.Signal()
    export_zip = QtCore.Signal()
    batch_changed = QtCore.Signal(str)
    archive_batch = QtCore.Signal()
    new_batch = QtCore.Signal()
    run_analysis = QtCore.Signal()
    refresh_clicked = QtCore.Signal()

    SS_ROWS = ["α-螺旋 (H)", "3(10)-螺旋 (G)", "π-螺旋 (I)", "β-折叠 (E)",
               "β-桥 (B)", "转角 (T)", "弯曲 (S)", "卷曲 (C)"]

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        head = PageHeader(
            8, "结果与报告", "所有数值表、曲线图和最终报告都在这里，可直接打开或导出。")
        v.addWidget(head)

        # ---- 第一行：实验批次 ----
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        lab = QtWidgets.QLabel("实验批次")
        lab.setObjectName("GroupNote")
        bar.addWidget(lab)
        self.batch_combo = QtWidgets.QComboBox()
        self.batch_combo.addItem("当前工作区", "")
        self.batch_combo.setMinimumWidth(220)
        self.batch_combo.currentIndexChanged.connect(
            lambda *_: self.batch_changed.emit(self.batch_combo.currentData() or ""))
        bar.addWidget(self.batch_combo)
        self.btn_archive = QtWidgets.QPushButton("归档当前批次")
        self.btn_archive.setToolTip("把当前结果整体存到 runs/ 下，不删除任何文件")
        self.btn_new_batch = QtWidgets.QPushButton("新建批次")
        self.btn_new_batch.setToolTip("归档当前结果并清空工作区，用于换参数重跑")
        self.btn_archive.clicked.connect(self.archive_batch)
        self.btn_new_batch.clicked.connect(self.new_batch)
        bar.addWidget(self.btn_archive)
        bar.addWidget(self.btn_new_batch)
        bar.addStretch(1)
        self.lbl_batch = QtWidgets.QLabel("当前工作区（实时结果）")
        self.lbl_batch.setObjectName("GroupNote")
        # 与监控页同款：字号放大时优先压缩本标签，避免批次行撑出横向滚动
        self.lbl_batch.setMinimumWidth(0)
        self.lbl_batch.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                     QtWidgets.QSizePolicy.Preferred)
        bar.addWidget(self.lbl_batch)
        v.addLayout(bar)

        # ---- 第二行：运行分析与导出（按钮靠右，永远不会超出窗口）----
        bar2 = QtWidgets.QHBoxLayout()
        bar2.setSpacing(8)
        self.lbl_data = QtWidgets.QLabel("尚未运行分析")
        self.lbl_data.setObjectName("GroupNote")
        self.lbl_data.setWordWrap(True)
        self.lbl_data.setMinimumWidth(0)
        self.lbl_data.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                    QtWidgets.QSizePolicy.Preferred)
        bar2.addWidget(self.lbl_data, 1)
        self.btn_analyze = QtWidgets.QPushButton("▶  一键收尾")
        self.btn_analyze.setToolTip("运行分析并生成报告：轨迹 → 数据/曲线/14 章报告，全部自动完成")
        self.btn_analyze.setObjectName("Primary")
        self.btn_analyze.clicked.connect(self.run_analysis)
        bar2.addWidget(self.btn_analyze)
        self.btn_report = QtWidgets.QPushButton("生成报告")
        self.btn_report.clicked.connect(self.export_report)
        bar2.addWidget(self.btn_report)
        self._export_menu()
        bar2.addWidget(self.btn_export)
        v.addLayout(bar2)

        # ---- 标签页 ----
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        v.addWidget(self.tabs, 1)

        # --- 总览 ---
        t_ov = QtWidgets.QWidget()
        lo = QtWidgets.QVBoxLayout(t_ov)
        lo.setContentsMargins(0, 10, 0, 0)
        lo.setSpacing(12)

        card_prov = Card("批次与数据溯源",
                         "只显示实际 run_meta / manifest；当前界面参数不会被冒充成已跑结果")
        self.prov_table = QtWidgets.QTableWidget(0, 2)
        self.prov_table.setHorizontalHeaderLabels(["项目", "实际内容"])
        self.prov_table.verticalHeader().setVisible(False)
        self.prov_table.setShowGrid(False)
        self.prov_table.setAlternatingRowColors(True)
        self.prov_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.prov_table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.prov_table.horizontalHeader().setStretchLastSection(True)
        self.prov_table.horizontalHeader().setHighlightSections(False)
        self.prov_table.setColumnWidth(0, 180)
        self.prov_table.verticalHeader().setDefaultSectionSize(32)
        self.prov_table.setMinimumHeight(150)
        self.prov_table.setMaximumHeight(260)
        card_prov.add(self.prov_table)
        lo.addWidget(card_prov)

        card_ov = Card("关键数字", "直接读 05_analysis/data；Y702 SASA 是方案点名的核心指标")
        self.lbl_overview = QtWidgets.QLabel("尚无分析数据。")
        self.lbl_overview.setObjectName("GroupNote")
        self.lbl_overview.setWordWrap(True)
        card_ov.add(self.lbl_overview)
        self.ov_table = QtWidgets.QTableWidget(0, 7)
        self.ov_table.setHorizontalHeaderLabels(
            ["轨迹", "帧数", "Y702 SASA (Å²)", "RMSD (Å)", "Rg (Å)",
             "总 SASA (Å²)", "最大柔性残基"])
        self.ov_table.verticalHeader().setVisible(False)
        self.ov_table.horizontalHeader().setStretchLastSection(True)
        self.ov_table.horizontalHeader().setHighlightSections(False)
        self.ov_table.setShowGrid(False)
        self.ov_table.verticalHeader().setDefaultSectionSize(34)
        self.ov_table.setMinimumHeight(150)
        self.ov_table.setMaximumHeight(240)
        self.ov_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        card_ov.add(self.ov_table)
        lo.addWidget(card_ov)

        card_x = Card("结构解读", "氢键 / 盐桥 / 聚类 / 表面静电；缺数据显示“未计算”")
        self.lbl_extras = QtWidgets.QLabel("尚无结构解读数据。")
        self.lbl_extras.setWordWrap(True)
        card_x.add(self.lbl_extras)
        lo.addWidget(card_x)

        card_ss = Card("二级结构占比", "DSSP 八类原始分类 · 均值 ± 标准差")
        card_ss.add(banner(
            "按 DSSP 八类<b>原始分类</b>呈现。原服务商报告把「Bend 弯曲」当作"
            "「β-折叠」汇总，导致「β-折叠增加 10.7%」的结论不成立。"))
        card_ss.v.addSpacing(10)
        self.ss_table = QtWidgets.QTableWidget(len(self.SS_ROWS), 1)
        self.ss_table.setVerticalHeaderLabels(self.SS_ROWS)
        self.ss_table.verticalHeader().setVisible(True)
        self.ss_table.horizontalHeader().setHighlightSections(False)
        self.ss_table.setShowGrid(False)
        self.ss_table.setMinimumHeight(250)
        card_ss.add(self.ss_table)
        lo.addWidget(card_ss)
        self.tabs.addTab(t_ov, "结果总览")

        # --- 曲线 ---
        t_plot = QtWidgets.QWidget()
        lp = QtWidgets.QVBoxLayout(t_plot)
        lp.setContentsMargins(0, 10, 0, 0)
        card_c = Card("结果曲线", "轨迹算成数据后，按条件对比各条曲线")
        from .charts import ChartPanel
        self.charts = ChartPanel()
        card_c.add(self.charts)
        lp.addWidget(card_c)
        lp.addStretch(1)
        self.tabs.addTab(t_plot, "曲线图")

        # --- 文件 ---
        t_files = QtWidgets.QWidget()
        lf = QtWidgets.QVBoxLayout(t_files)
        lf.setContentsMargins(0, 10, 0, 0)
        card_f = Card("交付物清单", "05_analysis / 06_figures / 07_report 里的成品")
        self.lbl_files = QtWidgets.QLabel("尚无产物。")
        self.lbl_files.setObjectName("GroupNote")
        self.lbl_files.setWordWrap(True)
        card_f.add(self.lbl_files)
        self.file_table = QtWidgets.QTableWidget(0, 4)
        self.file_table.setHorizontalHeaderLabels(["类别", "文件", "大小", "生成时间"])
        self.file_table.verticalHeader().setVisible(False)
        self.file_table.setShowGrid(False)
        self.file_table.setAlternatingRowColors(True)
        self.file_table.verticalHeader().setDefaultSectionSize(34)
        _fh = self.file_table.horizontalHeader()
        _fh.setHighlightSections(False)
        _fh.setSectionResizeMode(0, QtWidgets.QHeaderView.Fixed)
        _fh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        _fh.setSectionResizeMode(2, QtWidgets.QHeaderView.Fixed)
        _fh.setSectionResizeMode(3, QtWidgets.QHeaderView.Fixed)
        self.file_table.setColumnWidth(0, 96)
        self.file_table.setColumnWidth(2, 96)
        self.file_table.setColumnWidth(3, 128)
        self.file_table.setMinimumHeight(320)
        self.file_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.file_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.file_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.file_table.doubleClicked.connect(lambda *_: self.open_selected())
        card_f.add(self.file_table)
        hf = QtWidgets.QHBoxLayout()
        hf.setSpacing(8)
        self.btn_open = QtWidgets.QPushButton("打开选中文件")
        self.btn_open.setObjectName("Primary")
        self.btn_reveal = QtWidgets.QPushButton("在访达中显示")
        self.btn_refresh = QtWidgets.QPushButton("刷新清单")
        self.btn_dir = QtWidgets.QPushButton("打开结果总目录")
        self.btn_open.clicked.connect(self.open_selected)
        self.btn_reveal.clicked.connect(self.reveal_selected)
        self.btn_refresh.clicked.connect(lambda: self.refresh_clicked.emit())
        self.btn_dir.clicked.connect(self.open_result_dir)
        for b in (self.btn_open, self.btn_reveal, self.btn_refresh, self.btn_dir):
            hf.addWidget(b)
        hf.addStretch(1)
        self.lbl_hint = QtWidgets.QLabel("双击某一行也能直接打开")
        self.lbl_hint.setObjectName("GroupNote")
        # 字号放大时优先压缩本提示，保证四个按钮在 1024 宽窗口内放得下
        self.lbl_hint.setMinimumWidth(0)
        self.lbl_hint.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                    QtWidgets.QSizePolicy.Preferred)
        hf.addWidget(self.lbl_hint)
        card_f.v.addLayout(hf)
        lf.addWidget(card_f)
        lf.addStretch(1)
        self.tabs.addTab(t_files, "文件")

        # --- 报告 ---
        t_rep = QtWidgets.QWidget()
        lr = QtWidgets.QVBoxLayout(t_rep)
        lr.setContentsMargins(0, 10, 0, 0)
        card_r = Card("报告预览", "不用离开界面就能读最终报告")
        hr = QtWidgets.QHBoxLayout()
        hr.setSpacing(8)
        self.report_combo = QtWidgets.QComboBox()
        self.report_combo.currentIndexChanged.connect(self._load_report)
        self.btn_rep_open = QtWidgets.QPushButton("打开报告文件")
        self.btn_rep_open.clicked.connect(self.open_current_report)
        hr.addWidget(QtWidgets.QLabel("报告文件"))
        hr.addWidget(self.report_combo, 1)
        hr.addWidget(self.btn_rep_open)
        card_r.v.addLayout(hr)
        self.report_view = QtWidgets.QTextBrowser()
        self.report_view.setOpenExternalLinks(True)
        self.report_view.setMinimumHeight(360)
        self.report_view.setStyleSheet("QTextBrowser{background:#ffffff;border:none;}")
        card_r.add(self.report_view)
        lr.addWidget(card_r, 1)
        self.tabs.addTab(t_rep, "报告")

    def _export_menu(self):
        self.btn_export = QtWidgets.QToolButton()
        self.btn_export.setObjectName("Preset")
        self.btn_export.setText("导出 ▾")
        self.btn_export.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.btn_export.setCursor(QtCore.Qt.PointingHandCursor)
        menu = QtWidgets.QMenu(self.btn_export)
        for text, sig in [("Excel 工作簿 (.xlsx)", self.export_excel),
                          ("Markdown 表格 (.md)", self.export_md),
                          ("完整结果包 (.zip)", self.export_zip),
                          ("结构标注图 (.png)", self.export_fig),
                          ("距离时间序列 (.csv)", self.export_csv)]:
            act = QtGui.QAction(text, menu)
            act.triggered.connect(lambda _c=False, s=sig: s.emit())
            menu.addAction(act)
        self.btn_export.setMenu(menu)

    # ---- 结果查看 ----
    def set_overview(self, rows, brief=""):
        self.ov_table.setRowCount(len(rows))
        keys = ["tag", "frames", "y702_sasa", "rmsd", "rg", "sasa", "rmsf_max"]
        for r, row in enumerate(rows):
            for c, k in enumerate(keys):
                it = QtWidgets.QTableWidgetItem(str(row.get(k, "—")))
                if k == "y702_sasa":
                    f = it.font(); f.setBold(True); it.setFont(f)
                self.ov_table.setItem(r, c, it)
        _h = self.ov_table.horizontalHeader()
        _h.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        for _c in range(1, 6):
            _h.setSectionResizeMode(_c, QtWidgets.QHeaderView.ResizeToContents)
        _h.setSectionResizeMode(6, QtWidgets.QHeaderView.Stretch)
        if rows:
            extra = [r for r in rows if r.get("ss") and r["ss"] != "—"]
            if extra:
                brief = (brief + "　二级结构：" +
                         "；".join(f"{r['tag']} {r['ss']}" for r in extra)).strip()
        self.lbl_overview.setText(brief or "尚无分析数据。")
        h = 44 + max(1, len(rows)) * 36
        self.ov_table.setMinimumHeight(h)
        self.ov_table.setMaximumHeight(max(h, 120))

    def set_provenance(self, summary):
        summary = dict(summary or {})
        if not summary:
            summary = {"状态": "缺少 run_meta 与 manifest；无法确认实际批次"}
        self.prov_table.setRowCount(len(summary))
        for r, (key, value) in enumerate(summary.items()):
            k = QtWidgets.QTableWidgetItem(str(key))
            v = QtWidgets.QTableWidgetItem(str(value))
            k.setToolTip(str(key))
            v.setToolTip(str(value))
            if str(key).startswith("⚠") or "未通过" in str(value):
                v.setForeground(QtGui.QBrush(QtGui.QColor("#b45309")))
                f = v.font()
                f.setBold(True)
                v.setFont(f)
            self.prov_table.setItem(r, 0, k)
            self.prov_table.setItem(r, 1, v)
        self.prov_table.resizeRowsToContents()
        self.prov_table.setMaximumHeight(min(360, max(150, 40 + len(summary) * 34)))

    def set_deliverables(self, files):
        self._files = list(files)
        self.file_table.setRowCount(len(files))
        for r, f in enumerate(files):
            vals = {"kind": f.get("kind"), "name": f.get("name"),
                    "size": results.human_size(f.get("size", 0)), "mtime": f.get("mtime")}
            for c, k in enumerate(["kind", "name", "size", "mtime"]):
                self.file_table.setItem(r, c, QtWidgets.QTableWidgetItem(str(vals.get(k, ""))))
        total = sum(f["size"] for f in files)
        self.lbl_files.setText(
            f"共 {len(files)} 个产物，合计 {results.human_size(total)}。"
            "选中一行后点「打开选中文件」，或在访达里定位。"
            if files else "尚无产物 —— 先运行分析、出图或生成报告。")

    def _selected_file(self):
        r = self.file_table.currentRow()
        files = getattr(self, "_files", [])
        return files[r] if 0 <= r < len(files) else None

    def open_selected(self):
        f = self._selected_file()
        if not f:
            QtWidgets.QMessageBox.information(self, "未选中", "请先在清单里选中一行。")
            return
        if not results.open_path(f["path"]):
            QtWidgets.QMessageBox.warning(self, "打不开", f["path"])

    def reveal_selected(self):
        f = self._selected_file()
        if not f:
            QtWidgets.QMessageBox.information(self, "未选中", "请先在清单里选中一行。")
            return
        results.reveal_path(f["path"])

    def open_result_dir(self):
        results.open_path(results.report_dir())

    def set_reports(self, paths):
        old = list(getattr(self, "_report_paths", []) or [])
        cur = self.report_combo.currentText()
        self.report_combo.blockSignals(True)
        self.report_combo.clear()
        self.report_combo.addItems([os.path.basename(p) for p in paths])
        self._report_paths = list(paths)
        if cur:
            i = self.report_combo.findText(cur)
            if i >= 0:
                self.report_combo.setCurrentIndex(i)
        # 有新报告生成时自动切到最新的一份（paths 已按 mtime 倒序），
        # 否则预览会停留在旧报告，看起来像“新报告还是旧内容”。
        if paths and any(p not in old for p in paths):
            self.report_combo.setCurrentIndex(0)
        self.report_combo.blockSignals(False)
        self._load_report()

    def _load_report(self, *_):
        i = self.report_combo.currentIndex()
        paths = getattr(self, "_report_paths", [])
        if not (0 <= i < len(paths)):
            self.report_view.setHtml(
                "<p style='color:#9ca3af'>还没有报告。点右上角「生成报告」后，"
                "这里会直接显示报告内容。</p>")
            return
        try:
            with open(paths[i], encoding="utf-8") as f:
                txt = f.read()
        except OSError as e:
            self.report_view.setHtml(f"<p style='color:#b91c1c'>读取失败：{e}</p>")
            return
        self.report_view.setHtml(scaled_qss(
            "<style>body{font-size:13px;color:#334155;line-height:1.75}"
            "h1{font-size:20px}h2{font-size:16px}h3{font-size:14px}"
            "td,th{font-size:12.5px} th{background:#f8fafc}</style>")
            + results.md_to_html(txt))

    def open_current_report(self):
        i = self.report_combo.currentIndex()
        paths = getattr(self, "_report_paths", [])
        if not (0 <= i < len(paths)):
            QtWidgets.QMessageBox.information(self, "还没有报告", "请先点「生成报告」。")
            return
        results.open_path(paths[i])

    def set_batches(self, rows, active=""):
        self.batch_combo.blockSignals(True)
        cur = active or self.batch_combo.currentData() or ""
        self.batch_combo.clear()
        self.batch_combo.addItem("当前工作区（实时）", "")
        for r in rows:
            label = r.get("label") or r.get("run_id")
            self.batch_combo.addItem("%s · %s" % (label, r.get("run_id")),
                                     r.get("run_id"))
        j = self.batch_combo.findData(cur)
        self.batch_combo.setCurrentIndex(j if j >= 0 else 0)
        self.batch_combo.blockSignals(False)
        self.lbl_batch.setText(
            "当前工作区：实时结果" if not cur else
            "历史批次：%s（只读查看；重新分析请切回当前工作区）" % cur)

    def set_extras(self, rows):
        if not rows:
            self.lbl_extras.setText("尚无结构解读数据 —— 运行分析后显示氢键 / 盐桥 / 聚类 / 静电。")
            return
        L = []
        for r in rows:
            L.append("%s：氢键 <b>%s</b>／帧，盐桥 <b>%s</b>／帧，聚类 <b>%s</b>，"
                     "静电范围 <b>%s</b>" % (
                         r.get("tag"), r.get("hbond", "—"), r.get("salt", "—"),
                         r.get("cluster", "—"), r.get("estat", "—")))
        self.lbl_extras.setText("<br>".join(L))

    def set_conditions(self, names):
        self.ss_table.setColumnCount(len(names))
        self.ss_table.setHorizontalHeaderLabels(names)
        self.ss_table.horizontalHeader().setStretchLastSection(True)
        for r in range(self.ss_table.rowCount()):
            for c in range(len(names)):
                if self.ss_table.item(r, c) is None:
                    self.ss_table.setItem(r, c, QtWidgets.QTableWidgetItem("—"))

    def set_data_state(self, text):
        self.lbl_data.setText(text)

    def set_ss(self, col, values):
        for r, val in enumerate(values):
            self.ss_table.setItem(r, col, QtWidgets.QTableWidgetItem(f"{val:.2f}"))


# =====================================================================
# 页面总装
# =====================================================================
def build_pages(cfg: dict):
    pages = {}
    for pg in schema.ALL_PAGES:
        if pg.pid == "p5":
            pages[pg.pid] = ProductionPage(pg, cfg, cfg)
        elif pg.pid == "p6":
            pages[pg.pid] = AnalysisPage(pg, cfg, cfg)
        else:
            pages[pg.pid] = ParamPage(pg, cfg)
    return pages
