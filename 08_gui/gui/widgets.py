# -*- coding: utf-8 -*-
"""可复用控件：ⓘ 提示图标、参数行、卡片、可增删表格、校验面板"""
from .qt_compat import QtCore, QtGui, QtWidgets
from .qt_compat import Qt
from . import schema, APP_NAME, APP_CATEGORY, APP_SLOGAN, build_stamp
from .theme import LEVEL_COLOR, scaled_px, scaled_qss, scaled_row_px
from .titlefix import safe_title


NAV_SUBTITLE_ROLE = Qt.UserRole + 1


class NavItemDelegate(QtWidgets.QStyledItemDelegate):
    """左侧步骤导航的绘制委托：只改外观，选中与切页仍由 QListWidget 负责。"""

    ROW_HEIGHT = 52
    SECTION_HEIGHT = 34

    def sizeHint(self, option, index):
        # 行高随界面字体缩放（设置里改字号时与 QSS 保持同一比例）
        if index.data(Qt.UserRole) is None:
            return QtCore.QSize(0, scaled_px(self.SECTION_HEIGHT))
        return QtCore.QSize(0, scaled_px(self.ROW_HEIGHT))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

        rect = option.rect
        step = index.data(Qt.UserRole)
        text = str(index.data(Qt.DisplayRole) or "")
        if step is None:
            self._paint_section(painter, rect, text)
            painter.restore()
            return

        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        hovered = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        row = QtCore.QRectF(rect.adjusted(10, 3, -10, -3))

        if selected:
            grad = QtGui.QLinearGradient(row.topLeft(), row.topRight())
            grad.setColorAt(0.0, QtGui.QColor("#edf4ff"))
            grad.setColorAt(1.0, QtGui.QColor("#f8fbff"))
            painter.setPen(QtGui.QPen(QtGui.QColor("#dbeafe"), 1))
            painter.setBrush(grad)
            painter.drawRoundedRect(row, 10, 10)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor("#2563eb"))
            accent = QtCore.QRectF(row.left() + 1.5, row.center().y() - 10, 3, 20)
            painter.drawRoundedRect(accent, 1.5, 1.5)
        elif hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor("#f8fafc"))
            painter.drawRoundedRect(row, 10, 10)

        badge = QtCore.QRectF(row.left() + 10, row.center().y() - 13, 26, 26)
        if selected:
            badge_color, number_color = QtGui.QColor("#2563eb"), QtGui.QColor("#ffffff")
        elif hovered:
            badge_color, number_color = QtGui.QColor("#e8eef8"), QtGui.QColor("#475569")
        else:
            badge_color, number_color = QtGui.QColor("#f1f5f9"), QtGui.QColor("#64748b")
        painter.setPen(Qt.NoPen)
        painter.setBrush(badge_color)
        painter.drawRoundedRect(badge, 8, 8)

        parts = text.split(None, 1)
        number = parts[0] if len(parts) == 2 and parts[0].isdigit() else str(int(step) + 1)
        title = parts[1] if len(parts) == 2 and parts[0].isdigit() else text

        number_font = QtGui.QFont(option.font)
        number_font.setPixelSize(scaled_px(11))
        number_font.setBold(True)
        painter.setFont(number_font)
        painter.setPen(number_color)
        painter.drawText(badge.toRect(), Qt.AlignCenter, number)

        subtitle = str(index.data(NAV_SUBTITLE_ROLE) or "")
        label_x = badge.right() + 11
        text_width = max(10.0, row.right() - label_x - 10)

        title_font = QtGui.QFont(option.font)
        title_font.setPixelSize(scaled_px(13))
        title_font.setWeight(QtGui.QFont.DemiBold if selected else QtGui.QFont.Normal)
        painter.setFont(title_font)
        painter.setPen(QtGui.QColor("#1d4ed8") if selected else QtGui.QColor("#334155"))
        title_fm = QtGui.QFontMetrics(title_font)
        title_text = title_fm.elidedText(title, Qt.ElideRight, int(text_width))

        if subtitle:
            painter.drawText(
                QtCore.QRect(int(label_x), int(row.top() + 8), int(text_width), 18),
                Qt.AlignLeft | Qt.AlignVCenter, title_text)

            subtitle_font = QtGui.QFont(option.font)
            subtitle_font.setPixelSize(scaled_px(10))
            painter.setFont(subtitle_font)
            painter.setPen(QtGui.QColor("#5b7fc7") if selected else QtGui.QColor("#94a3b8"))
            subtitle_fm = QtGui.QFontMetrics(subtitle_font)
            subtitle_text = subtitle_fm.elidedText(subtitle, Qt.ElideRight, int(text_width))
            painter.drawText(
                QtCore.QRect(int(label_x), int(row.top() + 27), int(text_width), 14),
                Qt.AlignLeft | Qt.AlignVCenter, subtitle_text)
        else:
            painter.drawText(
                QtCore.QRect(int(label_x), int(row.top()), int(text_width), int(row.height())),
                Qt.AlignLeft | Qt.AlignVCenter, title_text)

        painter.restore()

    def _paint_section(self, painter, rect, text):
        font = QtGui.QFont(painter.font())
        font.setPixelSize(scaled_px(10))
        font.setBold(True)
        font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1.1)
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#94a3b8"))

        center_y = rect.center().y() + 1
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor("#cbd5e1"))
        painter.drawEllipse(QtCore.QRectF(12, center_y - 2, 4, 4))

        painter.setPen(QtGui.QColor("#94a3b8"))
        text_x = 23
        fm = QtGui.QFontMetricsF(font)
        painter.drawText(
            QtCore.QRectF(text_x, rect.top(), rect.width() - text_x, rect.height()),
            Qt.AlignLeft | Qt.AlignVCenter, text)

        line_x = text_x + fm.horizontalAdvance(text) + 10
        if line_x < rect.right() - 14:
            painter.setPen(QtGui.QPen(QtGui.QColor("#eef2f7"), 1))
            painter.drawLine(QtCore.QPointF(line_x, rect.center().y()),
                             QtCore.QPointF(rect.right() - 14, rect.center().y()))


