# -*- coding: utf-8 -*-
"""主窗口"""
import copy
import os, sys, json, time, traceback
from .qt_compat import QtCore, QtGui, QtWidgets
from .qt_compat import Qt, QProcess

from . import schema, config_io, md_bridge, exporters, results, build_stamp, paths, preset_store, runtime
from . import ui_settings
from . import __version__, APP_NAME, APP_NAME_EN, APP_SLOGAN
from .widgets import (AboutDialog, AdvancedGroup, SettingsDialog, ValidationBadge,
                      ValidationDialog, summarize,
                      NavItemDelegate, NAV_SUBTITLE_ROLE)
from .glossary import GlossaryDialog
from . import theme
from .theme import apply_ui_font, font_supports_chinese
from .pages import build_pages, MonitorPage, ResultPage
from . import report as report_mod
from .titlefix import safe_title
from .preset_dialog import PresetManagerDialog, PresetNameDialog

NAV = [(p.pid, f"{p.num}  {p.title}") for p in schema.ALL_PAGES] + [
    ("p7", "7  运行监控"), ("p8", "8  结果与报告")]

_KIND_CN = {"hydrostatic": "静水压", "semiisotropic": "单轴", "constant_force": "恒力"}

NAV_SUBTITLES = {
    "p1": "序列 · 力场 · 初始结构",
    "p2": "溶剂化 · 离子 · 体系检查",
    "p3": "消除结构冲突",
    "p4": "NVT / NPT 平衡",
    "p5": "条件 · 重复 · 时长",
    "p6": "轨迹指标 · 图表",
    "p7": "进度 · 日志 · 控制",
    "p8": "导出 · 归档 · 报告",
}


def _condition_text(c):
    """把一条条件写成监控页那行「条件」：标签 + 真正起作用的物理量。"""
    c = dict(c or {})
    kind = str(c.get("kind") or "hydrostatic")
    tag = c.get("tag") or c.get("label") or c.get("slug") or kind
    if kind == "constant_force":
        return "%s（%.4g pN）" % (tag, float(c.get("force_pN") or 0))
    if kind == "semiisotropic":
        return "%s（xy %.4g / z %.4g bar）" % (
            tag, float(c.get("p_xy") or 1), float(c.get("p_z") or 1.16))
    return "%s（%.4g bar）" % (tag, float(c.get("ref_p") or 1))


