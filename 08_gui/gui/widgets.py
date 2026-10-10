# -*- coding: utf-8 -*-
"""可复用控件：ⓘ 提示图标、参数行、卡片、可增删表格、校验面板"""
from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import Qt
from . import schema
from .theme import LEVEL_COLOR


# =====================================================================
# ⓘ 提示图标  ——  点击弹出该参数的完整中文说明
# =====================================================================
class InfoDialog(QtWidgets.QDialog):
    def __init__(self, field: schema.Field, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"参数说明 · {field.label}")
        self.setMinimumWidth(460)
        self.setStyleSheet("""
            QDialog { background:#ffffff; }
            QLabel#T  { font-size:15px; font-weight:700; color:#111827; }
            QLabel#K  { font-size:12px; font-weight:700; color:#2563eb; padding-top:8px; }
            QLabel#V  { font-size:13px;   color:#374151; }
            QLabel#KV { font-size:13px;   color:#374151; }
            QLabel#Sec{ font-size:12px;   color:#9ca3af; }
        """)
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
        self.setMinimumWidth(540)
        self.adjustSize()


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
        dlg.exec_()


# =====================================================================
# 参数编辑器
# =====================================================================
class FieldEditor(QtWidgets.QWidget):
    changed = QtCore.pyqtSignal()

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
            self.w = QtWidgets.QCheckBox("启用")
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
                act = QtWidgets.QAction(opt, menu)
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
                tag = QtWidgets.QLabel("🔒 自动")
                tag.setObjectName("GroupNote")
                tag.setFixedWidth(64)
                tag.setAlignment(QtCore.Qt.AlignCenter)
                tag.setToolTip("此项由项目位置自动决定，不能单独修改。")
                lay.addWidget(self.w, 1); lay.addWidget(tag)
            else:
                btn = QtWidgets.QPushButton("选择…")
                btn.setFixedWidth(64)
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
            u.setObjectName("GroupNote")
            lay.addWidget(u)

    def _multi_text(self):
        sel = [a.text() for a in self._checks if a.isChecked()]
        self.w.setText(f"已选 {len(sel)} 项 ▾" if sel else "未选择 ▾")
        self.w.setToolTip("、".join(sel) if sel else "（未选择任何分析项目）")
        self.changed.emit()

    def _pick_dir(self):
        p = QtWidgets.QFileDialog.getExistingDirectory(self, "选择工作目录", self.w.text() or "")
        if p:
            self.w.setText(p)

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


class ParamRow(QtWidgets.QWidget):
    def __init__(self, field: schema.Field, value=None, parent=None):
        super().__init__(parent)
        self.field = field
        lay = QtWidgets.QGridLayout(self)
        lay.setContentsMargins(0, 7, 0, 7)
        lay.setHorizontalSpacing(10)
        lay.setColumnStretch(2, 1)
        lay.setColumnStretch(3, 4)

        lab = QtWidgets.QLabel(field.label + (" *" if not field.advanced and field.key.count(".") else ""))
        lab.setObjectName("ParamLabel")
        lab.setFixedWidth(170)
        lay.addWidget(lab, 0, 0)

        ic = InfoIcon(field)
        lay.addWidget(ic, 0, 1, Qt.AlignTop)

        self.editor = FieldEditor(field, value)
        self.editor.setFixedWidth(240)
        lay.addWidget(self.editor, 0, 2, Qt.AlignTop)

        desc = QtWidgets.QLabel(field.desc)
        desc.setObjectName("ParamDesc")
        desc.setWordWrap(True)
        lay.addWidget(desc, 0, 3)

    def value(self):
        return self.editor.value()

    def key(self):
        return self.field.key


# =====================================================================
# 卡片 / 分组
# =====================================================================
class Card(QtWidgets.QFrame):
    def __init__(self, title="", note="", parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.v = QtWidgets.QVBoxLayout(self)
        self.v.setContentsMargins(18, 10, 18, 14)
        self.v.setSpacing(0)
        if title:
            h = QtWidgets.QHBoxLayout()
            t = QtWidgets.QLabel(title); t.setObjectName("CardTitle")
            h.addWidget(t)
            if note:
                n = QtWidgets.QLabel(note); n.setObjectName("GroupNote")
                h.addWidget(n)
            h.addStretch(1)
            self.v.addLayout(h)

    def add(self, w):
        self.v.addWidget(w)

    def add_sep(self):
        ln = QtWidgets.QFrame()
        ln.setFrameShape(QtWidgets.QFrame.HLine)
        ln.setStyleSheet("color:#f0f1f3; background:#f0f1f3; max-height:1px;")
        self.v.addWidget(ln)


class AdvancedGroup(QtWidgets.QWidget):
    """高级参数：默认折叠"""
    def __init__(self, fields, values, parent=None):
        super().__init__(parent)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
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
        bl.setContentsMargins(0, 0, 0, 0)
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
    changed = QtCore.pyqtSignal()

    def __init__(self, columns, rows=None, parent=None):
        super().__init__(parent)
        self.columns = columns                      # [(key, 标题, 类型, 宽度)]
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        self.table = QtWidgets.QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels([c[1] for c in columns])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        for i, c in enumerate(columns):
            self.table.setColumnWidth(i, c[3])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(150)
        v.addWidget(self.table)

        bar = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("+ 添加一行")
        rem = QtWidgets.QPushButton("− 删除选中行")
        add.clicked.connect(self.add_row)
        rem.clicked.connect(self.remove_row)
        bar.addWidget(add); bar.addWidget(rem); bar.addStretch(1)
        v.addLayout(bar)

        for r in (rows or []):
            self.add_row(r, emit=False)

    def add_row(self, data=None, emit=True):
        data = data or {}
        r = self.table.rowCount()
        self.table.insertRow(r)
        for i, (key, _title, typ, _w) in enumerate(self.columns):
            it = QtWidgets.QTableWidgetItem(str(data.get(key, "")))
            self.table.setItem(r, i, it)
        self.table.itemChanged.connect(lambda *_: self.changed.emit())
        if emit:
            self.changed.emit()

    def remove_row(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)
            self.changed.emit()

    def rows(self):
        out = []
        for r in range(self.table.rowCount()):
            d = {}
            for i, (key, _t, typ, _w) in enumerate(self.columns):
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
# 校验结果面板
# =====================================================================
class ValidationPanel(QtWidgets.QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMaximumHeight(120)
        self.setStyleSheet("QListWidget{border:1px solid #e5e7eb;border-radius:8px;background:#fff;}")

    def show_results(self, results):
        self.clear()
        icon = {"error": "⛔", "warn": "⚠️", "info": "✅"}
        order = {"error": 0, "warn": 1, "info": 2}
        for lv, key, msg in sorted(results, key=lambda x: order.get(x[0], 9)):
            it = QtWidgets.QListWidgetItem(f"{icon.get(lv,'')} {msg}")
            it.setForeground(QtGui.QColor(LEVEL_COLOR.get(lv, "#374151")))
            self.addItem(it)
        if not results:
            self.addItem("—")