# =====================================================================
# ⓘ 提示图标  ——  点击弹出该参数的完整中文说明
# =====================================================================
class InfoDialog(QtWidgets.QDialog):
    def __init__(self, field: schema.Field, parent=None):
        super().__init__(parent)
        self.setWindowTitle(safe_title(f"参数说明 · {field.label}"))
        self.setMinimumWidth(scaled_px(460))
        self.setStyleSheet(scaled_qss("""
            QDialog { background:#ffffff; }
            QLabel#T  { font-size:16px; font-weight:700; color:#0f172a; }
            QLabel#K  { font-size:11.5px; font-weight:700; color:#2563eb; padding-top:10px; }
            QLabel#V  { font-size:13px;   color:#334155; line-height:1.7; }
            QLabel#KV { font-size:13px;   color:#334155; }
            QLabel#Sec{ font-size:11.5px; color:#94a3b8; }
        """))
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(4)

        t = QtWidgets.QLabel(f"{field.label}")
        t.setObjectName("T"); lay.addWidget(t)
        k = QtWidgets.QLabel(f"参数键：{field.key}")
        k.setObjectName("Sec"); lay.addWidget(k)
        lay.addSpacing(10)

        def block(title, text):
            if not text:
                return
            lb = QtWidgets.QLabel(title); lb.setObjectName("K"); lay.addWidget(lb)
            v = QtWidgets.QLabel(text); v.setObjectName("V")
            v.setWordWrap(True); v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(v)

        block("这是什么", field.what)
        block("怎么选 / 注意事项", field.how)
        if field.recommended:
            block("推荐值", field.recommended)

        rng = "—"
        if field.vmin is not None and field.vmax is not None:
            rng = f"{field.vmin} ～ {field.vmax}" + (f" {field.unit}" if field.unit else "")
        elif field.options:
            rng = " / ".join(field.options)
        block("可取值范围", rng)

        dflt = field.default
        if isinstance(dflt, bool):
            dflt = "是" if dflt else "否"
        elif isinstance(dflt, list):
            dflt = "、".join(map(str, dflt))
        block("默认值", f"{dflt}" + (f" {field.unit}" if field.unit else ""))

        lay.addSpacing(12)
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        btns.button(QtWidgets.QDialogButtonBox.Ok).setText("知道了")
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)
        self.setMinimumWidth(scaled_px(540))
        self.adjustSize()