def _kind_text(c):
    return _KIND_CN.get(str((c or {}).get("kind") or "hydrostatic"),
                        str((c or {}).get("kind") or "静水压"))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        # WSLg 的窗口管理器（Weston）没有中文字体，标题栏会显示成方块。
        # 界面内部的字体是程序自带的，不受影响；标题栏在 Linux 上改用英文。
        _title = APP_NAME
        if sys.platform.startswith("linux"):
            # WSLg 标题栏没有中文字体，用英文品牌名。
            _title = APP_NAME_EN
        self.setWindowTitle(_title)
        self.resize(1280, 860)

        root = runtime.workspace_root()
        self.current_cfg_path = runtime.config_path()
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
        self._preset_edit_name = None
        self._preset_edit_backup = None
        self._preset_edit_dirty = False
        self._preset_shortcuts = []
        self.preset_menu = None
        self.preset_menu_toolbar = None

        self._menubar()
        if not sys.platform.startswith("darwin"):
            # Windows / Linux：顶部已经有操作栏，不再显示一条传统菜单栏；
            # 快捷键单独注册，功能一个不少。
            self.menuBar().setVisible(False)
            for key, slot in [("Ctrl+R", self.start_run), ("Ctrl+P", self.pause_run),
                              ("F1", self.show_glossary)]:
                sc = QtGui.QShortcut(QtGui.QKeySequence(key), self)
                sc.activated.connect(slot)

        root_w = QtWidgets.QWidget(); root_w.setObjectName("Root")
        v = QtWidgets.QVBoxLayout(root_w)
        v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)

        body_w = QtWidgets.QWidget()
        body = QtWidgets.QHBoxLayout(body_w); body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # ---------------- 左侧：品牌 + 步骤导航 ----------------
        side = QtWidgets.QFrame(); side.setObjectName("Sidebar")
        side.setFixedWidth(theme.scaled_px(232))
        self.side = side          # 字体缩放时重设宽度
        sv = QtWidgets.QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0); sv.setSpacing(0)

        brand = QtWidgets.QWidget(); brand.setObjectName("Brand")
        bl = QtWidgets.QHBoxLayout(brand)
        bl.setContentsMargins(18, 18, 14, 14); bl.setSpacing(10)
        mark = QtWidgets.QLabel("肽")
        mark.setFixedSize(40, 40)
        mark.setAlignment(Qt.AlignCenter)
        self._brand_mark_style = (
            "background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            "stop:0 #4f8ef7, stop:1 #1d4ed8);color:#ffffff;border-radius:12px;"
            "font-size:18px;font-weight:700;")
        mark.setStyleSheet(theme.scaled_qss(self._brand_mark_style))
        self._brand_mark_widget = mark
        bl.addWidget(mark)
        bx = QtWidgets.QVBoxLayout(); bx.setSpacing(2)
        bn = QtWidgets.QLabel(APP_NAME); bn.setObjectName("BrandName")
        bs = QtWidgets.QLabel("v%s" % __version__)
        bs.setObjectName("BrandSub")
        bs.setToolTip("系统版本号")
        bt = QtWidgets.QLabel(APP_SLOGAN)
        bt.setObjectName("BrandSlogan")
        bt.setWordWrap(True)
        bt.setToolTip(APP_SLOGAN)
        bx.addWidget(bn); bx.addWidget(bs); bx.addWidget(bt)
        bl.addLayout(bx, 1)
        sv.addWidget(brand)

        self.nav = QtWidgets.QListWidget(); self.nav.setObjectName("Nav")
        self.nav.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setMouseTracking(True)
        self.nav.viewport().setMouseTracking(True)
        self.nav.setItemDelegate(NavItemDelegate(self.nav))
        self.nav.currentRowChanged.connect(self._switch)
        sv.addWidget(self.nav, 1)

        foot = QtWidgets.QFrame(); foot.setObjectName("SideFoot")
        fl = QtWidgets.QVBoxLayout(foot)
        fl.setContentsMargins(16, 12, 16, 14); fl.setSpacing(8)
        self.status_badge = ValidationBadge(compact=True)
        self.status_badge.setFixedHeight(theme.scaled_px(28))
        self.status_badge.clicked.connect(self.show_validation)
        fl.addWidget(self.status_badge)
        self.lbl_side_note = QtWidgets.QLabel("参数只在本机保存")
        self.lbl_side_note.setObjectName("GroupNote")
        fl.addWidget(self.lbl_side_note)
        sv.addWidget(foot)
        body.addWidget(side)

        # ---------------- 右侧：顶部操作栏 + 内容 ----------------
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right); rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        rv.addWidget(self._toolbar())
        self.edit_bar = self._edit_bar_widget()
        rv.addWidget(self.edit_bar)

        self.stack = QtWidgets.QStackedWidget()
        # PySide6 生命周期：removeWidget 之后 QScrollArea 的包装器一旦被 GC，
        # shiboken 会删掉无父级的 C++ 对象，级联销毁里面的页面（PyQt5 只泄漏
        # 不删除，所以 v1.x 没暴露）。所有 _scroll 产物统一登记保活，
        # _rebuild_pages 反复重建也不会把 monitor/result 连带删掉。
        self._page_scrolls = []
        self.pages = build_pages(self.cfg)
        self._wire_pages()
        for pid, _ in NAV[:len(schema.ALL_PAGES)]:
            self.stack.addWidget(self._scroll(self.pages[pid]))
        self.monitor = MonitorPage(); self.stack.addWidget(self._scroll(self.monitor))
        self.result = ResultPage(); self.stack.addWidget(self._scroll(self.result))
        rv.addWidget(self.stack, 1)
        body.addWidget(right, 1)
        v.addWidget(body_w, 1)
        self.setCentralWidget(root_w)

        self._build_nav()
        self._build_statusbar()
        self._rebuild_preset_menus()

        # 信号
        self.monitor.start_clicked.connect(self.start_run)
        self.monitor.stop_clicked.connect(self.stop_run)
        self.monitor.pause_clicked.connect(self.pause_run)
        self.result.export_report.connect(self.export_report)
        self.result.export_fig.connect(self.export_fig)
        self.result.export_csv.connect(self.export_csv)
        self.result.export_excel.connect(self.export_excel)
        self.result.export_md.connect(self.export_md)
        self.result.export_zip.connect(self.export_zip)
        self.result.batch_changed.connect(self.switch_batch)
        self.result.archive_batch.connect(self.do_archive_batch)
        self.result.new_batch.connect(self.do_new_batch)
        self.result.run_analysis.connect(self.run_analysis)
        self.result.refresh_clicked.connect(self._refresh_results)
        self.monitor.build_clicked.connect(self.rebuild_system)
        self.monitor.qc_clicked.connect(self.quality_check)
        if "p5" in self.pages:
            self.pages["p5"].env_check_clicked.connect(self.check_environment)
            self.pages["p5"].env_install_clicked.connect(self.install_remd_env)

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
    def _fill_preset_menu(self, menu, with_shortcut=False):
        """把内置 + 我的预设填进菜单；菜单项只保存名称，不保存旧数据。"""
        menu.clear()
        presets = preset_store.list_presets()
        for i, p in enumerate(presets[:9], start=1):
            tag = "内置" if p.builtin else "我的"
            act = QtGui.QAction(f"[{tag}] {p.name}", menu)
            act.setToolTip(p.description or p.mode_label)
            act.setStatusTip(p.description or p.mode_label)
            if with_shortcut:
                # macOS 上 Qt 的 Ctrl 即 Command；菜单里会显示成 ⌘1 / ⌘2
                act.setShortcut(QtGui.QKeySequence(f"Ctrl+{i}"))
            act.triggered.connect(lambda _c=False, n=p.name: self.apply_preset(n))
            menu.addAction(act)
        menu.addSeparator()
        a = QtGui.QAction("保存当前参数为预设…", menu)
        a.triggered.connect(self.save_current_preset)
        menu.addAction(a)
        a = QtGui.QAction("管理预设…", menu)
        a.triggered.connect(self.open_preset_manager)
        menu.addAction(a)

    def _rebuild_preset_menus(self):
        """预设增删改后刷新两个菜单，并重建快捷键，避免重复触发。"""
        for sc in list(getattr(self, "_preset_shortcuts", [])):
            try:
                sc.setEnabled(False)
                sc.deleteLater()
            except Exception:
                pass
        self._preset_shortcuts = []

        if getattr(self, "preset_menu", None) is not None:
            self._fill_preset_menu(
                self.preset_menu, with_shortcut=sys.platform.startswith("darwin"))
        if getattr(self, "preset_menu_toolbar", None) is not None:
            self._fill_preset_menu(self.preset_menu_toolbar, with_shortcut=False)

        if not sys.platform.startswith("darwin"):
            for i, p in enumerate(preset_store.list_presets()[:9], start=1):
                sc = QtGui.QShortcut(QtGui.QKeySequence(f"Ctrl+{i}"), self)
                sc.activated.connect(lambda n=p.name: self.apply_preset(n))
                self._preset_shortcuts.append(sc)

    def _menubar(self):
        """菜单栏：预设也能从这里套用。"""
        mb = self.menuBar()
        self.preset_menu = mb.addMenu("预设")
        m2 = mb.addMenu("运行")
        for text, slot, key in [
            ("开始运行", self.start_run, "Ctrl+R"),
            ("暂停 / 继续", self.pause_run, "Ctrl+P"),
            ("停止", self.stop_run, ""),
        ]:
            a = QtGui.QAction(text, m2)
            if key:
                a.setShortcut(QtGui.QKeySequence(key))
            a.triggered.connect(lambda _c=False, f=slot: f())
            m2.addAction(a)
        self.settings_menu = mb.addMenu("设置")
        self._fill_settings_menu(self.settings_menu)
        self.about_menu = mb.addMenu("关于")
        self._fill_about_menu(
            self.about_menu, with_shortcut=sys.platform.startswith("darwin"))
        return mb

    def _fill_settings_menu(self, menu):
        """「设置」菜单：字体大小预设（单选）+ 自定义。

        macOS 菜单栏和 Windows/Linux 顶部按钮各有一份，_font_actions
        收集全部入口的动作，apply_font_scale 时一起同步勾选。
        """
        menu.clear()
        if not hasattr(self, "_font_actions"):
            self._font_actions = {}
        group = QtGui.QActionGroup(menu)
        group.setExclusive(True)
        cur = theme.current_font_scale()

        fs = menu.addMenu("字体大小")
        for label, scale in theme.FONT_SCALE_PRESETS:
            a = QtGui.QAction(label, fs)
            a.setCheckable(True)
            a.setChecked(abs(scale - cur) < 1e-6)
            a.triggered.connect(
                lambda _c=False, s=scale: self._defer_apply_scale(s))
            group.addAction(a)
            fs.addAction(a)
            self._font_actions.setdefault(round(scale, 2), []).append(a)
        fs.addSeparator()
        a_custom = QtGui.QAction("自定义…", fs)
        a_custom.triggered.connect(self.show_settings)
        fs.addAction(a_custom)

        menu.addSeparator()
        a_open = QtGui.QAction("界面设置…", menu)
        a_open.setToolTip("调整界面字体大小，布局随字号自适应")
        a_open.triggered.connect(self.show_settings)
        menu.addAction(a_open)
        return menu

    def _defer_apply_scale(self, scale):
        """菜单/弹窗触发时延迟一拍再改全局样式表。

        QMenu 动作的槽里同步调 QApplication.setStyleSheet()，菜单还在
        关闭/销毁过程中样式重刷会连带重绘原生控件，存在段崩溃风险
        （用户实测崩溃过一次）。推迟到事件循环下一拍，菜单已完全关闭。
        """
        QtCore.QTimer.singleShot(0, lambda: self.apply_font_scale(scale))

    def show_settings(self):
        """打开「界面设置」弹窗：滑动选字号，应用后立即生效并记住。"""
        dlg = SettingsDialog(self, current_scale=theme.current_font_scale())
        if dlg.exec() and abs(dlg.result_scale - theme.current_font_scale()) > 1e-6:
            self._defer_apply_scale(dlg.result_scale)

    def apply_font_scale(self, scale, save=True):
        """应用界面字体缩放：QSS 全量缩放 + Python 侧固定尺寸同步重设。

        Qt 的 setStyleSheet 会重新排版全部控件，所以布局（自适应）不需要
        手工重算；这里只负责那些用 setFixedWidth/setFixedHeight 写死的尺寸。
        """
        scale = theme.set_font_scale(scale)
        if save:
            ui_settings.set_font_scale(scale)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.qss_for(app.font().family()))
        # Python 侧固定尺寸
        self.side.setFixedWidth(theme.scaled_px(232))
        self.status_badge.setFixedHeight(theme.scaled_px(28))
        if getattr(self, "_statusbar", None) is not None:
            self._statusbar.setFixedHeight(theme.scaled_px(26))
        self._build_nav()
        # 参数行（含高级折叠组里的行）
        for page in list(self.pages.values()) + [self.monitor, self.result]:
            for r in getattr(page, "rows", []) or []:
                if isinstance(r, AdvancedGroup):
                    for x in r.rows:
                        if hasattr(x, "apply_scale"):
                            x.apply_scale()
                elif hasattr(r, "apply_scale"):
                    r.apply_scale()
        # 常驻的内联样式（品牌标 / 预设编辑条）随新字号重设
        if getattr(self, "_brand_mark_style", None):
            self._brand_mark_widget.setStyleSheet(
                theme.scaled_qss(self._brand_mark_style))
        if getattr(self, "_editbar_style", None) and getattr(self, "edit_bar", None):
            self.edit_bar.setStyleSheet(theme.scaled_qss(self._editbar_style))
        # 图表面板
        charts_panel = getattr(self.result, "charts", None)
        if charts_panel is not None and hasattr(charts_panel, "apply_scale"):
            charts_panel.apply_scale()
        # 同步菜单勾选状态（菜单栏 + 顶部按钮两份入口）
        for s, acts in getattr(self, "_font_actions", {}).items():
            for act in acts:
                act.setChecked(abs(s - scale) < 1e-6)
        self.monitor.append_log(
            "[设置] 界面字体缩放：%d%%（下次打开仍是该大小）"
            % round(scale * 100))
        return scale

    def _fill_about_menu(self, menu, with_shortcut=False):
        """「关于」菜单：系统信息 + 名词解释。"""
        menu.clear()
        imp = QtGui.QAction("导入旧版项目…", menu)
        imp.setToolTip("把 v1.x 老版本目录里做到一半的项目迁入 v2.0："
                       "参数、预设、轨迹与检查点一并迁移，后台启动即续跑")
        imp.triggered.connect(self.import_legacy_dialog)
        menu.addAction(imp)
        menu.addSeparator()
        about = QtGui.QAction(f"关于{APP_NAME}…", menu)
        about.setToolTip(f"查看{APP_NAME}的系统名称、标语和版本号")
        about.triggered.connect(self.show_about)
        menu.addAction(about)
        menu.addSeparator()
        glossary = QtGui.QAction("名词解释…", menu)
        glossary.setToolTip("查看系统专业术语的通俗解释")
        if with_shortcut:
            glossary.setShortcut(QtGui.QKeySequence("F1"))
        glossary.triggered.connect(self.show_glossary)
        menu.addAction(glossary)

    # ---------------------------------------------------------- UI
    def _toolbar(self):
        bar = QtWidgets.QFrame(); bar.setObjectName("Topbar")
        h = QtWidgets.QHBoxLayout(bar)
        h.setContentsMargins(26, 12, 20, 12); h.setSpacing(8)

        self.crumb = QtWidgets.QLabel("工作台")
        self.crumb.setObjectName("Crumb")
        h.addWidget(self.crumb)
        h.addStretch(1)

        # 预设模板：一键套用整套参数
        self.preset_btn = QtWidgets.QToolButton()
        self.preset_btn.setObjectName("Preset")
        self.preset_btn.setText("套用预设  ▾")
        self.preset_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.preset_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self.preset_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.preset_menu_toolbar = QtWidgets.QMenu(self.preset_btn)
        self.preset_btn.setMenu(self.preset_menu_toolbar)
        self.preset_btn.setToolTip(
            "一键套用整套参数；也可以按 Ctrl/⌘ + 1..9，或打开「管理预设…」编辑")
        h.addWidget(self.preset_btn)

        # 配置文件读写收进一个菜单，顶部不再一排按钮
        cfg_btn = QtWidgets.QToolButton()
        cfg_btn.setObjectName("Preset")
        cfg_btn.setText("配置文件  ▾")
        cfg_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        cfg_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        cfg_btn.setCursor(QtCore.Qt.PointingHandCursor)
        cmenu = QtWidgets.QMenu(cfg_btn)
        for text, slot in [("导入 config.yaml…", self.import_cfg),
                           ("导出 config.yaml…", self.export_cfg)]:
            a = QtGui.QAction(text, cmenu)
            a.triggered.connect(lambda _c=False, f=slot: f())
            cmenu.addAction(a)
        cfg_btn.setMenu(cmenu)
        h.addWidget(cfg_btn)

        # Windows / Linux 不显示传统菜单栏，单独给「设置 / 关于」入口。
        if not sys.platform.startswith("darwin"):
            self.settings_btn = QtWidgets.QToolButton()
            self.settings_btn.setObjectName("Preset")
            self.settings_btn.setText("设置  ▾")
            self.settings_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            self.settings_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
            self.settings_btn.setCursor(QtCore.Qt.PointingHandCursor)
            self.settings_btn.setToolTip("界面设置：字体大小")
            self.settings_menu_toolbar = QtWidgets.QMenu(self.settings_btn)
            self._fill_settings_menu(self.settings_menu_toolbar)
            self.settings_btn.setMenu(self.settings_menu_toolbar)
            h.addWidget(self.settings_btn)

            self.about_btn = QtWidgets.QToolButton()
            self.about_btn.setObjectName("Preset")
            self.about_btn.setText("关于  ▾")
            self.about_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            self.about_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
            self.about_btn.setCursor(QtCore.Qt.PointingHandCursor)
            self.about_btn.setToolTip(f"关于{APP_NAME}与名词解释")
            self.about_menu_toolbar = QtWidgets.QMenu(self.about_btn)
            self._fill_about_menu(self.about_menu_toolbar, with_shortcut=False)
            self.about_btn.setMenu(self.about_menu_toolbar)
            h.addWidget(self.about_btn)

        self.val_badge = ValidationBadge()
        self.val_badge.clicked.connect(self.show_validation)
        h.addWidget(self.val_badge)

        self.btn_run_top = QtWidgets.QPushButton("▶  开始运行")
        self.btn_run_top.setObjectName("Primary")
        self.btn_run_top.clicked.connect(self.start_run)
        h.addWidget(self.btn_run_top)
        return bar

    def _build_nav(self):
        """左侧导航：分「参数配置 / 运行与结果」两组，用不可选中的小标题分隔。"""
        cur = self.nav.currentRow() if hasattr(self, "nav") else -1
        self.nav.clear()
        self._nav_index = {}
        added = {"cfg": False, "run": False}

        def header(text):
            it = QtWidgets.QListWidgetItem(text)
            it.setFlags(Qt.NoItemFlags)
            it.setSizeHint(QtCore.QSize(0, theme.scaled_px(34)))
            f = it.font(); f.setBold(True)
            f.setPixelSize(theme.scaled_px(12))
            it.setFont(f)
            it.setForeground(QtGui.QColor("#94a3b8"))
            self.nav.addItem(it)

        for idx, (pid, label) in enumerate(NAV):
            if idx < len(schema.ALL_PAGES) and not added["cfg"]:
                header("参数配置"); added["cfg"] = True
            if idx == len(schema.ALL_PAGES) and not added["run"]:
                header("运行与结果"); added["run"] = True
            it = QtWidgets.QListWidgetItem(label)
            it.setData(Qt.UserRole, idx)
            it.setData(NAV_SUBTITLE_ROLE, NAV_SUBTITLES.get(pid, ""))
            it.setSizeHint(QtCore.QSize(0, theme.scaled_px(52)))
            self.nav.addItem(it)
            self._nav_index[pid] = self.nav.count() - 1
        # 重建（字体缩放后）保持当前页不变；首次构建落到第一页
        if 0 <= cur < self.nav.count():
            self.nav.setCurrentRow(cur)
        else:
            self.nav.setCurrentRow(self._nav_index.get("p1", 0))

    def _build_statusbar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.lbl_status_proj = QtWidgets.QLabel("")
        self.lbl_status_proj.setObjectName("StatusText")
        sb.addWidget(self.lbl_status_proj, 1)
        self.lbl_status_right = QtWidgets.QLabel("v" + __version__)
        self.lbl_status_right.setObjectName("StatusText")
        sb.addPermanentWidget(self.lbl_status_right)
        sb.setFixedHeight(theme.scaled_px(26))
        self._statusbar = sb       # 字体缩放时重设高度

    def _wire_pages(self):
        """参数页底部的「上一步 / 下一步」直接切页；编辑预设时标记未保存。"""
        for page in self.pages.values():
            if hasattr(page, "step_nav"):
                try:
                    page.step_nav.connect(self.goto)
                except Exception:
                    pass
            if hasattr(page, "changed"):
                try:
                    page.changed.connect(self._mark_preset_dirty)
                except Exception:
                    pass

    def goto(self, pid):
        row = getattr(self, "_nav_index", {}).get(pid)
        if row is not None:
            self.nav.setCurrentRow(row)

    def _page_title(self, idx):
        if idx < len(schema.ALL_PAGES):
            return schema.ALL_PAGES[idx].title
        return "运行监控" if idx == len(schema.ALL_PAGES) else "结果与报告"

    def show_validation(self):
        """打开参数校验明细；不占用任何页面空间。"""
        res = getattr(self, "_last_validation", None)
        if res is None:
            res = config_io.validate(self.collect())
        dlg = ValidationDialog(res, self)
        dlg.rerun.connect(lambda: (self._refresh_validation(), dlg.accept()))
        dlg.exec()

    def show_about(self):
        """打开「关于」：系统名称、标语与版本号。"""
        dlg = AboutDialog(self)
        dlg.exec()

    def show_glossary(self):
        """打开「名词解释」：按主题浏览或搜索系统专业术语。"""
        dlg = GlossaryDialog(self)
        dlg.exec()

    # ---------------------------------------------------------- 旧版项目导入
    def import_legacy_dialog(self):
        """v1.x 老项目导入：选目录 → 确认 → 后台跑 legacy_import.py 并流式回显。"""
        src = QtWidgets.QFileDialog.getExistingDirectory(
            self, "选择 v1.x 旧版项目文件夹（含 04_md 的那个）")
        if not src:
            return
        if not os.path.isdir(os.path.join(src, "04_md", "run_meta.json")):
            QtWidgets.QMessageBox.warning(
                self, "不是旧版项目",
                "所选文件夹里没有 04_md/run_meta.json——\n"
                "它看起来不是肽省心 v1.x 的项目目录。")
            return
        ws = runtime.workspace_root()
        if os.path.isfile(os.path.join(ws, "04_md", "run_meta.json")):
            # 当前工作区已有项目：导到默认的新工作区，不覆盖现有数据
            ws = runtime._default_workspace()
        if QtWidgets.QMessageBox.question(
                self, "导入旧版项目",
                "将把旧项目数据复制到：\n%s\n\n"
                "（原目录原样保留，不删任何文件；参数、预设、轨迹与检查点一并迁移）\n\n继续？"
                % ws) != QtWidgets.QMessageBox.Yes:
            return
        self._start_legacy_import(src, ws)

    def _start_legacy_import(self, src, dst):
        proc = getattr(self, "_import_proc", None)
        if proc is not None and proc.state() != QtCore.QProcess.NotRunning:
            QtWidgets.QMessageBox.information(self, "导入进行中",
                                              "上一次导入还没有结束，请等它完成。")
            return
        try:
            py = runtime.python_or_error()
        except RuntimeError as ex:
            QtWidgets.QMessageBox.critical(self, "没有计算环境", str(ex))
            return
        self.goto("p7")
        self.monitor.append_log("[导入] 旧项目：%s" % src)
        self.monitor.append_log("[导入] 目标工作区：%s（原目录保留）" % dst)
        p = QtCore.QProcess(self)
        self._import_proc = p
        p.setProcessChannelMode(QtCore.QProcess.MergedChannels)

        def _echo():
            text = bytes(p.readAllStandardOutput()).decode("utf-8", "replace")
            for ln in text.splitlines():
                if ln.strip():
                    self.monitor.append_log("[导入]   " + ln.strip())
        p.readyReadStandardOutput.connect(_echo)

        def _done(code, _status):
            self.monitor.append_log(
                "[导入] %s" % ("完成 ✓（点「开始运行」即从检查点续跑）"
                               if code == 0 else "失败（退出码 %d）" % code))
            if code == 0:
                QtWidgets.QMessageBox.information(
                    self, "导入完成",
                    "旧项目已迁入新工作区：\n%s\n\n"
                    "点「开始运行」即可从检查点续跑。" % dst)
        p.finished.connect(_done)
        p.start(py, [os.path.join(runtime.install_root(), "tools",
                                  "legacy_import.py"), src, "--dst", dst])

    # ---------------------------------------------------------- 预设管理
    def _edit_bar_widget(self):
        """编辑预设时出现在顶部操作栏下方的细条。"""
        bar = QtWidgets.QFrame()
        bar.setObjectName("PresetEditBar")
        self._editbar_style = (
            "QFrame#PresetEditBar { background:#eff6ff; border-bottom:1px solid #dbeafe; }"
            "QLabel#PresetEditLabel { color:#1e40af; font-size:12.5px; font-weight:600; }")
        bar.setStyleSheet(theme.scaled_qss(self._editbar_style))
        bar.setVisible(False)
        h = QtWidgets.QHBoxLayout(bar)
        h.setContentsMargins(26, 7, 20, 7)
        h.setSpacing(8)
        self.edit_label = QtWidgets.QLabel("")
        self.edit_label.setObjectName("PresetEditLabel")
        h.addWidget(self.edit_label)
        h.addStretch(1)
        self.btn_preset_save = QtWidgets.QPushButton("保存")
        self.btn_preset_save.setObjectName("Primary")
        self.btn_preset_save.clicked.connect(self.save_preset_edit)
        self.btn_preset_save_as = QtWidgets.QPushButton("另存为…")
        self.btn_preset_save_as.clicked.connect(self.save_preset_as)
        self.btn_preset_cancel = QtWidgets.QPushButton("取消编辑")
        self.btn_preset_cancel.setObjectName("Ghost")
        self.btn_preset_cancel.clicked.connect(self.cancel_preset_edit)
        h.addWidget(self.btn_preset_save)
        h.addWidget(self.btn_preset_save_as)
        h.addWidget(self.btn_preset_cancel)
        return bar

    def _update_edit_bar(self):
        if not hasattr(self, "edit_bar"):
            return
        name = getattr(self, "_preset_edit_name", None)
        if not name:
            self.edit_bar.setVisible(False)
            return
        state = "未保存" if self._preset_edit_dirty else "已保存"
        self.edit_label.setText(f"正在编辑预设：{name}（{state}）")
        self.edit_bar.setVisible(True)

    def _mark_preset_dirty(self, *_args):
        if self._preset_edit_name and not self._preset_edit_dirty:
            self._preset_edit_dirty = True
            self._update_edit_bar()

    def _clear_preset_edit_state(self):
        self._preset_edit_name = None
        self._preset_edit_backup = None
        self._preset_edit_dirty = False
        self._update_edit_bar()

    def _load_cfg_into_workspace(self, cfg):
        """把一份完整配置装回 8 个参数页（不弹确认框）。"""
        self.cfg = copy.deepcopy(cfg or {})
        self.cfg["project.workdir"] = self._md_root()
        self.pages = build_pages(self.cfg)
        self._wire_pages()
        for i, (pid, _lbl) in enumerate(NAV[:len(schema.ALL_PAGES)]):
            old = self.stack.widget(i)
            self.stack.removeWidget(old)
            if old is not None:
                old.deleteLater()
            self.stack.insertWidget(i, self._scroll(self.pages[pid]))
        row = getattr(self, "_nav_index", {}).get("p1", 0)
        self.nav.setCurrentRow(row)
        self._switch(row)
        return self.cfg

    def apply_preset(self, name):
        """套用预设：先确认，再加载到界面；不写 config.yaml。"""
        preset = preset_store.get(name)
        if preset is None:
            return
        if self._preset_edit_name:
            r = QtWidgets.QMessageBox.question(
                self, "正在编辑预设",
                f"当前正在编辑「{self._preset_edit_name}」。\n"
                f"套用「{name}」会退出编辑并丢弃未保存的修改。\n\n继续吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)
            if r != QtWidgets.QMessageBox.Yes:
                return
        if preset.is_overlay:
            what = (f"将覆盖该模板列出的 {len(preset.overrides)} 项参数和条件表，"
                    "其余参数沿用当前工作区。")
        else:
            what = "将覆盖全部参数和两张表，套用结果与保存时完全一致。"
        try:
            after = preset_store.resolve(preset, self.collect())
            checks = config_io.validate(after)
            n_err = sum(1 for lv, _k, _m in checks if lv == "error")
            n_warn = sum(1 for lv, _k, _m in checks if lv == "warn")
            if n_err:
                what += f"\n注意：套用后仍有 {n_err} 项错误，开始运行前会被拦截。"
            elif n_warn:
                what += f"\n注意：套用后有 {n_warn} 项提醒，开始运行时会二次确认。"
        except Exception:
            pass
        if QtWidgets.QMessageBox.question(
                self, f"套用预设「{name}」",
                (preset.description + "\n\n" if preset.description else "")
                + what + "\n不会改动已经写好的 config.yaml，直到你点「开始运行」。\n\n确定套用吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        ) != QtWidgets.QMessageBox.Yes:
            return
        self._clear_preset_edit_state()
        if not self._apply_preset_data(name):
            return
        cfg = self._refresh_validation()
        try:
            est = config_io.estimate(cfg)
            total_ns = est.get("total_ns", 0)
            copies = int(est.get("copies") or 1)
            nremd = int(est.get("remd_replicas") or 1)
            scope = (f"{len(cfg.get('pressure_conditions', []))} 个条件 × "
                     f"{cfg.get('run.replicas')} 重复")
            if copies > 1:
                scope += f" × {copies} 链"
            if nremd > 1:
                scope += f" × {nremd} 温度副本"
        except Exception:
            total_ns, scope = 0, "条件/重复数未知"
        self.monitor.append_log(
            f"[预设] 已套用「{name}」：{scope} = 每条 {total_ns:.6g} ns。"
            f"\n[预设] 点「开始运行」才会真正写进执行层。")

    def _apply_preset_data(self, name):
        """真正套用预设（不弹确认框），供按钮与测试共用。"""
        preset = preset_store.get(name)
        if preset is None:
            return False
        cfg = preset_store.resolve(preset, self.collect())
        self._load_cfg_into_workspace(cfg)
        return True

    def save_current_preset(self):
        cfg = self.collect()
        default = preset_store.unique_name(
            "我的预设_" + time.strftime("%Y%m%d_%H%M"), set(preset_store.all_names()))
        dlg = PresetNameDialog(self, "保存当前参数为预设", default, "")
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        name, desc = dlg.values()
        existing = preset_store.get(name)
        overwrite = False
        if existing:
            if existing.builtin:
                QtWidgets.QMessageBox.warning(
                    self, "名称已被占用", f"「{name}」是内置预设名称，请换一个名称。")
                return
            r = QtWidgets.QMessageBox.question(
                self, "覆盖预设",
                f"已经有一个名为「{name}」的预设。\n覆盖它的参数和说明吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)
            if r != QtWidgets.QMessageBox.Yes:
                return
            overwrite = True
        try:
            preset_store.save_from_config(name, desc, cfg, overwrite=overwrite)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "保存预设失败", str(e))
            return
        self._rebuild_preset_menus()
        self.monitor.append_log(f"[预设] 已保存「{name}」；config.yaml 未改动。")
        QtWidgets.QMessageBox.information(
            self, "已保存", f"预设「{name}」已保存。\n\n它只改预设文件，不会改动 config.yaml。")

    def open_preset_manager(self):
        dlg = PresetManagerDialog(self, self.collect())
        dlg.exec()
        self._rebuild_preset_menus()
        if dlg.result_action == "apply" and dlg.result_name:
            self.apply_preset(dlg.result_name)
        elif dlg.result_action == "edit" and dlg.result_name:
            self.enter_preset_edit(dlg.result_name)

    def enter_preset_edit(self, name):
        preset = preset_store.get(name)
        if preset is None:
            return
        if preset.builtin:
            default = preset_store.unique_name(
                name + " 副本", set(preset_store.all_names()))
            dlg = PresetNameDialog(
                self, "内置预设只读，先复制一份", default, preset.description)
            if dlg.exec() != QtWidgets.QDialog.Accepted:
                return
            new_name, _desc = dlg.values()
            try:
                preset = preset_store.duplicate(name, new_name, self.collect())
            except Exception as e:
                QtWidgets.QMessageBox.warning(self, "复制失败", str(e))
                return
            name = preset.name
        r = QtWidgets.QMessageBox.question(
            self, "进入预设编辑",
            f"会把「{name}」的参数加载到 8 个页面。\n"
            "当前页面未保存的修改会被替换；点「取消编辑」可以恢复。\n\n继续吗？",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.Yes)
        if r != QtWidgets.QMessageBox.Yes:
            return
        backup = copy.deepcopy(self.collect())
        if not self._apply_preset_data(name):
            return
        self._preset_edit_name = name
        self._preset_edit_backup = backup
        self._preset_edit_dirty = False
        self._update_edit_bar()
        self.goto("p1")
        self.monitor.append_log(f"[预设] 正在编辑「{name}」；保存只写预设文件。")

    def save_preset_edit(self):
        name = self._preset_edit_name
        if not name:
            return True
        cfg = self.collect()
        try:
            p = preset_store.update(name, cfg)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "保存预设失败", str(e))
            return False
        self._preset_edit_name = p.name
        self._preset_edit_dirty = False
        self._preset_edit_backup = copy.deepcopy(cfg)
        self._rebuild_preset_menus()
        self._update_edit_bar()
        self.statusBar().showMessage(f"预设「{p.name}」已保存", 4000)
        self.monitor.append_log(f"[预设] 已保存「{p.name}」；config.yaml 未改动。")
        return True

    def save_preset_as(self):
        old = self._preset_edit_name
        if not old:
            return
        default = preset_store.unique_name(
            old + " 副本", set(preset_store.all_names()))
        dlg = PresetNameDialog(self, "另存为预设", default, "")
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        name, desc = dlg.values()
        try:
            p = preset_store.save_from_config(name, desc, self.collect(),
                                              overwrite=False)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "另存失败", str(e))
            return
        self._preset_edit_name = p.name
        self._preset_edit_dirty = False
        self._preset_edit_backup = copy.deepcopy(self.collect())
        self._rebuild_preset_menus()
        self._update_edit_bar()
        self.monitor.append_log(f"[预设] 已另存为「{p.name}」。")

    def cancel_preset_edit(self):
        name = self._preset_edit_name
        if not name:
            return
        if self._preset_edit_dirty:
            r = QtWidgets.QMessageBox.question(
                self, "取消编辑",
                f"「{name}」有未保存的修改。\n放弃修改并恢复进入编辑前的参数吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)
            if r != QtWidgets.QMessageBox.Yes:
                return
        backup = self._preset_edit_backup
        if backup is not None:
            self._load_cfg_into_workspace(backup)
            self._refresh_validation()
        self._clear_preset_edit_state()
        self.monitor.append_log(f"[预设] 已取消编辑「{name}」，恢复进入编辑前的参数。")

    def _prompt_edit_run(self):
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("正在编辑预设")
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setText(f"当前正在编辑「{self._preset_edit_name}」。\n开始运行前要先保存预设吗？")
        b_save = box.addButton("保存预设并运行", QtWidgets.QMessageBox.AcceptRole)
        b_discard = box.addButton("不保存直接运行", QtWidgets.QMessageBox.ActionRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(b_save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_save:
            return "save"
        if clicked is b_discard:
            return "discard"
        return "cancel"

    def _scroll(self, w):
        """内容区：统一留白，禁止横向滚动（避免说明文字被裁到屏幕外）。"""
        sc = QtWidgets.QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QtWidgets.QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QtWidgets.QWidget()
        # 左右 26px：字号放大（设置→字体大小）时给条件表等宽内容留出余量，
        # 保证 1024×720 在 150% 字号下也不出现横向滚动。
        il = QtWidgets.QVBoxLayout(inner)
        il.setContentsMargins(26, 22, 26, 26)
        il.setSpacing(0)
        il.addWidget(w)
        il.addStretch(1)
        sc.setWidget(inner)
        self._page_scrolls.append(sc)   # 见 __init__ 里 _page_scrolls 的说明
        return sc

    def _switch(self, row):
        it = self.nav.item(row)
        if it is None:
            return
        idx = it.data(Qt.UserRole)
        if idx is None:      # 分组小标题，不可选
            return
        idx = int(idx)
        self.stack.setCurrentIndex(idx)
        # 运行监控页本身就有「开始运行」，顶部不再重复一个
        if hasattr(self, "btn_run_top"):
            self.btn_run_top.setVisible(idx != len(schema.ALL_PAGES))
        title = self._page_title(idx)
        self.crumb.setText(
            f"{APP_NAME}&nbsp;&nbsp;<span style='color:#cbd5e1'>/</span>&nbsp;&nbsp;"
            f"<b>{title}</b>")
        # 进入「结果与报告」时自动刷新一次：自动收尾生成的新报告/图片/CSV
        # 不需要用户再手动点「刷新清单」。
        if idx == len(schema.ALL_PAGES) + 1:
            self._refresh_results()
        # 进入运行监控页时立即拉一次状态：在参数页改了重复次数/时长后，
        # 进度条要马上反映配置与已同步批次的差异，而不是等 5 秒轮询。
        elif idx == len(schema.ALL_PAGES):
            try:
                self._poll()
            except Exception:
                pass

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
        self._last_validation = res
        # 校验结果只显示两处小徽标（顶部 + 左下角），不再占页面高度
        for badge in (getattr(self, "val_badge", None),
                      getattr(self, "status_badge", None)):
            if badge is not None:
                badge.set_results(res)
        n_err = sum(1 for lv, _, _ in res if lv == "error")
        n_warn = sum(1 for lv, _, _ in res if lv == "warn")
        if hasattr(self, "lbl_status_proj"):
            try:
                e = config_io.estimate(cfg)
                copies = int(e.get("copies") or 1)
                nremd = int(e.get("remd_replicas") or 1)
                extra = (f" × {copies} 链" if copies > 1 else "") + \
                        (f" × {nremd} 温度副本" if nremd > 1 else "")
                self.lbl_status_proj.setText(
                    f"项目 {cfg.get('project.name', '')}　·　"
                    f"{e['n_conditions']} 条件 × {e['replicas']} 重复{extra} = "
                    f"{e['n_runs']} 组任务　·　共 {e['total_ns']:.0f} ns")
            except Exception:
                self.lbl_status_proj.setText("")
        self.monitor.append_log(f"[校验] 错误 {n_err} 项，提醒 {n_warn} 项")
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
                rows.append({"cond": _condition_text(cond),
                             "kind": _kind_text(cond),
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
        root = runtime.workspace_root()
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
        self._wire_pages()
        for pid, _ in NAV[:len(schema.ALL_PAGES)]:
            self.stack.addWidget(self._scroll(self.pages[pid]))
        self.stack.addWidget(self.monitor)
        self.stack.addWidget(self._scroll(self.result))
        row = getattr(self, "_nav_index", {}).get("p1", 0)
        self.nav.setCurrentRow(row)
        self._switch(row)

    # ---------------------------------------------------------- 运行
    def _md_root(self):
        return runtime.workspace_root()

    def _build_task_rows(self):
        """按 run_meta.json 重建监控页任务表（rep 外层、条件内层，与 status 输出一致）"""
        meta = md_bridge.read_meta()
        rows = []
        if meta:
            for rep in range(1, int(meta.get("replicas", 1)) + 1):
                for c in meta.get("conditions", []):
                    rows.append({"cond": _condition_text(c),
                                 "kind": _kind_text(c),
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
        if self._busy():
            QtWidgets.QMessageBox.information(
                self, "有任务在跑",
                "环境安装或分析任务尚未结束，请等它完成后再开始运行。")
            return
        if self._preset_edit_name:
            choice = self._prompt_edit_run()
            if choice == "cancel":
                return
            if choice == "save":
                if not self.save_preset_edit():
                    return
            self._clear_preset_edit_state()
        cfg = self._refresh_validation()
        checks = config_io.validate(cfg)
        errs = [m for lv, _, m in checks if lv == "error"]
        warns = [m for lv, _, m in checks if lv == "warn"]
        if errs:
            QtWidgets.QMessageBox.warning(
                self, "参数有误",
                "存在下列错误，无法开始运行：\n\n" + "\n".join("• " + e for e in errs[:8])
                + "\n\n点左下角「参数校验」可看完整明细。")
            return
        if warns:
            r = QtWidgets.QMessageBox.question(
                self, "有 %d 项提醒" % len(warns),
                "参数可以运行，但有 %d 项提醒：\n\n%s\n\n仍要开始运行吗？"
                % (len(warns), "\n".join("• " + w for w in warns[:5])
                   + ("\n…" if len(warns) > 5 else "")),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.Yes)
            if r != QtWidgets.QMessageBox.Yes:
                return

        path = runtime.config_path()
        # 切换执行环境前先确认"另一套"没有在跑：否则同步会改写
        # run_meta，而另一个环境的 daemon 仍在按旧元数据写文件。
        if md_bridge.other_environment_active(cfg):
            QtWidgets.QMessageBox.warning(
                self, "另一个执行环境仍在运行",
                "检测到另一个执行环境（本机 / WSL2）里还有计算在运行。\n\n"
                "同一工作区不能同时跑两套调度器。请先在运行监控页停止当前任务，"
                "再切换执行环境并重新开始。")
            return
        config_io.save(cfg, path)
        self.current_cfg_path = path
        self.goto("p7")

        self.monitor.log.clear()
        self.monitor.append_log(f"[配置] 已保存 {path}")

        # REMD 在 Windows 上会切到 WSL2：启动前先确认目标环境真的能跑。
        # 普通本机任务不做额外探测，保持原来的即时启动。
        if md_bridge.effective_kind(cfg) == "wsl":
            res = self._run_envcheck(cfg)
            if not res.get("ok"):
                self._offer_env_install(res, cfg)
                return
            self.monitor.append_log("[环境] " + self._env_summary(res))

        ok, msg = md_bridge.sync_config(path)
        for ln in (msg or "").splitlines():
            self.monitor.append_log("[参数] " + ln)
        # 注意：ok 是"返回码"整数，0 表示成功。
        # 写成 if not ok: 会把成功（0）当成失败，导致「开始运行」永远弹
        # "参数同步失败" 而根本不启动计算。
        if ok != 0:
            QtWidgets.QMessageBox.critical(self, "参数同步失败", msg or "未知错误")
            return
        # 同步成功后再核对一次：极少数情况下（切错执行环境/工作区）mdconfig
        # 写出的 run_meta 仍是旧值，如果不提示，进度条会继续按旧重复数估算。
        try:
            meta_now = md_bridge.read_meta() or {}
            want_reps = int(cfg.get("run.replicas") or 1)
            got_reps = int(meta_now.get("replicas") or 0)
            if got_reps != want_reps:
                self.monitor.append_log(
                    "[配置] ⚠ 同步后 run_meta.replicas=%s，界面为 %s；"
                    "请检查执行环境与工作区是否指向同一目录" % (got_reps, want_reps))
        except Exception:
            pass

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
        r = QtWidgets.QMessageBox.question(
            self, "停止计算",
            "确定要停止当前计算吗？\n\n"
            "停止后会先写下检查点，下次点「开始运行」可从断点续跑。\n"
            "取消则保持当前运行状态。",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No)
        if r != QtWidgets.QMessageBox.Yes:
            self.monitor.append_log("[停止] 已取消，未执行停止操作")
            return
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

    # ---------------------------------------------------------- 执行环境
    @staticmethod
    def _env_summary(res):
        if not res.get("ok"):
            issues = res.get("issues") or ["未知原因"]
            return "未就绪：" + "；".join(str(x) for x in issues[:3])
        parts = [res.get("distro") or "本机",
                 "GROMACS %s" % (res.get("gmx_version") or "?"),
                 "MPI %s" % (res.get("mpi") or "无"),
                 "CUDA" if res.get("cuda") else "CPU"]
        return "就绪：" + " · ".join(parts)

    def _run_envcheck(self, cfg):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res = md_bridge.check_environment(cfg)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        page = self.pages.get("p5")
        if page is not None and hasattr(page, "set_environment_status"):
            page.set_environment_status(self._env_summary(res), bool(res.get("ok")))
        for x in res.get("issues") or []:
            self.monitor.append_log("[环境] [错误] " + str(x))
        for x in res.get("warnings") or []:
            self.monitor.append_log("[环境] [提醒] " + str(x))
        return res

    def _offer_env_install(self, res, cfg):
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(safe_title("REMD 运行环境未就绪"))
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setText("REMD 需要 WSL2 里的 MPI 版 GROMACS，但当前环境没有通过检测。")
        lines = ["• " + str(x) for x in (res.get("issues") or [])]
        lines += ["• " + str(x) for x in (res.get("warnings") or [])]
        lines += ["", "目标环境：%s" % (res.get("distro") or "WSL2"),
                  "可以在 WSL 的 ~/.pepease/runtime 下安装/修复，约 3–5 GB、"
                  "10–30 分钟；不会修改 Windows 原生环境。"]
        box.setInformativeText("\n".join(lines))
        btn_go = box.addButton("安装/修复 REMD 环境", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is btn_go:
            self._start_env_install(cfg)

    def check_environment(self):
        cfg = self._refresh_validation()
        res = self._run_envcheck(cfg)
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(safe_title("REMD 运行环境"))
        box.setIcon(QtWidgets.QMessageBox.Information if res.get("ok")
                    else QtWidgets.QMessageBox.Warning)
        box.setText(self._env_summary(res))
        detail = []
        if res.get("ok"):
            detail += [
                "执行环境：%s" % (res.get("distro") or "本机"),
                "Python：%s" % (res.get("python") or "—"),
                "引擎环境：%s" % (res.get("env_prefix") or "—"),
                "GROMACS：%s" % (res.get("gmx") or "—"),
                "MPI：%s" % (res.get("mpi") or "无"),
                "GPU：%s" % (res.get("nvidia") or ("CUDA" if res.get("cuda") else "CPU")),
                "工作区：%s" % ("可写" if res.get("workspace_writable") else "不可写"),
            ]
        detail += ["• " + str(x) for x in (res.get("issues") or [])]
        detail += ["• " + str(x) for x in (res.get("warnings") or [])]
        box.setInformativeText("\n".join(detail) or "（没有更多信息）")
        box.exec()

    def install_remd_env(self):
        cfg = self._refresh_validation()
        if not sys.platform.startswith("win"):
            QtWidgets.QMessageBox.information(
                self, "仅 Windows 可用",
                "WSL2 REMD 环境安装只在 Windows 主机上提供。")
            return
        if self._busy():
            QtWidgets.QMessageBox.information(
                self, "有任务在跑",
                "请等当前分析/安装任务结束，再安装 REMD 环境。")
            return
        st = md_bridge.status() or {}
        if st.get("engine") in ("running", "paused"):
            QtWidgets.QMessageBox.information(
                self, "有计算在跑",
                "当前批次仍在运行或暂停。安装/修复 REMD 环境会改动 WSL 里的 "
                "Python/GROMACS 包，请先停止计算再安装。")
            return
        r = QtWidgets.QMessageBox.question(
            self, "安装/修复 REMD 环境",
            "将在 WSL2 的 ~/.pepease/runtime 下安装：\n"
            "· Python 分析环境（psutil / numpy / MDAnalysis / mdtraj / dssp / PyMOL）\n"
            "· MPI + CUDA 版 GROMACS + OpenMPI\n\n"
            "约 3–5 GB、10–30 分钟，需要联网；不会修改 Windows 原生环境和已有项目。\n"
            "如果检测到旧项目 ~/ITIM2_MD 的可用环境，会优先复用，不重复下载。\n\n"
            "现在开始吗？",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No)
        if r != QtWidgets.QMessageBox.Yes:
            return
        self._start_env_install(cfg)

    def _start_env_install(self, cfg):
        try:
            cmd = md_bridge.install_command(cfg)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "无法安装", str(ex))
            return
        if not cmd:
            QtWidgets.QMessageBox.information(
                self, "无需安装",
                "当前执行环境不是 WSL2；请先把「运行环境」里的执行环境"
                "设为「WSL2（REMD 虚拟环境）」或「自动」。")
            return
        self.goto("p7")
        self.monitor.append_log("[环境] 开始安装/修复 WSL REMD 环境…")
        self.monitor.append_log("[环境] " + " ".join(cmd))
        self._start_stream(cmd, "环境安装", self._env_install_done)

    def _env_install_done(self, code, _status=None):
        if code == 0:
            self.monitor.append_log("[环境] 安装脚本结束；重新检测环境…")
            res = self._run_envcheck(self._refresh_validation())
            if res.get("ok"):
                self.monitor.append_log("[环境] " + self._env_summary(res))
                QtWidgets.QMessageBox.information(
                    self, "REMD 环境已就绪",
                    self._env_summary(res) + "\n\n请再次点击「开始运行」。")
            else:
                QtWidgets.QMessageBox.warning(
                    self, "环境仍不完整",
                    self._env_summary(res) + "\n\n请把监控页日志发给维护者。")
        else:
            self.monitor.append_log("[环境] 安装失败（退出码 %s）" % code)
            QtWidgets.QMessageBox.warning(
                self, "安装失败",
                "安装脚本退出码 %s。请查看运行监控页日志；常见原因：网络不可用、"
                "WSL 未安装发行版、或磁盘空间不足。" % code)

    # ---------------------------------------------------------- 运行控制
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
        if paths.is_historical():
            self.monitor.lbl_batch.setText("批次：历史 · %s" % paths.active_id())
        else:
            env_tag = "WSL2" if st.get("exec_env") == "wsl" else "本机"
            self.monitor.lbl_batch.setText(
                "批次：当前工作区（实时） · 执行环境：%s" % env_tag)
        dev, dev_sub = self._device_parts(st)
        self.monitor.lbl_dev.setText(dev)
        if hasattr(self.monitor, "lbl_dev_sub"):
            self.monitor.lbl_dev_sub.setText(dev_sub)
        self.monitor.lbl_dev.setToolTip(((st.get("gpu") or {}).get("detail") or dev_sub))

        for i, t in enumerate(tasks):
            spd = f"{t['speed']:.1f} ns/d" if t.get("speed") else (
                "测速中" if t.get("state") == "running" else "—")
            eq = t.get("equil")
            if t["state"] == "equilibration" and eq:
                # 预平衡阶段生产进度必然是 0，显示 NVT/NPT 的 ps 才有意义；
                # REMD 再带上当前温度与已准备副本数。
                prog = f"{eq['phase']} {eq['ps']:.0f} / {eq['total_ps']:.0f} ps"
                if eq.get("temp"):
                    prog += (f"（{eq['temp']}，{eq.get('prepared', 0)}/"
                             f"{eq.get('replicas', 0)} 温度）")
            else:
                prog = f"{t['ns']:.2f} / {t['total_ns']:g} ns"
            self.monitor.update_task(
                i,
                cond=t.get("cond") or t.get("label") or t.get("slug") or "",
                kind=_KIND_CN.get(t.get("kind"), t.get("kind") or "—"),
                rep=f"#{t['rep']}",
                status=self._STATE_CN.get(t["state"], t["state"]),
                progress=prog,
                speed=spd,
                eta=(t.get("eta_text", "—") if t.get("speed") or t.get("state") != "running"
                     else "测速中"))

        force_tasks = [t for t in tasks if t.get("kind") == "constant_force"]
        if force_tasks:
            n_done = sum(1 for t in force_tasks if t.get("state") == "done")
            active = [t for t in force_tasks if t.get("state") in ("running", "equilibration")]
            cur = active[0] if active else (force_tasks[0] if len(force_tasks) == n_done else None)
            if cur is not None:
                self.monitor.lbl_force.setText(
                    "力扫描：当前 %.4g pN（%s） · 已完成 %d/%d 条" % (
                        float(cur.get("force_pN") or 0),
                        cur.get("cond") or cur.get("label") or "",
                        n_done, len(force_tasks)))
            else:
                self.monitor.lbl_force.setText(
                    "力扫描：已完成 %d/%d 条" % (n_done, len(force_tasks)))
        else:
            self.monitor.lbl_force.setText("力扫描：本批次没有恒力条件")

        s = st.get("summary", {})
        pct = int(s.get("pct", 0))
        self.monitor.prog.setValue(pct)
        if hasattr(self.monitor, "tile_prog"):
            self.monitor.tile_prog.set_value(f"{pct}%",
                                             f"{s.get('total_ns_done', 0):.1f} / "
                                             f"{s.get('total_ns_all', 0):g} ns")
        if hasattr(self.monitor, "tile_state"):
            self.monitor.tile_state.set_sub(
                f"{s.get('n_done', 0)} / {s.get('n_total', 0)} 条完成")
        if hasattr(self.monitor, "tile_time"):
            done_all = (s.get("n_total") or 0) and s.get("n_done", 0) >= s["n_total"]
            self.monitor.tile_time.set_value(
                "已完成" if done_all else (s.get("remain_text") or "—"),
                ("全部轨迹跑完" if done_all else
                 "已运行 " + (s.get("elapsed_text") or "0 分")))
        extra = f"   合计 {s['speed_sum_ns_day']} ns/d" if s.get("speed_sum_ns_day") else ""
        self.monitor.lbl_prog_val.setText(
            f"{s.get('total_ns_done', 0):.1f}/{s.get('total_ns_all', 0):g} ns "
            f"({s.get('pct', 0):.1f}%){extra}")
        self.monitor.lbl_time.setText(self._time_line(st))
        self.monitor.lbl_time.setToolTip(self._time_tooltip(st))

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
    def _device_parts(st):
        """把 GPU 状态拆成「大数字 + 副标题」，给监控页的统计块用。"""
        g = st.get("gpu") or {}
        if not (g.get("available") or g.get("gmx")):
            return "未检测", "CPU / GPU 未识别"
        if not g.get("available"):
            return "CPU", "不使用 GPU（CPU 模式）"
        name = str(g.get("device") or "GPU")
        u = g.get("usage")
        if u:
            sub = (f"利用率 {u['util_pct']:.0f}% · "
                   f"显存 {u['mem_used_mb'] / 1024:.1f}/{u['mem_total_mb'] / 1024:.1f} GB")
        else:
            sub = "CUDA 已启用"
        return name, sub

    @staticmethod
    def _device_line(st):
        """监控页那一行「设备: …」：CPU / GPU 型号 + 利用率 + 显存。"""
        dev, sub = MainWindow._device_parts(st)
        return (dev + " · " + sub) if sub else dev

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

    def _config_sync_note(self, st):
        """界面当前参数与进度快照不一致时，明确提示用户尚未同步。"""
        s = st.get("summary", {}) or {}
        try:
            ui_reps = int(self.collect().get("run.replicas", 0) or 0)
        except Exception:
            ui_reps = 0
        try:
            meta_reps = int(s.get("replicas")) if s.get("replicas") is not None else 0
        except (TypeError, ValueError):
            meta_reps = 0
        reasons = list(st.get("config_stale_reasons") or [])
        if (not reasons and s.get("n_total") and ui_reps and meta_reps
                and ui_reps != meta_reps):
            reasons.append("重复次数：界面当前 %d，进度快照 %d" % (ui_reps, meta_reps))
        if not reasons:
            return ""
        extra = ""
        if meta_reps:
            extra = "（当前进度按已同步批次 %d 次重复估算）" % meta_reps
        return ("⚠ 参数已修改、尚未同步到运行批次：" + "；".join(str(x) for x in reasons[:2])
                + extra + "；点「开始运行」后更新")

    def _time_line(self, st):
        """「已运行 / 预计剩余」那一行的文案"""
        s = st.get("summary", {}) or {}
        eng = st.get("engine", "stopped")
        total, done = int(s.get("n_total") or 0), int(s.get("n_done") or 0)
        complete = total > 0 and done >= total
        bits = []
        if complete:
            bits.append("✓ 全部完成")
        elif eng == "paused":
            bits.append("‖ 已暂停")
        elif eng == "stopped" and (s.get("total_ns_done") or 0) > 0:
            bits.append("■ 已停止")

        if (s.get("elapsed_s") or 0) > 0:
            bits.append(f"已运行 {s.get('elapsed_text', '—')}")
            if (s.get("paused_s") or 0) >= 60:
                bits.append(f"其中暂停 {self._human_dur(s['paused_s'])}")
        elif eng == "running":
            bits.append("已运行 刚开始")

        if not complete:
            if s.get("remain_text", "—") != "—":
                short = s.get("estimate_breakdown_short") or ""
                bits.append(f"预计剩余 {s['remain_text']}" + (f"（{short}）" if short else ""))
                if eng == "running" and s.get("eta_text", "—") != "—":
                    bits.append(f"预计 {s['eta_text']} 完成")
                if s.get("estimate_phase") in ("system", "em", "equil") and s.get("estimate_note"):
                    bits.append(s["estimate_note"])
            elif eng == "running":
                bits.append("预计剩余 正在估算…")
        note = self._config_sync_note(st)
        if note:
            bits.append(note)
        return " · ".join(bits)

    def _time_tooltip(self, st):
        """把全流程估算的明细放进鼠标悬停提示。"""
        s = st.get("summary", {}) or {}
        bd = s.get("estimate_breakdown") or {}
        if not bd:
            return "「预计剩余」目前还没有足够信息估算；开始运行后会自动更新。"
        lines = ["「预计剩余」= 建模/EM + NVT/NPT 预平衡 + 生产轨迹的合计值："]
        lines.append(f"· 建模 / 能量最小化：{self._human_dur(bd.get('system_s', 0))}")
        lines.append(f"· NVT/NPT 预平衡：{self._human_dur(bd.get('equil_s', 0))}")
        lines.append(f"· 生产轨迹：{self._human_dur(bd.get('prod_s', 0))}")
        lines.append(f"· 合计：{self._human_dur(bd.get('total_s', 0))}")
        if s.get("estimate_note"):
            lines.append("")
            lines.append(s["estimate_note"])
        lines.append("")
        lines.append("生产阶段会按实测 ns/day 自动修正；暂停/续跑后会重新计算。")
        return "\n".join(lines)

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
                with open(p, encoding="utf-8", errors="replace") as f:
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
        """把当前批次（或历史批次）的分析结果刷到第 8 页。"""
        try:
            self.result.set_batches(paths.list_batches(), paths.active_id())
        except Exception:
            pass
        d = exporters.data_dir()
        tags = exporters.analysis_tags()
        self.result.set_conditions(tags or [])
        self.result.charts.refresh(d, tags)

        # 先展示实际批次来源；即使还没跑分析，也要让用户知道当前结果属于哪一批。
        try:
            _, provenance = report_mod.actual_summary(d, current_engine=self.collect())
            self.result.set_provenance(provenance)
        except Exception:
            self.result.set_provenance({
                "状态": "读取 run_meta / manifest 失败；请检查 04_md 与 02_structure"})

        # 关键数字总览
        try:
            rows = results.summary_rows(tags)
        except Exception:
            rows = []
        brief = (f"已分析 {len(tags)} 条轨迹：{'、'.join(tags)}　（数据目录 05_analysis/data）"
                 if tags else "")
        self.result.set_overview(rows, brief)
        try:
            self.result.set_extras(self._extras_rows(tags))
        except Exception:
            self.result.set_extras([])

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
        """后台跑收尾流水线（分析 + 生产段 QC + 附属产物），回显到监控页日志。"""
        if self._busy():
            QtWidgets.QMessageBox.information(self, "分析进行中",
                                              "上一轮分析还没结束，请稍候。")
            return
        if paths.is_historical():
            QtWidgets.QMessageBox.information(
                self, "当前在看历史批次",
                "历史批次是只读归档结果；请先在「结果与报告」页切回"
                "「当前工作区（实时）」，再运行分析/一键收尾。")
            return
        # 分析参数（丢弃平衡段/抽帧步长/原子对/开关）存在 config.yaml 里，
        # 收尾流水线会把它刷新到 04_md/analysis.json；这里先确保界面当前值落盘，
        # 否则改了第 6 页参数直接点一键收尾仍会用旧 analysis.json。
        try:
            cfg = self._refresh_validation()
            config_io.save(cfg, runtime.config_path())
        except Exception as ex:
            QtWidgets.QMessageBox.critical(
                self, "保存分析参数失败", "无法写入 config.yaml：\n%s" % ex)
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
        """按当前界面参数重建 03_system（默认按需；可选强制从零重建）。"""
        if self._busy():
            QtWidgets.QMessageBox.information(self, "有任务在跑", "先等当前任务结束。")
            return
        st = md_bridge.status() or {}
        if st.get("engine") in ("running", "paused"):
            QtWidgets.QMessageBox.information(
                self, "有计算在跑",
                "检测到后台还有计算任务正在运行或暂停。\n\n"
                "请先点「停止」并等它写完检查点，再执行「重建任务」。\n"
                "这样不会把正在使用的轨迹归档掉。")
            return
        cfg = self._refresh_validation()
        path = self.current_cfg_path or runtime.config_path()
        self.current_cfg_path = path
        config_io.save(cfg, path)
        ok, msg = md_bridge.sync_config(path)
        for ln in (msg or "").splitlines():
            self.monitor.append_log("[参数] " + ln)
        if ok != 0:
            QtWidgets.QMessageBox.critical(self, "参数同步失败", msg or "未知错误")
            return
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(safe_title("重建任务"))
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setText("用当前界面参数重建分子体系？")
        box.setInformativeText(
            "会依次执行：建模 → 拓扑 → 加盒 → 溶剂化 → 加离子 → 能量最小化。\n\n"
            "默认会自动判断：\n"
            "· 参数没变：直接跳过，不重复建模；\n"
            "· 体系参数变了：自动归档旧轨迹，按新参数重建并从头计算；\n"
            "· 只改了 EM 参数：只重跑能量最小化，保留已有轨迹。\n\n"
            "如果参数没变但你想从零重跑，勾选下面的“强制从零重建”。")
        force_box = QtWidgets.QCheckBox("强制从零重建（归档现有轨迹，慎用）")
        box.setCheckBox(force_box)
        btn_go = box.addButton("开始重建", QtWidgets.QMessageBox.YesRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is not btn_go:
            self.monitor.append_log("[体系] 已取消，未做任何改动。")
            return
        force = force_box.isChecked()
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
            mark = "✓" if c["pass"] else "×"
            self.monitor.append_log(
                f"[检查] {mark} {c['name']}: {c['value']:g} {c.get('unit','')}"
                f"（期望 {c['want']}；{c.get('note','')}）")
            lines.append(f"{mark} {c['name']}：{c['value']:g} {c.get('unit','')}\n"
                         f"    期望 {c['want']}\n    {c.get('note','')}")
        ok = res.get("ok")
        self.monitor.append_log("[检查] 结论：" + ("正常，可以继续" if ok else "有项目超出范围"))
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(safe_title("平衡质量检查"))
        box.setIcon(QtWidgets.QMessageBox.Information if ok
                    else QtWidgets.QMessageBox.Warning)
        box.setText("平衡正常 ✓" if ok else "有项目超出合理范围 ⚠")
        box.setInformativeText("\n\n".join(lines) or "（没有可判断的项目）")
        box.exec()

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
        report_path = self._auto_write_report() if code == 0 else None
        self._refresh_results()
        if code == 0:
            self.monitor.append_log("[分析] 完成，结果已写入 05_analysis/data")
            msg = "结果已写入 05_analysis/data，第 8 页表格已更新。"
            if report_path:
                msg += f"\n\n分析报告已自动生成：\n{report_path}"
            QtWidgets.QMessageBox.information(
                self, "分析完成", msg)
        else:
            self.monitor.append_log(f"[分析] 结束，但有失败（退出码 {code}），请看上方日志")

    def _auto_write_report(self):
        """分析完成后自动生成报告（不再要求用户再点一次「生成分析报告」）。"""
        try:
            if not exporters.analysis_tags():
                return None
            cfg = self._refresh_validation()
            eng0 = config_io.to_engine(cfg)
            # 用 paths.base() 统一当前工作区/历史批次；不能拿 project.workdir
            # 拼路径，否则切到历史批次后报告会读当前工作区的旧 QC。
            adir = exporters.data_dir()
            proj, summary = report_mod.actual_summary(adir, current_engine=eng0)
            out = os.path.join(paths.report_dir(),
                               f"{proj}_分析报告_{time.strftime('%Y%m%d_%H%M%S')}.md")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            report_mod.build_report(adir, summary, out, title=f"{proj} · 分子动力学模拟分析报告")
            self.monitor.append_log(f"[报告] 已自动生成 {out}")
            return out
        except Exception as ex:
            self.monitor.append_log(f"[报告] 自动生成失败：{ex}")
            return None

    def _extras_rows(self, tags):
        import pandas as pd
        d = exporters.data_dir()
        rows = []
        for t in tags or []:
            r = {"tag": t, "hbond": "—", "salt": "—", "cluster": "—", "estat": "—"}
            p = os.path.join(d, t + "_hbond_perframe.csv")
            if os.path.exists(p):
                try:
                    r["hbond"] = "%.2f" % pd.read_csv(p)["n_hbond"].mean()
                except Exception:
                    pass
            p = os.path.join(d, t + "_saltbridge_perframe.csv")
            if os.path.exists(p):
                try:
                    r["salt"] = "%.2f" % pd.read_csv(p)["n_saltbridge"].mean()
                except Exception:
                    pass
            p = os.path.join(d, t + "_cluster_summary.csv")
            if os.path.exists(p):
                try:
                    r["cluster"] = "%d 簇" % len(pd.read_csv(p))
                except Exception:
                    pass
            p = os.path.join(d, t + "_electrostatics_perres.csv")
            if os.path.exists(p):
                try:
                    v = pd.read_csv(p)["potential_kcal_mol_e"]
                    r["estat"] = "%.2f–%.2f" % (v.min(), v.max())
                except Exception:
                    pass
            rows.append(r)
        return rows

    def switch_batch(self, run_id):
        paths.set_batch(run_id or None)
        self._refresh_results()
        self.monitor.append_log("[批次] 切换到 %s" % (run_id or "当前工作区"))

    def do_archive_batch(self):
        if paths.is_historical():
            QtWidgets.QMessageBox.information(
                self, "当前在看历史批次",
                "请先切换到「当前工作区」，再归档。")
            return
        label = str(self._refresh_validation().get("run.label", "") or "").strip()
        try:
            tools = runtime.tools_dir()
            if tools not in sys.path:
                sys.path.insert(0, tools)
            import runstore
            m = runstore.archive(md_bridge.root(), label=label,
                                 note="界面归档", clear=False)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "归档失败", str(e))
            return
        self.monitor.append_log("[批次] 已归档 %s" % m.get("run_id"))
        self._refresh_results()
        QtWidgets.QMessageBox.information(
            self, "已归档", "批次 %s 已保存到 runs/。\n当前结果没有删除。"
            % m.get("run_id"))

    def do_new_batch(self):
        if paths.is_historical():
            QtWidgets.QMessageBox.information(self, "先切回当前工作区", "请先切换到当前工作区。")
            return
        st = md_bridge.status() or {}
        if st.get("engine") in ("running", "paused"):
            QtWidgets.QMessageBox.warning(self, "有计算在跑",
                "请先停止计算，再新建批次。")
            return
        r = QtWidgets.QMessageBox.question(
            self, "新建批次",
            "会先把当前 03_system/04_md/05_analysis/06_figures/07_report 归档到 runs/，"
            "然后清空工作区里的结果（保留 mdp 与脚本）。\n\n"
            "旧数据已经复制保存，不会丢失。继续吗？",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No)
        if r != QtWidgets.QMessageBox.Yes:
            return
        label = str(self._refresh_validation().get("run.label", "") or "").strip()
        try:
            tools = runtime.tools_dir()
            if tools not in sys.path:
                sys.path.insert(0, tools)
            import runstore
            m = runstore.archive(md_bridge.root(), label=label,
                                 note="界面新建批次", clear=True)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "新建批次失败", str(e))
            return
        self.monitor.append_log("[批次] 新建 %s，工作区已清空" % m.get("run_id"))
        self._refresh_results()
        QtWidgets.QMessageBox.information(
            self, "已新建批次", "批次 %s 已归档，工作区已清空。\n"
            "现在可以改参数并重新运行。" % m.get("run_id"))

    def export_excel(self):
        tags = exporters.analysis_tags()
        if not tags:
            QtWidgets.QMessageBox.information(self, "还没有分析数据",
                                               "请先点「一键收尾」运行分析。")
            return
        default = os.path.join(exporters.paths.report_dir(),
                               "ITIM2_结果表_%s.xlsx" % time.strftime("%Y%m%d_%H%M"))
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出 Excel", default, "Excel (*.xlsx)")
        if not p:
            return
        try:
            path, n = exporters.export_excel(p, tags)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导出失败", str(e))
            return
        self.monitor.append_log("[导出] Excel %d 个 sheet -> %s" % (n, path))
        QtWidgets.QMessageBox.information(self, "已导出",
                                          "%d 个工作表\n\n%s" % (n, path))

    def export_md(self):
        tags = exporters.analysis_tags()
        if not tags:
            QtWidgets.QMessageBox.information(self, "还没有分析数据",
                                               "请先点「一键收尾」运行分析。")
            return
        default = os.path.join(exporters.paths.report_dir(),
                               "ITIM2_数据表_%s.md" % time.strftime("%Y%m%d_%H%M"))
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出 Markdown 表", default, "Markdown (*.md)")
        if not p:
            return
        try:
            path = exporters.export_markdown_tables(p, tags)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导出失败", str(e))
            return
        self.monitor.append_log("[导出] Markdown -> %s" % path)
        QtWidgets.QMessageBox.information(self, "已导出", path)

    def export_zip(self):
        tags = exporters.analysis_tags()
        if not tags:
            QtWidgets.QMessageBox.information(self, "还没有分析数据",
                                               "请先点「一键收尾」运行分析。")
            return
        default = os.path.join(exporters.paths.report_dir(),
                               "ITIM2_完整结果包_%s.zip" % time.strftime("%Y%m%d_%H%M"))
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出完整结果包", default, "ZIP (*.zip)")
        if not p:
            return
        try:
            path = exporters.export_bundle(p, tags)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导出失败", str(e))
            return
        self.monitor.append_log("[导出] ZIP -> %s" % path)
        QtWidgets.QMessageBox.information(self, "已导出", path)

    def export_csv(self):
        if not exporters.analysis_tags():
            r = QtWidgets.QMessageBox.question(
                self, "还没有分析数据",
                "05_analysis/data 里还没有距离数据，导出会是空的。\n\n现在运行分析吗？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if r == QtWidgets.QMessageBox.Yes:
                self.run_analysis()
            return
        default = os.path.join(exporters.paths.report_dir(),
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
        adir = exporters.data_dir()
        proj, summary = report_mod.actual_summary(adir, current_engine=eng0)
        out = os.path.join(paths.report_dir(),
                           f"{proj}_分析报告_{time.strftime('%Y%m%d_%H%M')}.md")
        os.makedirs(os.path.dirname(out), exist_ok=True)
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
        try:
            self._refresh_results()
        except Exception:
            pass
        QtWidgets.QMessageBox.information(self, "报告已生成", out)


def _log_gui_error(text):
    d = runtime.logs_dir()
    with open(os.path.join(d, "gui_errors.log"), "a", encoding="utf-8") as f:
        f.write("\n===== %s =====\n%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))


def install_excepthook():
    """把槽函数里没接住的异常变成"看得见的报错"，而不是让整个界面凭空消失。

    PyQt5（v1.x）时代：槽里抛出未捕获异常 → 打印 traceback → 调 qFatal() → abort，
    用户只看到"「肽省心」意外退出"。PySide6（v2.0 起）默认不再 abort，但异常
    只打印到 stderr——双击启动的用户照样什么都看不见。所以这里仍然接管
    sys.excepthook：既写日志又弹中文提示框（弹框延后到事件循环空闲时，
    避免在深递归的残余栈上开窗口）。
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
    gui_dir = runtime.gui_dir()
    cands = [runtime.resource_path("08_gui", "build", "icon", "AppIcon.icns"),
             runtime.resource_path("08_gui", "build", "icon", "AppIcon_1024.png"),
             os.path.join(gui_dir, "build", "icon", "AppIcon.icns"),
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
    # 启动前先恢复上次保存的界面字体缩放（设置 → 字体大小）
    theme.set_font_scale(ui_settings.get_font_scale())
    family = apply_ui_font(app)   # 必须在 QApplication 之后、创建窗口之前
    if not font_supports_chinese(family):
        print("[font] 当前字体缺少中文字形：%s" % family, file=sys.stderr)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    # macOS 上 QApplication 的图标就是 Dock 图标。
    # 不加这一句，从 .app 双击启动时活动程序坞会显示一个通用图标。
    _icon = app_icon_path()
    if _icon:
        app.setWindowIcon(QtGui.QIcon(_icon))
    w = MainWindow(); w.show()
    sys.exit(app.exec())
