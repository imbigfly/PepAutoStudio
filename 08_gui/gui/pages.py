# -*- coding: utf-8 -*-
"""8 个页面：6 个参数页 + 运行监控页 + 结果页"""
import os

from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import Qt
from . import schema, results
from .config_io import estimate
from .widgets import Card, ParamRow, AdvancedGroup, EditableTable


def _page_header(title, hint):
    w = QtWidgets.QWidget()
    v = QtWidgets.QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 10)
    v.setSpacing(2)
    t = QtWidgets.QLabel(title); t.setObjectName("PageTitle")
    h = QtWidgets.QLabel(hint);  h.setObjectName("PageHint"); h.setWordWrap(True)
    v.addWidget(t); v.addWidget(h)
    return w, v


class ParamPage(QtWidgets.QWidget):
    """通用参数页：按 schema 自动渲染卡片 + 参数行（含 ⓘ 提示）"""
    changed = QtCore.pyqtSignal()

    def __init__(self, page: schema.Page, values: dict, parent=None):
        super().__init__(parent)
        self.page = page
        self.rows = []

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        hdr, _ = _page_header(page.title, page.hint)
        outer.addWidget(hdr)

        for g in page.groups:
            basic = [f for f in g.fields if not f.advanced]
            adv = [f for f in g.fields if f.advanced]
            if basic:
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
                outer.addWidget(c)
            if adv:
                c = Card(g.title + " · 高级", g.note)
                ag = AdvancedGroup(adv, values)
                c.add(ag)
                for r in ag.rows:
                    r.editor.changed.connect(self.changed)
                self.rows.append(ag)
                outer.addWidget(c)

        outer.addStretch(1)

    def collect(self, into: dict):
        for r in self.rows:
            if isinstance(r, AdvancedGroup):
                for x in r.rows:
                    into[x.key()] = x.value()
            else:
                into[r.key()] = r.value()
        return into


class ProductionPage(ParamPage):
    """生产模拟页：额外挂上「压强条件表」与「任务量与工期预估」"""

    def __init__(self, page, values, cfg, parent=None):
        self.cfg = cfg
        super().__init__(page, values, parent)
        lay = self.layout()

        # 压强条件卡片
        card = Card("压强条件", "本项目的核心设置 — 每一行会产生一条独立的轨迹")
        warn = QtWidgets.QLabel(
            "⚠️ 方案原文写「0.2–0.5 大气压」，<b>比常压还低</b>，物理上属于减压。"
            "11 肽受到的实际作用力比热噪声还小 3 个数量级，几乎不可能产生构象差异。"
            "建议同时保留一个 1000–5000 bar 的高压条件做对照。")
        warn.setWordWrap(True)
        warn.setStyleSheet("background:#fffbeb;color:#92400e;border-radius:8px;padding:9px 12px;font-size:12.4px;")
        card.add(warn)
        card.v.addSpacing(8)
        self.pressure_table = EditableTable(schema.PRESSURE_COLUMNS,
                                            cfg.get("pressure_conditions"))
        self.pressure_table.changed.connect(self._refresh_estimate)
        card.add(self.pressure_table)
        lay.insertWidget(lay.count() - 1, card)

        # 工期预估卡片
        self.est_card = Card("任务量与工期预估")
        self.est_label = QtWidgets.QLabel()
        self.est_label.setWordWrap(True)
        self.est_label.setStyleSheet("font-size:13px;line-height:1.9;")
        self.est_card.add(self.est_label)
        lay.insertWidget(lay.count() - 1, self.est_card)

    def collect(self, into: dict):
        super().collect(into)
        into["pressure_conditions"] = self.pressure_table.rows()
        return into

    def _refresh_estimate(self):
        cfg = self.collect({})
        e = estimate(cfg)
        self.est_label.setText(
            f"压强条件数：<b>{e['n_conditions']}</b> 组　|　"
            f"重复次数：<b>{e['replicas']}</b> 条　|　"
            f"总轨迹数：<b>{e['n_runs']}</b> 条<br>"
            f"总模拟时长：<b style='color:#2563eb'>{e['total_ns']:.0f} ns</b>　|　"
            f"单条速度：约 {e['speed_per_run']:.1f} ns/天　|　"
            f"预计总机时：<b style='color:#2563eb'>≈ {e['days']:.1f} 天</b><br>"
            f"预计轨迹体积：约 {e['est_gb']:.1f} GB")