class AboutDialog(QtWidgets.QDialog):
    """「关于」弹窗：系统名称、标语、版本号与打包时间。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(safe_title(f"关于 {APP_NAME}"))
        self.setFixedWidth(scaled_px(460))
        self.setStyleSheet(scaled_qss("""
            QDialog { background:#ffffff; }
            QLabel#AboutMark  { background:#2563eb; color:#ffffff; border-radius:14px;
                                font-size:24px; font-weight:700; }
            QLabel#AboutName  { font-size:24px; font-weight:700; color:#0f172a; }
            QLabel#AboutCat   { font-size:12px; color:#64748b; }
            QLabel#AboutSlogan{ font-size:14px; color:#1e3a8a; background:#eff6ff;
                                border:1px solid #dbeafe; border-radius:10px;
                                padding:12px 14px; }
            QLabel#AboutKey   { font-size:12px; color:#94a3b8; }
            QLabel#AboutVer   { font-size:13px; color:#334155; font-weight:600; }
        """))

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(14)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(14)
        mark = QtWidgets.QLabel("肽")
        mark.setObjectName("AboutMark")
        mark.setFixedSize(56, 56)
        mark.setAlignment(Qt.AlignCenter)
        head.addWidget(mark)

        names = QtWidgets.QVBoxLayout()
        names.setSpacing(2)
        name = QtWidgets.QLabel(APP_NAME)
        name.setObjectName("AboutName")
        cat = QtWidgets.QLabel(APP_CATEGORY)
        cat.setObjectName("AboutCat")
        names.addWidget(name)
        names.addWidget(cat)
        head.addLayout(names, 1)
        lay.addLayout(head)

        slogan = QtWidgets.QLabel(APP_SLOGAN)
        slogan.setObjectName("AboutSlogan")
        slogan.setWordWrap(True)
        slogan.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(slogan)

        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.HLine)
        line.setStyleSheet("QFrame { color:#eef1f5; }")
        lay.addWidget(line)

        meta = QtWidgets.QHBoxLayout()
        key = QtWidgets.QLabel("版本号")
        key.setObjectName("AboutKey")
        ver = QtWidgets.QLabel(build_stamp.version_label())
        ver.setObjectName("AboutVer")
        ver.setTextInteractionFlags(Qt.TextSelectableByMouse)
        meta.addWidget(key)
        meta.addWidget(ver)
        meta.addStretch(1)
        lay.addLayout(meta)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        btns.button(QtWidgets.QDialogButtonBox.Ok).setText("知道了")
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)


class SettingsDialog(QtWidgets.QDialog):
    """「设置」弹窗：调整界面字体大小，滑动实时预览，确定后由主窗口应用。"""

    def __init__(self, parent=None, current_scale=1.0):
        super().__init__(parent)
        from .theme import BASE_FONT_PX, SCALE_MAX, SCALE_MIN, clamp_font_scale
        self.setWindowTitle(safe_title(f"{APP_NAME} · 界面设置"))
        self.setFixedWidth(scaled_px(430))
        self.setStyleSheet(scaled_qss("""
            QDialog { background:#ffffff; }
            QLabel#DlgTitle { font-size:16px; font-weight:700; color:#0f172a; }
            QLabel#DlgSub   { font-size:12px; color:#94a3b8; }
            QLabel#ScaleValue { font-size:15px; font-weight:700; color:#2563eb; }
            QLabel#ScaleCalc { font-size:12px; color:#64748b; }
        """))
        self.result_scale = clamp_font_scale(current_scale)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 16)
        lay.setSpacing(12)

        title = QtWidgets.QLabel("界面设置")
        title.setObjectName("DlgTitle")
        lay.addWidget(title)
        sub = QtWidgets.QLabel(
            "调整整个界面的字体大小，布局随字号自适应；\n"
            "设置会记住，下次打开仍是所选大小。")
        sub.setObjectName("DlgSub")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(10)
        cap = QtWidgets.QLabel("字体大小")
        row.addWidget(cap)
        self.slider = QtWidgets.QSlider(Qt.Horizontal)
        self.slider.setRange(int(SCALE_MIN * 100), int(SCALE_MAX * 100))
        self.slider.setSingleStep(5)
        self.slider.setPageStep(10)
        self.slider.setTickPosition(QtWidgets.QSlider.TicksBelow)
        self.slider.setTickInterval(5)
        self.slider.setValue(int(round(self.result_scale * 100)))
        row.addWidget(self.slider, 1)
        self.val = QtWidgets.QLabel("")
        self.val.setObjectName("ScaleValue")
        self.val.setMinimumWidth(52)
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.val)
        lay.addLayout(row)

        self.calc = QtWidgets.QLabel("")
        self.calc.setObjectName("ScaleCalc")
        lay.addWidget(self.calc)

        self.preview = QtWidgets.QLabel(
            "预览：序列 TVYSEIRKVDP　生产 100 ns　✓ 参数检查通过")
        self.preview.setWordWrap(True)
        self.preview.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.preview.setMinimumHeight(scaled_px(64))
        lay.addWidget(self.preview)

        bottom = QtWidgets.QHBoxLayout()
        btn_restore = QtWidgets.QPushButton("恢复标准")
        btn_restore.clicked.connect(lambda: self.slider.setValue(100))
        bottom.addWidget(btn_restore)
        bottom.addStretch(1)
        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.button(QtWidgets.QDialogButtonBox.Ok).setText("应用")
        btns.button(QtWidgets.QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        bottom.addWidget(btns)
        lay.addLayout(bottom)

        self.slider.valueChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        from .theme import BASE_FONT_PX
        v = self.slider.value()
        s = v / 100.0
        self.val.setText("%d%%" % v)
        self.calc.setText("基准字号 %dpx → %.1fpx；界面间距与控件同步放大"
                          % (BASE_FONT_PX, BASE_FONT_PX * s))
        self.preview.setStyleSheet(
            "QLabel { font-size:%.1fpx; color:#0f172a; background:#f8fafc;"
            "border:1px dashed #dbe3ec; border-radius:10px; padding:12px; }"
            % (BASE_FONT_PX * s))

    def _accept(self):
        from .theme import clamp_font_scale
        self.result_scale = clamp_font_scale(self.slider.value() / 100.0)
        self.accept()


class InfoIcon(QtWidgets.QToolButton):
    """ⓘ 图标：鼠标悬停显示摘要，点击弹出完整说明。"""
    def __init__(self, field: schema.Field, parent=None):
        super().__init__(parent)
        self.field = field
        self.setText("ⓘ")
        self.setObjectName("InfoIcon")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(17, 17)
        self.setToolTip(f"<b>{field.label}</b><br>{field.desc}<br><i>点击查看完整说明</i>")
        self.clicked.connect(self._show)

    def _show(self):
        dlg = InfoDialog(self.field, self.window())
        dlg.exec()


class ConditionKindsDialog(QtWidgets.QDialog):
    """三种力学条件的解释弹窗：定义、例子、要填的列和注意事项。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(safe_title("力学条件类型说明"))
        self.resize(760, 620)
        self.setMinimumSize(640, 460)
        self.setStyleSheet("""
            QDialog { background:#ffffff; }
            QTextBrowser { background:#ffffff; border:none; padding:2px; }
        """)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)

        self.viewer = QtWidgets.QTextBrowser()
        self.viewer.setOpenExternalLinks(False)
        self.viewer.setHtml(self._html())
        lay.addWidget(self.viewer, 1)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        btns.button(QtWidgets.QDialogButtonBox.Ok).setText("知道了")
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)

    @staticmethod
    def _html():
        blocks = []
        for i, item in enumerate(schema.CONDITION_KIND_HELP, 1):
            blocks.append(f"""
                <div style="margin:0 0 14px 0; padding:14px 16px;
                            background:#f8fbff; border:1px solid #dbeafe;">
                  <div style="font-size:16px; font-weight:700; color:#0f172a;">
                    {i}. {item['name']}　
                    <span style="font-size:12px; font-weight:400; color:#64748b;">
                      {item['kind']}</span>
                  </div>
                  <p style="margin:8px 0 3px 0;"><b>打个比方：</b>{item['analogy']}</p>
                  <p style="margin:3px 0;"><b>主要填写：</b>{item['fields']}</p>
                  <p style="margin:3px 0;"><b>适合用来：</b>{item['use']}</p>
                  <p style="margin:3px 0; color:#92400e;"><b>注意：</b>{item['caution']}</p>
                </div>""")
        # HTML 里的 px 字号随界面缩放（设置→字体大小）
        return scaled_qss(f"""
            <html><head><style>
              body {{ color:#334155; font-size:13px; line-height:1.55; }}
              h2 {{ color:#0f172a; font-size:20px; margin:0 0 6px 0; }}
              p {{ margin:5px 0; }}
            </style></head><body>
              <h2>生产模拟：三种力学条件怎么选？</h2>
              <p>每一行只选一种。三种条件模拟的是不同物理过程，数值和结论不能互相替代。</p>
              {''.join(blocks)}
              <p style="margin-top:4px; padding:10px 12px; color:#1e40af;
                        background:#eff6ff; border:1px solid #dbeafe;">
                <b>怎么读表：</b>程序只读取当前“类型”对应的列；灰色列这一行不用填。
                同一组比较里不要把三种条件混着相减。
              </p>
            </body></html>""")


# =====================================================================
# 参数编辑器
# =====================================================================
class FieldEditor(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, field: schema.Field, value=None, parent=None):
        super().__init__(parent)
        self.field = field
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        v = field.default if value is None else value

        if field.widget == "select" and field.options:
            self.w = QtWidgets.QComboBox()
            self.w.addItems(field.options)
            if v in field.options:
                self.w.setCurrentText(str(v))
            self.w.currentIndexChanged.connect(lambda *_: self.changed.emit())
        elif field.widget == "check":
            self.w = QtWidgets.QCheckBox("开启" if field.key.startswith("ana.") else "启用")
            self.w.setChecked(bool(v))
            self.w.stateChanged.connect(lambda *_: self.changed.emit())
        elif field.widget == "int":
            self.w = QtWidgets.QSpinBox()
            self.w.setRange(int(field.vmin if field.vmin is not None else -10**9),
                            int(field.vmax if field.vmax is not None else 10**9))
            self.w.setValue(int(float(v)))
            self.w.valueChanged.connect(lambda *_: self.changed.emit())
        elif field.widget == "float":
            self.w = QtWidgets.QDoubleSpinBox()
            fv = float(v or 0.0)
            # 小数位数必须够用，否则控件会把小数值悄悄抹成 0。
            # 例：eq.compress = 4.5e-5，若只留 3 位小数就会变成 0.0，
            # 而 compressibility=0 会让控压器完全压不动盒子（物理错误）。
            if float(field.decimals or 0) not in (0.0, 2.0):
                dec, sci = int(field.decimals), False
            elif fv and abs(fv) < 1e-3 and round(fv, 3) != fv:
                dec, sci = 10, True         # 形如 4.5e-05 这种量级，必须留足位数
            else:
                dec, sci = 3, False
            # 注意：PyQt5 的 QDoubleSpinBox 没有 setNotation（那是 Qt6 才有的），
            # 所以小数值只能靠"多留小数位"来表示，否则会被抹成 0。
            self.w.setDecimals(dec)
            self.w.setRange(float(field.vmin if field.vmin is not None else -1e12),
                            float(field.vmax if field.vmax is not None else 1e12))
            if field.step:
                step = float(field.step)
            elif sci:
                step = abs(fv) if fv else 1e-5
            else:
                step = 0.1 if abs(fv) >= 1 else 10 ** (-dec)
            self.w.setSingleStep(step)
            self.w.setValue(fv)
            self.w.valueChanged.connect(lambda *_: self.changed.emit())
        elif field.widget == "multi":
            self.w = QtWidgets.QToolButton()
            self.w.setObjectName("MultiSelect")
            self.w.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            self.w.setToolButtonStyle(Qt.ToolButtonTextOnly)
            self.w.setCursor(Qt.PointingHandCursor)
            menu = QtWidgets.QMenu(self.w)
            self._checks = []
            cur = _as_list(v)
            for opt in (field.options or []):
                act = QtGui.QAction(opt, menu)
                act.setCheckable(True)
                act.setChecked(opt in cur)
                act.toggled.connect(self._multi_text)
                menu.addAction(act)
                self._checks.append(act)
            self.w.setMenu(menu)
            self._multi_text()
        elif field.widget == "path":
            self.w = QtWidgets.QLineEdit(str(v))
            self.w.textChanged.connect(lambda *_: self.changed.emit())
            if field.locked:
                # 锁定项（例如「工作目录」）：只读展示，用带锁的标签顶替"选择…"按钮，
                # 免得按钮看着能点、点了没反应。
                self.w.setReadOnly(True)
                self.w.setProperty("readOnly", "true")
                tag = QtWidgets.QLabel("▪ 自动")
                tag.setObjectName("GroupNote")
                tag.setFixedWidth(scaled_px(64))
                tag.setAlignment(QtCore.Qt.AlignCenter)
                tag.setToolTip("此项由项目位置自动决定，不能单独修改。")
                lay.addWidget(self.w, 1); lay.addWidget(tag)
            else:
                btn = QtWidgets.QPushButton("选择…")
                btn.setFixedWidth(scaled_px(64))
                if field.path_mode == "file":
                    btn.clicked.connect(self._pick_file)
                else:
                    btn.clicked.connect(self._pick_dir)
                lay.addWidget(self.w, 1); lay.addWidget(btn)
            self._finish(lay); return
        elif field.widget == "readonly":
            self.w = QtWidgets.QLineEdit(str(v))
            self.w.setReadOnly(True)
            self.w.setProperty("readOnly", "true")
        else:  # text
            self.w = QtWidgets.QLineEdit(str(v))
            if field.locked:
                self.w.setReadOnly(True)
            self.w.textChanged.connect(lambda *_: self.changed.emit())

        if field.locked and hasattr(self.w, "setReadOnly"):
            self.w.setReadOnly(True)
            self.w.setProperty("locked", "true")
            if hasattr(self.w, "setButtonSymbols"):
                self.w.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        lay.addWidget(self.w, 1)
        self._finish(lay)

    def _finish(self, lay):
        if self.field.unit:
            u = QtWidgets.QLabel(self.field.unit)
            u.setObjectName("Unit")
            lay.addWidget(u)

    def _multi_text(self):
        sel = [a.text() for a in self._checks if a.isChecked()]
        self.w.setText(f"已选 {len(sel)} 项 ▼" if sel else "未选择 ▼")
        self.w.setToolTip("、".join(sel) if sel else "（未选择任何分析项目）")
        self.changed.emit()

    def _pick_dir(self):
        p = QtWidgets.QFileDialog.getExistingDirectory(self, "选择工作目录", self.w.text() or "")
        if p:
            self.w.setText(p)

    def _pick_file(self):
        start = self.w.text() or ""
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "选择文件", start,
            "结构 / 数据文件 (*.pdb *.ent *.cif *.mmcif *.csv *.json);;所有文件 (*)")
        if p:
            self.w.setText(p)

    def set_value(self, v):
        """程序化赋值（测试与预设回填用），行为等同用户操作控件。"""
        f = self.field
        try:
            if f.widget == "check":
                self.w.setChecked(bool(v))
            elif f.widget == "int":
                self.w.setValue(int(round(float(v))))
            elif f.widget == "float":
                self.w.setValue(float(v))
            elif f.widget == "multi":
                want = set(_as_list(v))
                for a in self._checks:
                    a.setChecked(a.text() in want)
            elif isinstance(self.w, QtWidgets.QComboBox):
                self.w.setCurrentText(str(v))
            else:
                self.w.setText(str(v))
        except Exception:
            pass

    def value(self):
        f = self.field
        if f.widget == "check":
            return self.w.isChecked()
        if f.widget in ("int", "float"):
            return self.w.value()
        if f.widget == "multi":
            return [a.text() for a in self._checks if a.isChecked()]
        if isinstance(self.w, QtWidgets.QLineEdit):
            return self.w.text()
        if isinstance(self.w, QtWidgets.QComboBox):
            return self.w.currentText()
        return self.w.text()