class AnalysisPage(ParamPage):
    """分析页：额外挂上「原子对距离表」"""

    def __init__(self, page, values, cfg, parent=None):
        super().__init__(page, values, parent)
        lay = self.layout()
        card = Card("关注的原子对距离", "对应交付物 ③⑤ — 测量这些原子对之间的距离随时间的分布")
        self.dist_table = EditableTable(schema.DIST_COLUMNS, cfg.get("dist_pairs"))
        card.add(self.dist_table)
        lay.insertWidget(lay.count() - 1, card)

    def collect(self, into: dict):
        super().collect(into)
        into["dist_pairs"] = self.dist_table.rows()
        return into


# =====================================================================
# 第 7 页  运行监控
# =====================================================================
class MonitorPage(QtWidgets.QWidget):
    start_clicked = QtCore.pyqtSignal()
    stop_clicked = QtCore.pyqtSignal()
    pause_clicked = QtCore.pyqtSignal()
    qc_clicked = QtCore.pyqtSignal()
    build_clicked = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        hdr, _ = _page_header("运行监控", "实时查看每条轨迹跑到哪了、还剩多久，随时可以暂停或停止。")
        v.addWidget(hdr)

        bar = QtWidgets.QHBoxLayout()
        self.btn_run = QtWidgets.QPushButton("▶ 开始运行")
        self.btn_run.setObjectName("Primary")
        self.btn_pause = QtWidgets.QPushButton("⏸ 暂停")
        self.btn_stop = QtWidgets.QPushButton("⏹ 停止")
        self.btn_build = QtWidgets.QPushButton("重建体系")
        self.btn_build.setToolTip("按当前参数重新建模→拓扑→加盒→溶剂化→加离子→能量最小化（幂等：参数没变会直接跳过）")
        self.btn_qc = QtWidgets.QPushButton("平衡质量检查")
        self.btn_qc.setToolTip("用 gmx energy 读取预平衡的能量文件，核对温度/密度/压强")
        self.btn_run.clicked.connect(self.start_clicked)
        self.btn_pause.clicked.connect(self.pause_clicked)
        self.btn_stop.clicked.connect(self.stop_clicked)
        self.btn_build.clicked.connect(self.build_clicked)
        self.btn_qc.clicked.connect(self.qc_clicked)
        self.btn_pause.setEnabled(False); self.btn_stop.setEnabled(False)
        bar.addWidget(self.btn_run); bar.addWidget(self.btn_pause); bar.addWidget(self.btn_stop)
        bar.addWidget(self.btn_build); bar.addWidget(self.btn_qc)
        bar.addStretch(1)
        # 当前计算设备（GPU 型号 / 利用率 / 显存），数据来自 tools/mdstatus.py 的 gpu 字段
        self.lbl_dev = QtWidgets.QLabel("")
        self.lbl_dev.setStyleSheet("color:#6b7280;font-size:12.5px;")
        bar.addWidget(self.lbl_dev)
        self.lbl_status = QtWidgets.QLabel("空闲")
        self.lbl_status.setStyleSheet("color:#6b7280;")
        bar.addWidget(self.lbl_status)
        v.addLayout(bar)

        pw = QtWidgets.QHBoxLayout()
        self.lbl_prog = QtWidgets.QLabel("总进度")
        self.lbl_prog.setStyleSheet("color:#6b7280;font-size:12.5px;")
        self.prog = QtWidgets.QProgressBar(); self.prog.setValue(0)
        self.lbl_prog_val = QtWidgets.QLabel("0%")
        pw.addWidget(self.lbl_prog); pw.addWidget(self.prog, 1); pw.addWidget(self.lbl_prog_val)
        v.addLayout(pw)

        # 已运行 / 预计剩余：数据由 tools/mdstatus.py 算好（界面与命令行同一份结果），
        # 这里只负责显示，避免两处各算一套、数字还对不上。
        self.lbl_time = QtWidgets.QLabel("")
        self.lbl_time.setObjectName("TimeLine")
        self.lbl_time.setStyleSheet("color:#4b5563;font-size:12.6px;")
        self.lbl_time.setToolTip(
            "「已运行」= 本次调度开始到现在的真实耗时（从 logs/launch.out 的启动时间算起，\n"
            "关掉界面也不会丢；中途停止/暂停的时间会单独标出）。\n"
            "「预计剩余」= 还没跑的 ns ÷ 当前实测总速度，随速度实时刷新。")
        v.addWidget(self.lbl_time)

        card = Card("任务列表")
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["条件", "重复", "状态", "进度", "速度", "预计剩余"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(190)
        card.add(self.table)
        v.addWidget(card)

        card2 = Card("运行日志")
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setObjectName("Log")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(200)
        card2.add(self.log)
        v.addWidget(card2, 1)

    def append_log(self, text):
        self.log.appendPlainText(text)
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def set_tasks(self, tasks):
        self.table.setRowCount(len(tasks))
        for r, t in enumerate(tasks):
            for c, key in enumerate(["cond", "rep", "status", "progress", "speed", "eta"]):
                it = QtWidgets.QTableWidgetItem(str(t.get(key, "")))
                self.table.setItem(r, c, it)

    def update_task(self, row, **kw):
        mapping = {"cond": 0, "rep": 1, "status": 2, "progress": 3, "speed": 4, "eta": 5}
        for k, val in kw.items():
            if k in mapping:
                it = self.table.item(row, mapping[k])
                if it is None:
                    it = QtWidgets.QTableWidgetItem("")
                    self.table.setItem(row, mapping[k], it)
                it.setText(str(val))


# =====================================================================
# 第 8 页  结果与报告
# =====================================================================
class ResultPage(QtWidgets.QWidget):
    export_csv = QtCore.pyqtSignal()
    export_fig = QtCore.pyqtSignal()
    export_report = QtCore.pyqtSignal()
    run_analysis = QtCore.pyqtSignal()
    refresh_clicked = QtCore.pyqtSignal()

    SS_ROWS = ["α-螺旋 (H)", "3₁₀-螺旋 (G)", "π-螺旋 (I)", "β-折叠 (E)",
               "β-桥 (B)", "转角 (T)", "弯曲 (S)", "卷曲 (C)"]

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        hdr, _ = _page_header("结果与报告", "所有数值表、曲线图和最终报告，可直接导出。")
        v.addWidget(hdr)

        card = Card("二级结构占比对比", "DSSP 八类原始分类 · 均值 ± 标准差")
        note = QtWidgets.QLabel(
            "⚠️ 注意：此处按 DSSP 八类<b>原始分类</b>呈现。原服务商报告把 DSSP 的"
            "「Bend 弯曲」当作「β-折叠」汇总，导致「β-折叠增加 10.7%」的结论不成立。")
        note.setWordWrap(True)
        note.setStyleSheet("background:#fffbeb;color:#92400e;border-radius:8px;padding:9px 12px;font-size:12.4px;")
        card.add(note); card.v.addSpacing(8)
        self.ss_table = QtWidgets.QTableWidget(len(self.SS_ROWS), 1)
        self.ss_table.setVerticalHeaderLabels(self.SS_ROWS)
        self.ss_table.verticalHeader().setVisible(True)
        self.ss_table.setMinimumHeight(250)
        card.add(self.ss_table)
        v.addWidget(card)

        from .charts import ChartPanel
        card_c = Card("结果曲线图", "轨迹算成数据后，这里按条件对比各条曲线")
        self.charts = ChartPanel()
        card_c.add(self.charts)
        v.addWidget(card_c)

        # ---- 结果总览：关键数字 ----
        card_ov = Card("结果总览（关键数字）",
                       "直接从 05_analysis/data 里读出来；Y702 SASA 是方案点名的核心指标")
        self.lbl_overview = QtWidgets.QLabel("尚无分析数据。")
        self.lbl_overview.setObjectName("GroupNote")
        self.lbl_overview.setWordWrap(True)
        card_ov.add(self.lbl_overview)
        card_ov.v.addSpacing(6)
        self.ov_table = QtWidgets.QTableWidget(0, 7)
        self.ov_table.setHorizontalHeaderLabels(
            ["轨迹", "帧数", "Y702 SASA (Å²)", "RMSD (Å)", "Rg (Å)",
             "总 SASA (Å²)", "最大柔性残基"])
        self.ov_table.verticalHeader().setVisible(False)
        self.ov_table.horizontalHeader().setStretchLastSection(True)
        self.ov_table.setMinimumHeight(140)
        self.ov_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        card_ov.add(self.ov_table)
        v.addWidget(card_ov)

        # ---- 交付物清单 ----
        card_f = Card("交付物清单", "05_analysis / 06_figures / 07_report 里的成品，可直接打开")
        self.lbl_files = QtWidgets.QLabel("尚无产物。")
        self.lbl_files.setObjectName("GroupNote")
        self.lbl_files.setWordWrap(True)
        card_f.add(self.lbl_files)
        card_f.v.addSpacing(6)
        self.file_table = QtWidgets.QTableWidget(0, 4)
        self.file_table.setHorizontalHeaderLabels(["类别", "文件", "大小", "生成时间"])
        self.file_table.verticalHeader().setVisible(False)
        _fh = self.file_table.horizontalHeader()
        _fh.setSectionResizeMode(0, QtWidgets.QHeaderView.Fixed)
        _fh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)   # 文件名占满，别被截断
        _fh.setSectionResizeMode(2, QtWidgets.QHeaderView.Fixed)
        _fh.setSectionResizeMode(3, QtWidgets.QHeaderView.Fixed)
        self.file_table.setColumnWidth(0, 92)
        self.file_table.setColumnWidth(2, 96)
        self.file_table.setColumnWidth(3, 118)
        self.file_table.setMinimumHeight(190)
        self.file_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.file_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.file_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.file_table.doubleClicked.connect(lambda *_: self.open_selected())
        card_f.add(self.file_table)
        card_f.v.addSpacing(8)
        hf = QtWidgets.QHBoxLayout()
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
        hf.addWidget(self.lbl_hint)
        card_f.v.addLayout(hf)
        v.addWidget(card_f)

        # ---- 报告预览 ----
        card_r = Card("报告预览", "不用离开界面就能读最终报告")
        hr = QtWidgets.QHBoxLayout()
        self.report_combo = QtWidgets.QComboBox()
        self.report_combo.currentIndexChanged.connect(self._load_report)
        self.btn_rep_open = QtWidgets.QPushButton("打开报告文件")
        self.btn_rep_open.clicked.connect(self.open_current_report)
        hr.addWidget(QtWidgets.QLabel("报告："))
        hr.addWidget(self.report_combo, 1)
        hr.addWidget(self.btn_rep_open)
        card_r.v.addLayout(hr)
        card_r.v.addSpacing(6)
        self.report_view = QtWidgets.QTextBrowser()
        self.report_view.setOpenExternalLinks(True)
        self.report_view.setMinimumHeight(260)
        card_r.add(self.report_view)
        v.addWidget(card_r)

        card2 = Card("分析与导出", "「运行分析」把轨迹算成数据；下面三个导出都基于这些数据")
        self.lbl_data = QtWidgets.QLabel("尚未运行分析")
        self.lbl_data.setObjectName("GroupNote")
        self.lbl_data.setWordWrap(True)
        card2.add(self.lbl_data)
        card2.v.addSpacing(8)
        h = QtWidgets.QHBoxLayout()
        for text, sig, obj in [("▶ 运行分析（轨迹 → 数据）", self.run_analysis, "Primary"),
                               ("导出结构标注图 (PNG)", self.export_fig, ""),
                               ("导出距离时间序列 (CSV)", self.export_csv, ""),
                               ("生成分析报告", self.export_report, "")]:
            b = QtWidgets.QPushButton(text)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(sig)
            h.addWidget(b)
        h.addStretch(1)
        card2.v.addLayout(h)
        v.addWidget(card2)
        v.addStretch(1)

    # ---- 结果查看 ----
    def set_overview(self, rows, brief=""):
        self.ov_table.setRowCount(len(rows))
        keys = ["tag", "frames", "y702_sasa", "rmsd", "rg", "sasa", "rmsf_max"]
        for r, row in enumerate(rows):
            for c, k in enumerate(keys):
                it = QtWidgets.QTableWidgetItem(str(row.get(k, "—")))
                if k == "y702_sasa":          # 核心指标，加粗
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
        cur = self.report_combo.currentText()
        self.report_combo.blockSignals(True)
        self.report_combo.clear()
        self.report_combo.addItems([os.path.basename(p) for p in paths])
        self._report_paths = list(paths)
        if cur:
            i = self.report_combo.findText(cur)
            if i >= 0:
                self.report_combo.setCurrentIndex(i)
        self.report_combo.blockSignals(False)
        self._load_report()

    def _load_report(self, *_):
        i = self.report_combo.currentIndex()
        paths = getattr(self, "_report_paths", [])
        if not (0 <= i < len(paths)):
            self.report_view.setHtml(
                "<p style='color:#9ca3af'>还没有报告。上面点「生成分析报告」后，"
                "这里会直接显示报告内容。</p>")
            return
        try:
            with open(paths[i], encoding="utf-8") as f:
                txt = f.read()
        except OSError as e:
            self.report_view.setHtml(f"<p style='color:#b91c1c'>读取失败：{e}</p>")
            return
        self.report_view.setHtml(
            "<style>body{font-size:13px;color:#374151;line-height:1.75}"
            "h1{font-size:19px}h2{font-size:16px}h3{font-size:14px}"
            "td,th{font-size:12.5px}</style>" + results.md_to_html(txt))

    def open_current_report(self):
        i = self.report_combo.currentIndex()
        paths = getattr(self, "_report_paths", [])
        if not (0 <= i < len(paths)):
            QtWidgets.QMessageBox.information(self, "还没有报告", "请先点「生成分析报告」。")
            return
        results.open_path(paths[i])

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