# =====================================================================
# 参数行： 标签 | ⓘ | 编辑器 | 说明
# =====================================================================
def _as_list(v):
    """把配置里的"多选"值解析成列表。

    兼容历史配置：早期版本可能把列表写成了字符串（形如 "['RMSD', 'SASA']"），
    若只认 list，界面会显示成"未选择"，一点运行就把这项清空了。
    """
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.strip().startswith("["):
        try:
            import ast
            r = ast.literal_eval(v)
            if isinstance(r, list):
                return [str(x) for x in r]
        except Exception:
            pass
        return [x.strip().strip("'\"") for x in v.strip().strip("[]").split(",") if x.strip()]
    return []


# =====================================================================
# 参数行：标签（含 ⓘ）| 编辑器 | 单位 | 说明
# =====================================================================
def _as_list(v):
    """把配置里的"多选"值解析成列表。

    兼容历史配置：早期版本可能把列表写成了字符串（形如 "['RMSD', 'SASA']"），
    若只认 list，界面会显示成"未选择"，一点运行就把这项清空了。
    """
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.strip().startswith("["):
        try:
            import ast
            r = ast.literal_eval(v)
            if isinstance(r, list):
                return [str(x) for x in r]
        except Exception:
            pass
        return [x.strip().strip("'\"") for x in v.strip().strip("[]").split(",") if x.strip()]
    return []


class ParamRow(QtWidgets.QWidget):
    """一行参数。左上角标签 + ⓘ，中间编辑器，右侧一句人话说明。

    说明文字允许换行且不设最小宽度：字号放大或窗口变窄时优先压缩说明，
    而不是把内容裁掉或出现横向滚动。
    """

    def __init__(self, field: schema.Field, value=None, parent=None):
        super().__init__(parent)
        self.field = field
        lay = QtWidgets.QGridLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setHorizontalSpacing(10)
        lay.setVerticalSpacing(2)
        lay.setColumnStretch(3, 1)

        head = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(4)
        lab = QtWidgets.QLabel(field.label)
        lab.setObjectName("ParamLabel")
        lab.setWordWrap(True)
        hl.addWidget(lab)
        ic = InfoIcon(field)
        hl.addWidget(ic, 0, Qt.AlignTop)
        hl.addStretch(1)
        head.setFixedWidth(scaled_row_px(176))
        lay.addWidget(head, 0, 0, Qt.AlignTop)

        self.editor = FieldEditor(field, value)
        self.editor.setFixedWidth(scaled_row_px(244))
        lay.addWidget(self.editor, 0, 2, Qt.AlignTop)

        desc = QtWidgets.QLabel(field.desc)
        desc.setObjectName("ParamDesc")
        desc.setWordWrap(True)
        # 说明列不设最小宽度：字号放大、窗口偏窄时优先压缩说明（可换行），
        # 换来 1024×720 在 150% 字号下整行仍不出现横向滚动。
        # Qt6 的 wordwrap QLabel minimumSizeHint 比 Qt5 大了几像素（33-49px），
        # 光"不设"压不住，必须显式放开下限，否则 130% 字号下 p5 溢出 8px。
        desc.setMinimumWidth(1)
        desc.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(desc, 0, 3)
        self._head = head
        self._desc = desc

    def apply_scale(self):
        """界面字体缩放后重设本行固定宽度（设置里改字号时由主窗口逐行调用）。"""
        try:
            self._head.setFixedWidth(scaled_row_px(176))
            self.editor.setFixedWidth(scaled_row_px(244))
        except RuntimeError:
            pass

    def value(self):
        return self.editor.value()

    def key(self):
        return self.field.key


# =====================================================================
# 卡片
# =====================================================================
class Card(QtWidgets.QFrame):
    """白色圆角卡片：标题行（标题 + 灰色注脚）+ 内容区。"""

    def __init__(self, title="", note="", parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.v = QtWidgets.QVBoxLayout(self)
        self.v.setContentsMargins(22, 18, 22, 20)
        self.v.setSpacing(2)
        self._first = True
        if title:
            h = QtWidgets.QHBoxLayout()
            h.setSpacing(10)
            t = QtWidgets.QLabel(title)
            t.setObjectName("CardTitle")
            h.addWidget(t)
            if note:
                n = QtWidgets.QLabel(note)
                n.setObjectName("CardNote")
                # 必须换行：注释往往是一整句，字号放大后不换行会把
                # 卡片最小宽撑到超出窗口（设置→字体大小 的自适应依赖这里）。
                n.setWordWrap(True)
                h.addWidget(n)
            h.addStretch(1)
            self.v.addLayout(h)
            self.v.addSpacing(8)
            self._first = False

    def add(self, w):
        if not self._first:
            self.v.addSpacing(0)
        self.v.addWidget(w)
        self._first = False

    def add_sep(self):
        ln = QtWidgets.QFrame()
        ln.setObjectName("Divider")
        ln.setFrameShape(QtWidgets.QFrame.NoFrame)
        ln.setFixedHeight(1)
        self.v.addWidget(ln)


# =====================================================================
# 高级参数（卡片内折叠，不再单独占一张卡）
# =====================================================================
class AdvancedGroup(QtWidgets.QWidget):
    """高级参数：默认折叠，展开后就在当前卡片里往下长。"""

    def __init__(self, fields, values, parent=None):
        super().__init__(parent)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(0)
        self.btn = QtWidgets.QToolButton()
        self.btn.setObjectName("AdvToggle")
        self.btn.setCheckable(True)
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setText(f"▸ 高级参数（{len(fields)} 项，一般无需修改）")
        self.btn.clicked.connect(self._toggle)
        v.addWidget(self.btn)

        self.body = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(self.body)
        bl.setContentsMargins(0, 2, 0, 0)
        bl.setSpacing(0)
        self.rows = []
        for f in fields:
            r = ParamRow(f, values.get(f.key))
            self.rows.append(r)
            bl.addWidget(r)
        self.body.setVisible(False)
        v.addWidget(self.body)

    def _toggle(self):
        on = self.btn.isChecked()
        self.body.setVisible(on)
        self.btn.setText(("▾ " if on else "▸ ") +
                         f"高级参数（{len(self.rows)} 项，一般无需修改）")


# =====================================================================
# 可增删表格
# =====================================================================
class EditableTable(QtWidgets.QWidget):
    changed = QtCore.Signal()
    header_clicked = QtCore.Signal(str)

    def __init__(self, columns, rows=None, parent=None,
                 stretch_last=None, enable_map=None, kind_col=0):
        super().__init__(parent)
        self.columns = columns                      # [(key, 标题, 类型, 宽度)]
        self.enable_map = enable_map or {}
        self.kind_col = kind_col
        if stretch_last is None:
            stretch_last = bool(columns) and columns[-1][0] == "note"
        self.stretch_last = stretch_last
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        self.table = QtWidgets.QTableWidget(0, len(columns))
        # Qt6 把"各列显式宽度之和"计进最小尺寸提示：恒力 7 列在 130% 字号下
        # 会把整页顶出 8px 横向滚动（Qt5 不会）。列多时让表格自己出内部横向
        # 滚动条即可，"页面级无横向滚动"的产品承诺不受影响。
        self.table.setMinimumWidth(1)
        self.setMinimumWidth(1)
        self.table.setHorizontalHeaderLabels([c[1] for c in columns])
        self._header_info = {}
        self.table.horizontalHeader().sectionClicked.connect(self._header_clicked)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.horizontalHeader().setHighlightSections(False)
        for i, c in enumerate(columns):
            self.table.setColumnWidth(i, c[3])
        self.table.horizontalHeader().setStretchLastSection(stretch_last)
        if not stretch_last:
            self.table.setColumnWidth(len(columns) - 1,
                                      columns[-1][3] + 40)
        self._sync_min_height()
        v.addWidget(self.table)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        add = QtWidgets.QPushButton("+ 添加一行")
        rem = QtWidgets.QPushButton("− 删除选中行")
        rem.setObjectName("Danger")
        add.clicked.connect(self.add_row)
        rem.clicked.connect(self.remove_row)
        bar.addWidget(add); bar.addWidget(rem); bar.addStretch(1)
        self.hint = QtWidgets.QLabel("未使用的列可以留空，程序按「类型」只读取对应列")
        self.hint.setObjectName("GroupNote")
        self.hint.setWordWrap(True)
        self.bar = bar
        v.addLayout(bar)
        v.addWidget(self.hint)

        for r in (rows or []):
            self.add_row(r, emit=False)
        self.sync_enabled()

    def add_header_info(self, key, tooltip):
        """在指定列标题后加一个可点击的 ⓘ，点击后发出 header_clicked。"""
        for i, (col_key, _title, _typ, _w) in enumerate(self.columns):
            if col_key != key:
                continue
            item = self.table.horizontalHeaderItem(i)
            if item is not None:
                if "ⓘ" not in item.text():
                    item.setText(item.text() + "  ⓘ")
                item.setToolTip(tooltip)
            self._header_info[i] = key
            self.table.horizontalHeader().setSectionsClickable(True)
            return

    def _header_clicked(self, column):
        key = self._header_info.get(column)
        if key:
            self.header_clicked.emit(key)

    def add_tool(self, w):
        """在表格工具栏右侧加一个按钮（放在提示文字之前）。"""
        self.bar.insertWidget(self.bar.count() - 1, w)

    def add_row(self, data=None, emit=True):
        data = data or {}
        r = self.table.rowCount()
        self.table.insertRow(r)
        for i, (key, _title, typ, _w) in enumerate(self.columns):
            if typ == "choice":
                from .schema import CONDITION_CHOICES
                box = QtWidgets.QComboBox()
                box.addItems(CONDITION_CHOICES.get(key, []))
                cur = str(data.get(key, "") or (CONDITION_CHOICES.get(key) or [""])[0])
                j = box.findText(cur)
                if j >= 0:
                    box.setCurrentIndex(j)
                box.currentTextChanged.connect(lambda *_: self.changed.emit())
                self.table.setCellWidget(r, i, box)
            else:
                it = QtWidgets.QTableWidgetItem(str(data.get(key, "")))
                self.table.setItem(r, i, it)
        self.table.itemChanged.connect(lambda *_: self.changed.emit())
        self._sync_min_height()
        if emit:
            self.changed.emit()

    def remove_row(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)
            self._sync_min_height()
            self.changed.emit()

    def _sync_min_height(self):
        n = self.table.rowCount()
        self.table.setMinimumHeight(min(max(3, n), 8) * scaled_px(36) + scaled_px(48))

    def _row_kind(self, r):
        w = self.table.cellWidget(r, self.kind_col)
        if w is not None:
            return w.currentText().strip()
        it = self.table.item(r, self.kind_col)
        return it.text().strip() if it else ""

    def sync_enabled(self):
        """按「类型」把当前行用不到的列置灰并禁用，避免误填。

        注意：只是界面上禁用；rows() 仍然原样读出所有列，计算层的行为不变。
        """
        if not self.enable_map:
            return
        blocked = self.table.blockSignals(True)
        try:
            for r in range(self.table.rowCount()):
                allowed = self.enable_map.get(self._row_kind(r))
                for i, (key, _t, typ, _w) in enumerate(self.columns):
                    if i == self.kind_col:
                        continue
                    on = True if allowed is None else (key in allowed)
                    w = self.table.cellWidget(r, i)
                    if w is not None:
                        w.setEnabled(on)
                        w.setStyleSheet("" if on else "color:#b9c2ce;")
                        continue
                    it = self.table.item(r, i)
                    if it is None:
                        continue
                    flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                    if on:
                        flags |= Qt.ItemIsEditable
                    it.setFlags(flags)
                    it.setForeground(QtGui.QColor("#0f172a" if on else "#b9c2ce"))
        finally:
            self.table.blockSignals(blocked)

    def rows(self):
        out = []
        for r in range(self.table.rowCount()):
            d = {}
            for i, (key, _t, typ, _w) in enumerate(self.columns):
                if typ == "choice":
                    box = self.table.cellWidget(r, i)
                    d[key] = box.currentText().strip() if box else ""
                    continue
                it = self.table.item(r, i)
                txt = it.text().strip() if it else ""
                if typ == "float":
                    try:
                        d[key] = float(txt)
                    except ValueError:
                        d[key] = txt
                elif typ == "int":
                    try:
                        d[key] = int(float(txt))
                    except ValueError:
                        d[key] = txt
                else:
                    d[key] = txt
            out.append(d)
        return out


# =====================================================================
# 页头 / 统计块 / 提示条
# =====================================================================
class PageHeader(QtWidgets.QWidget):
    """统一页头：步骤徽标 + 标题 + 一句说明（右侧可放操作）。"""

    def __init__(self, step, title, hint, parent=None):
        super().__init__(parent)
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 16)
        h.setSpacing(12)
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(3)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(9)
        self.badge = QtWidgets.QLabel(f"STEP {step}")
        self.badge.setObjectName("PageStep")
        self.badge.setAlignment(Qt.AlignCenter)
        row.addWidget(self.badge)
        self.title = QtWidgets.QLabel(title)
        self.title.setObjectName("PageTitle")
        row.addWidget(self.title)
        row.addStretch(1)
        left.addLayout(row)
        self.hint = QtWidgets.QLabel(hint)
        self.hint.setObjectName("PageHint")
        self.hint.setWordWrap(True)
        left.addWidget(self.hint)
        h.addLayout(left, 1)
        self.right = QtWidgets.QHBoxLayout()
        self.right.setSpacing(8)
        h.addLayout(self.right)

    def add_action(self, w):
        self.right.addWidget(w)


class StatTile(QtWidgets.QFrame):
    """监控页顶部的数字块。"""

    def __init__(self, label, value="—", sub="", parent=None):
        super().__init__(parent)
        self.setObjectName("StatTile")
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 13)
        v.setSpacing(3)
        self.lb = QtWidgets.QLabel(label)
        self.lb.setObjectName("StatLabel")
        # 换行：标题文字随字号变宽，不换行会把四个数字块撑出窗口
        self.lb.setWordWrap(True)
        self.val = QtWidgets.QLabel(value)
        self.val.setObjectName("StatValue")
        self.sub = QtWidgets.QLabel(sub)
        self.sub.setObjectName("StatSub")
        self.sub.setWordWrap(True)
        v.addWidget(self.lb)
        v.addWidget(self.val)
        v.addWidget(self.sub)

    def set_value(self, value, sub=None, color=None):
        self.val.setText(value)
        if color:
            self.val.setStyleSheet(f"color:{color};")
        if sub is not None:
            self.sub.setText(sub)

    def set_sub(self, sub):
        self.sub.setText(sub)


def banner(text, kind="warn"):
    """一条带底色的提示条，返回 QLabel（可直接 add 到卡片）。"""
    lb = QtWidgets.QLabel(text)
    lb.setObjectName("BannerWarn" if kind == "warn" else "BannerInfo")
    lb.setWordWrap(True)
    return lb


# =====================================================================
# 参数校验：徽标 + 弹窗（替换原来每页底部常驻的面板）
# =====================================================================
_LEVEL_ICON = {"error": "×", "warn": "!", "info": "✓"}
_LEVEL_CN = {"error": "错误", "warn": "提醒", "info": "提示"}


def summarize(results):
    """把校验结果压成 (等级, 文案)：error > warn > ok。"""
    n_err = sum(1 for lv, _k, _m in results if lv == "error")
    n_warn = sum(1 for lv, _k, _m in results if lv == "warn")
    if n_err:
        return "error", f"× {n_err} 项错误"
    if n_warn:
        return "warn", f"! {n_warn} 项提醒"
    return "ok", "✓ 参数检查通过"


class ValidationBadge(QtWidgets.QPushButton):
    """顶部/状态栏共用的校验徽标，点击打开明细。"""

    def __init__(self, parent=None, compact=False):
        super().__init__(parent)
        self.compact = compact
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setObjectName("PillOk")
        self.setFlat(True)
        self.setText("✓ 参数检查通过")
        self.setToolTip("点击查看参数校验明细")

    def set_results(self, results):
        lv, txt = summarize(results)
        self.setObjectName({"error": "PillErr", "warn": "PillWarn", "ok": "PillOk"}[lv])
        self.setText(txt)
        # 换了 objectName 必须重新应用样式表，否则颜色不刷新
        self.style().unpolish(self)
        self.style().polish(self)


class ValidationDialog(QtWidgets.QDialog):
    """参数校验明细：按 错误 / 提醒 / 提示 分组，附所属参数名。"""

    rerun = QtCore.Signal()

    def __init__(self, results, parent=None):
        super().__init__(parent)
        self.setWindowTitle(safe_title("参数校验"))
        self.setMinimumSize(640, 420)
        self.resize(720, 520)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 16)
        v.setSpacing(10)

        lv, txt = summarize(results)
        head = QtWidgets.QHBoxLayout()
        t = QtWidgets.QLabel("参数校验")
        t.setObjectName("DlgTitle")
        head.addWidget(t)
        head.addStretch(1)
        pill = QtWidgets.QLabel(txt)
        pill.setStyleSheet({
            "error": "color:#b91c1c;background:#fef2f2;border:1px solid #f6d3d3;"
                     "border-radius:12px;padding:3px 11px;font-weight:600;",
            "warn": "color:#b45309;background:#fffbeb;border:1px solid #fde9b8;"
                    "border-radius:12px;padding:3px 11px;font-weight:600;",
            "ok": "color:#067647;background:#ecfdf3;border:1px solid #c7f0da;"
                  "border-radius:12px;padding:3px 11px;font-weight:600;",
        }[lv])
        head.addWidget(pill)
        v.addLayout(head)

        sub = QtWidgets.QLabel(
            "这是整套参数的全局体检：重复次数、压强/力的物理口径、总机时、"
            "丢弃平衡段与生产时长的关系等。只影响提醒，不会自动改你的参数。")
        sub.setObjectName("DlgSub")
        sub.setWordWrap(True)
        v.addWidget(sub)

        lst = QtWidgets.QListWidget()
        lst.setObjectName("CheckList")
        lst.setWordWrap(True)
        order = {"error": 0, "warn": 1, "info": 2}
        labels = {f.key: f.label for f in schema.all_fields()}
        rows = sorted(results, key=lambda x: order.get(x[0], 9))
        last = None
        for lvl, key, msg in rows:
            if lvl != last:
                sep = QtWidgets.QListWidgetItem(
                    {"error": "错误（必须先改）", "warn": "提醒（建议确认）",
                     "info": "提示"}.get(lvl, lvl))
                sep.setFlags(Qt.NoItemFlags)
                f = sep.font(); f.setBold(True); sep.setFont(f)
                sep.setForeground(QtGui.QColor("#94a3b8"))
                lst.addItem(sep)
                last = lvl
            it = QtWidgets.QListWidgetItem(f"{_LEVEL_ICON.get(lvl,'')}  {msg}")
            it.setForeground(QtGui.QColor(LEVEL_COLOR.get(lvl, "#334155")))
            where = labels.get(key) or ("全局" if key == "general" else key)
            it.setToolTip(f"所属参数：{where}")
            lst.addItem(it)
        v.addWidget(lst, 1)

        foot = QtWidgets.QHBoxLayout()
        tip = QtWidgets.QLabel("点击「开始运行」时会自动再检查一次")
        tip.setObjectName("GroupNote")
        foot.addWidget(tip)
        foot.addStretch(1)
        again = QtWidgets.QPushButton("重新检查")
        again.clicked.connect(self.rerun)
        close = QtWidgets.QPushButton("关闭")
        close.setObjectName("Primary")
        close.clicked.connect(self.accept)
        foot.addWidget(again); foot.addWidget(close)
        v.addLayout(foot)


class ValidationPanel(QtWidgets.QListWidget):
    """旧版常驻面板（保留类名兼容旧脚本，界面已不再使用）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMaximumHeight(120)

    def show_results(self, results):
        self.clear()
        icon = {"error": "×", "warn": "⚠", "info": "✓"}
        order = {"error": 0, "warn": 1, "info": 2}
        for lv, key, msg in sorted(results, key=lambda x: order.get(x[0], 9)):
            it = QtWidgets.QListWidgetItem(f"{icon.get(lv,'')} {msg}")
            it.setForeground(QtGui.QColor(LEVEL_COLOR.get(lv, "#374151")))
            self.addItem(it)
        if not results:
            self.addItem("—")
