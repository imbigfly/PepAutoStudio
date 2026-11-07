# -*- coding: utf-8 -*-
"""预设管理窗口：查看、套用、编辑、复制、改名、删除、导入、导出。"""
from __future__ import annotations

import copy
import html
import os
import time
from typing import Any, Dict, List, Optional

from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import Qt

from . import config_io, preset_store, schema
from .theme import scaled_qss

_KIND_CN = {"hydrostatic": "静水压", "semiisotropic": "单轴", "constant_force": "恒力"}


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _fmt(field: Optional[schema.Field], value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return ("%.6g" % value)
    text = str(value)
    return text if text != "" else "（空）"


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    try:
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return abs(float(a) - float(b)) <= 1e-9
    except Exception:
        pass
    return str(a) == str(b)


def _kind_text(kind: str) -> str:
    return _KIND_CN.get(str(kind or "hydrostatic"), str(kind or "静水压"))


def _condition_physical(c: dict) -> str:
    kind = str(c.get("kind") or "hydrostatic")
    if kind == "constant_force":
        return "%.6g pN · %s / %s" % (
            float(c.get("force_pN") or 0), c.get("geometry") or "axial",
            c.get("axis") or "z")
    if kind == "semiisotropic":
        return "xy %.6g / z %.6g bar" % (
            float(c.get("p_xy") or 1), float(c.get("p_z") or 1.16))
    return "%.6g bar" % float(c.get("ref_p") or 1)


def _duration_text(resolved: dict) -> str:
    try:
        est = config_io.estimate(resolved)
        durations = est.get("durations") or []
        uniq = sorted(set(round(float(x), 6) for x in durations))
        if len(uniq) == 1:
            return "每条 %.6g ns" % uniq[0]
        return "每条 " + " / ".join("%.6g" % x for x in uniq) + " ns"
    except Exception:
        return "—"


class PresetNameDialog(QtWidgets.QDialog):
    """名称 + 说明输入框（新建/另存为/保存当前参数共用）。"""

    def __init__(self, parent=None, title="保存预设", name="", description=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(12)

        h = QtWidgets.QLabel(title)
        h.setObjectName("DlgTitle")
        v.addWidget(h)
        sub = QtWidgets.QLabel("名称会显示在「套用预设」菜单里；说明可留空。")
        sub.setObjectName("DlgSub")
        sub.setWordWrap(True)
        v.addWidget(sub)

        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.name_edit = QtWidgets.QLineEdit(name)
        self.name_edit.setPlaceholderText("例如：我的高压条件")
        self.name_edit.setMaxLength(40)
        form.addRow("名称", self.name_edit)
        self.desc_edit = QtWidgets.QPlainTextEdit(description)
        self.desc_edit.setPlaceholderText("可选：这套参数是做什么的")
        self.desc_edit.setFixedHeight(76)
        form.addRow("说明", self.desc_edit)
        v.addLayout(form)

        self.err = QtWidgets.QLabel("")
        self.err.setObjectName("BannerWarn")
        self.err.setWordWrap(True)
        self.err.hide()
        v.addWidget(self.err)

        bar = QtWidgets.QHBoxLayout()
        bar.addStretch(1)
        cancel = QtWidgets.QPushButton("取消")
        ok = QtWidgets.QPushButton("保存")
        ok.setObjectName("Primary")
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self._accept)
        bar.addWidget(cancel)
        bar.addWidget(ok)
        v.addLayout(bar)
        self.name_edit.setFocus()

    def _accept(self):
        try:
            name = preset_store.validate_name(self.name_edit.text())
        except Exception as e:
            self.err.setText(str(e))
            self.err.show()
            return
        self.name_edit.setText(name)
        self.accept()

    def values(self):
        return self.name_edit.text().strip(), self.desc_edit.toPlainText().strip()


class PresetManagerDialog(QtWidgets.QDialog):
    """预设管理主窗口。"""

    def __init__(self, parent=None, current_cfg: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle("预设管理")
        self.resize(920, 640)
        self.setMinimumSize(860, 580)
        self.current_cfg = copy.deepcopy(current_cfg or schema.default_config())
        self.result_action = ""
        self.result_name = ""
        self._presets: List[preset_store.Preset] = []
        self._selected_name = ""
        self._rows_cache: List[dict] = []

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(12)

        title = QtWidgets.QLabel("预设管理")
        title.setObjectName("DlgTitle")
        root.addWidget(title)
        sub = QtWidgets.QLabel(
            "内置预设只读，复制后可自由编辑；我的预设保存为完整快照，套用结果与保存时一致。")
        sub.setObjectName("DlgSub")
        sub.setWordWrap(True)
        root.addWidget(sub)

        split = QtWidgets.QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)

        # ---------------- 左侧列表 ----------------
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 10, 0)
        lv.setSpacing(8)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("搜索预设名称或说明…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._populate_list)
        lv.addWidget(self.search)
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("PresetList")
        self.list.setAlternatingRowColors(True)
        self.list.currentItemChanged.connect(lambda *_: self._update_details())
        lv.addWidget(self.list, 1)

        # 预设库级操作：作用于整个列表，不依赖右侧当前页签
        lib_bar = QtWidgets.QHBoxLayout()
        lib_bar.setSpacing(7)
        self.btn_new = self._button(
            "＋ 新建", self._new, tip="用当前工作区的全部参数新建一个用户预设")
        self.btn_import = self._button(
            "导入…", self._import, tip="从 YAML 文件导入预设")
        self.btn_export = self._button(
            "导出…", self._export, tip="导出当前选中或全部预设")
        lib_bar.addWidget(self.btn_new)
        lib_bar.addWidget(self.btn_import)
        lib_bar.addWidget(self.btn_export)
        lib_bar.addStretch(1)
        lv.addLayout(lib_bar)

        self.left_note = QtWidgets.QLabel("")
        self.left_note.setObjectName("GroupNote")
        self.left_note.setWordWrap(True)
        lv.addWidget(self.left_note)
        split.addWidget(left)

        # ---------------- 右侧详情 ----------------
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(10, 0, 0, 0)
        rv.setSpacing(8)
        self.tabs = QtWidgets.QTabWidget()
        rv.addWidget(self.tabs, 1)

        # 概要
        self.summary = QtWidgets.QTextBrowser()
        self.summary.setOpenExternalLinks(False)
        self.summary.setStyleSheet("QTextBrowser { border: none; background: transparent; }")
        self.tabs.addTab(self.summary, "概要")

        # 全部参数
        pw = QtWidgets.QWidget()
        pv = QtWidgets.QVBoxLayout(pw)
        pv.setContentsMargins(0, 8, 0, 0)
        pv.setSpacing(6)
        bar = QtWidgets.QHBoxLayout()
        self.param_search = QtWidgets.QLineEdit()
        self.param_search.setPlaceholderText("搜索参数名或分组…")
        self.param_search.setClearButtonEnabled(True)
        self.param_search.textChanged.connect(self._fill_param_tables)
        self.only_diff = QtWidgets.QCheckBox("只看与当前不同")
        self.only_diff.toggled.connect(self._fill_param_tables)
        bar.addWidget(self.param_search, 1)
        bar.addWidget(self.only_diff)
        pv.addLayout(bar)
        self.param_table = self._table(["分组", "参数", "当前值", "预设值", "来源"])
        pv.addWidget(self.param_table, 1)
        self.tabs.addTab(pw, "全部参数")

        # 条件表
        cw = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(cw)
        cv.setContentsMargins(0, 8, 0, 0)
        self.cond_table = self._table(["类型", "标签", "压力 / 力", "时长", "说明"])
        cv.addWidget(self.cond_table, 1)
        self.tabs.addTab(cw, "条件表")

        # 差异
        dw = QtWidgets.QWidget()
        dv = QtWidgets.QVBoxLayout(dw)
        dv.setContentsMargins(0, 8, 0, 0)
        dv.setSpacing(6)
        diff_bar = QtWidgets.QHBoxLayout()
        self.diff_note = QtWidgets.QLabel("")
        self.diff_note.setObjectName("GroupNote")
        self.btn_copy_diff = QtWidgets.QPushButton("复制差异")
        self.btn_copy_diff.clicked.connect(self._copy_diff)
        diff_bar.addWidget(self.diff_note, 1)
        diff_bar.addWidget(self.btn_copy_diff)
        dv.addLayout(diff_bar)
        self.diff_table = self._table(["分组", "参数", "当前值", "预设值"])
        dv.addWidget(self.diff_table, 1)
        self.tabs.addTab(dw, "与当前参数的差异")

        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([270, 620])
        root.addWidget(split, 1)

        # ---------------- 底部动作：只保留当前预设相关操作 ----------------
        footer = QtWidgets.QFrame()
        footer.setObjectName("PresetFooter")
        foot = QtWidgets.QHBoxLayout(footer)
        foot.setContentsMargins(12, 9, 12, 9)
        foot.setSpacing(8)

        self.btn_apply = self._button(
            "套用此预设", self._apply, "Primary", "套用当前选中的预设，并关闭窗口")
        self.btn_apply.setMinimumWidth(112)
        self.btn_edit = self._button(
            "编辑", self._edit, tip="编辑当前预设；内置预设会先复制一份")
        self.btn_dup = self._button(
            "复制为…", self._duplicate, tip="把当前预设复制为一个新的用户预设")
        self.btn_rename = self._button(
            "重命名", self._rename, tip="仅用户预设可重命名")
        for b in (self.btn_apply, self.btn_edit, self.btn_dup, self.btn_rename):
            foot.addWidget(b)

        foot.addStretch(1)
        self.btn_delete = self._button(
            "删除", self._delete, "DangerGhost", "仅删除预设记录，不删除计算结果")
        self.btn_close = self._button(
            "关闭", self.reject, "Ghost", "关闭窗口，不做任何修改")
        divider = QtWidgets.QFrame()
        divider.setObjectName("ActionDivider")
        divider.setFixedSize(1, 22)
        foot.addWidget(self.btn_delete)
        foot.addWidget(divider)
        foot.addWidget(self.btn_close)
        root.addWidget(footer)

        self.refresh()

    # ------------------------------------------------------------ 小工具
    @staticmethod
    def _button(text, slot, obj="", tip=""):
        b = QtWidgets.QPushButton(text)
        if obj:
            b.setObjectName(obj)
        if tip:
            b.setToolTip(tip)
        b.clicked.connect(slot)
        return b

    @staticmethod
    def _table(headers):
        t = QtWidgets.QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        t.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.horizontalHeader().setHighlightSections(False)
        t.horizontalHeader().setStretchLastSection(True)
        return t

    @staticmethod
    def _set_item(table, row, col, text, tooltip=None, color=None):
        it = QtWidgets.QTableWidgetItem(str(text))
        if tooltip:
            it.setToolTip(str(tooltip))
        if color:
            it.setForeground(QtGui.QColor(color))
        table.setItem(row, col, it)

    # ------------------------------------------------------------ 列表与详情
    def refresh(self):
        self._presets = preset_store.list_presets()
        warn = preset_store.last_warnings()
        self.left_note.setText(("\n".join(warn[:2]) + ("…" if len(warn) > 2 else ""))
                               if warn else "内置预设随程序发布；我的预设保存在 presets.yaml。")
        self.left_note.setToolTip("\n".join(warn))
        self._populate_list()
        names = [p.name for p in self._presets]
        if self._selected_name not in names:
            self._selected_name = names[0] if names else ""
        self.select_preset(self._selected_name)

    def _populate_list(self):
        needle = self.search.text().strip().lower()
        keep = self._selected_name
        self.list.blockSignals(True)
        self.list.clear()
        visible = []
        for p in self._presets:
            hay = (p.name + " " + p.description).lower()
            if needle and needle not in hay:
                continue
            tag = "内置" if p.builtin else "我的"
            suffix = ""
            if p.missing_fields:
                suffix = "  ⚠缺%d项" % p.missing_fields
            item = QtWidgets.QListWidgetItem(f"[{tag}] {p.name}{suffix}")
            item.setData(Qt.UserRole, p.name)
            item.setToolTip(p.description or p.mode_label)
            if p.builtin:
                item.setForeground(QtGui.QColor("#64748b"))
            self.list.addItem(item)
            visible.append(p.name)
        self.list.blockSignals(False)
        if keep in visible:
            self.select_preset(keep)
        elif visible:
            self.list.setCurrentRow(0)
        else:
            self._selected_name = ""
            self._update_details()

    def select_preset(self, name: str):
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item and item.data(Qt.UserRole) == name:
                self.list.setCurrentRow(i)
                return True
        return False

    def current_name(self) -> str:
        item = self.list.currentItem()
        return str(item.data(Qt.UserRole)) if item else ""

    def _selected(self) -> Optional[preset_store.Preset]:
        name = self.current_name()
        return preset_store.get(name) if name else None

    def _resolved(self, p) -> dict:
        try:
            return preset_store.resolve(p, self.current_cfg)
        except Exception:
            return copy.deepcopy(schema.default_config())

    def _validation(self, cfg: dict):
        try:
            return config_io.validate(cfg)
        except Exception:
            return []

    def _update_details(self):
        p = self._selected()
        self._selected_name = p.name if p else ""
        if p is None:
            self.summary.setHtml("<p style='color:#94a3b8'>左侧没有可显示的预设。</p>")
            self.param_table.setRowCount(0)
            self.cond_table.setRowCount(0)
            self.diff_table.setRowCount(0)
            self._enable_actions(False, False)
            return

        resolved = self._resolved(p)
        checks = self._validation(resolved)
        errs = [m for lv, _, m in checks if lv == "error"]
        warns = [m for lv, _, m in checks if lv == "warn"]
        try:
            est = config_io.estimate(resolved)
            n_cond = est.get("n_conditions", 0)
            reps = est.get("replicas", 1)
            total = est.get("total_ns", 0)
            days = est.get("days", 0)
            est_line = (f"{n_cond} 条件 × {reps} 重复 = {est.get('n_runs', 0)} 条轨迹；"
                        f"合计 {total:.6g} ns；预计 {days:.1f} 天（本机估算）")
        except Exception:
            n_cond, reps, total = len(resolved.get("pressure_conditions") or []), 1, 0
            est_line = f"{n_cond} 条件"

        mode_line = ("内置模板：只覆盖它列出的项，其余参数沿用当前工作区。"
                     if p.is_overlay else "完整快照：全部参数固定，套用结果与保存时一致。")
        status = []
        if errs:
            status.append(f"<span style='color:#b91c1c'><b>错误 {len(errs)} 项</b></span>：" + _esc(errs[0]))
        if warns:
            status.append(f"<span style='color:#b45309'><b>提醒 {len(warns)} 项</b></span>：" + _esc(warns[0]))
        if not status:
            status.append("<span style='color:#15803d'><b>校验通过</b></span>")
        extra_warn = "".join(f"<p style='color:#b45309'>· {_esc(w)}</p>" for w in p.warnings)
        readonly = (f"<p style='color:#b45309'><b>只读：</b>{_esc(p.readonly_reason)}</p>"
                    if p.readonly_reason else "")
        desc = _esc(p.description).replace("\n", "<br>") or "（没有说明）"
        self.summary.setHtml(scaled_qss(f"""
        <div style="font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;color:#334155;line-height:1.75">
          <h2 style="margin:0 0 4px 0;color:#0f172a;font-size:22px">{_esc(p.name)}</h2>
          <p style="margin:0 0 14px 0;color:#94a3b8">
            {'内置预设' if p.builtin else '我的预设'} · {_esc(p.mode_label)}
          </p>
          <p style="margin:0 0 14px 0">{desc}</p>
          <table cellpadding="5" style="border-collapse:collapse;font-size:13px">
            <tr><td style="color:#64748b">覆盖方式</td><td>{_esc(mode_line)}</td></tr>
            <tr><td style="color:#64748b">模拟量</td><td>{_esc(est_line)}</td></tr>
            <tr><td style="color:#64748b">时长</td><td>{_esc(_duration_text(resolved))}</td></tr>
            <tr><td style="color:#64748b">最后修改</td><td>{_esc(p.updated_at or '内置，随程序发布')}</td></tr>
            <tr><td style="color:#64748b">校验</td><td>{'；'.join(status)}</td></tr>
          </table>
          {extra_warn}{readonly}
        </div>"""))

        self._fill_param_tables()
        self._fill_conditions(resolved)
        self._enable_actions(True, not p.builtin)

    def _enable_actions(self, has_selection: bool, is_user: bool):
        for b in (self.btn_apply, self.btn_edit, self.btn_dup, self.btn_export):
            b.setEnabled(has_selection)
        self.btn_rename.setEnabled(has_selection and is_user)
        self.btn_delete.setEnabled(has_selection and is_user)
        self.btn_edit.setText("复制并编辑" if has_selection and not is_user else "编辑")

    # ------------------------------------------------------------ 参数/条件表
    def _all_rows(self, p) -> List[dict]:
        resolved = self._resolved(p)
        known_overrides = set((p.overrides or {}).keys()) if p.is_overlay else set()
        rows = []
        for page in schema.ALL_PAGES:
            for group in page.groups:
                for f in group.fields:
                    cur = self.current_cfg.get(f.key, f.default)
                    pre = resolved.get(f.key, f.default)
                    if p.is_overlay:
                        source = "模板覆盖" if f.key in known_overrides else "继承当前"
                    else:
                        source = "快照"
                    rows.append({
                        "group": f"{page.num} {page.title} / {group.title}",
                        "key": f.key,
                        "field": f,
                        "label": f.label,
                        "current": cur,
                        "preset": pre,
                        "source": source,
                        "diff": not _same(cur, pre),
                    })
        return rows

    def _fill_param_tables(self):
        p = self._selected()
        if p is None:
            return
        rows = self._all_rows(p)
        self._rows_cache = rows
        needle = self.param_search.text().strip().lower()
        only = self.only_diff.isChecked()
        show = []
        for r in rows:
            if only and not r["diff"]:
                continue
            hay = (r["group"] + " " + r["key"] + " " + r["label"]).lower()
            if needle and needle not in hay:
                continue
            show.append(r)

        self.param_table.setRowCount(len(show))
        for i, r in enumerate(show):
            color = "#1d4ed8" if r["diff"] else "#334155"
            self._set_item(self.param_table, i, 0, r["group"], r["group"])
            self._set_item(self.param_table, i, 1, r["label"], r["key"], color)
            self._set_item(self.param_table, i, 2, _fmt(r["field"], r["current"]))
            self._set_item(self.param_table, i, 3, _fmt(r["field"], r["preset"]), color=color)
            self._set_item(self.param_table, i, 4, r["source"])
        self.param_table.setColumnWidth(0, 145)
        self.param_table.setColumnWidth(1, 140)
        self.param_table.setColumnWidth(2, 90)
        self.param_table.setColumnWidth(3, 90)
        self.param_table.setColumnWidth(4, 70)
        self.param_table.horizontalHeader().setStretchLastSection(True)

        diffs = [r for r in rows if r["diff"]]
        self.diff_note.setText(
            f"{len(diffs)} 项与当前不同" if diffs else "与当前工作区完全一致")
        self.btn_copy_diff.setEnabled(bool(diffs))
        self.diff_table.setRowCount(len(diffs))
        for i, r in enumerate(diffs):
            self._set_item(self.diff_table, i, 0, r["group"], r["group"])
            self._set_item(self.diff_table, i, 1, r["label"], r["key"])
            self._set_item(self.diff_table, i, 2, _fmt(r["field"], r["current"]))
            self._set_item(self.diff_table, i, 3, _fmt(r["field"], r["preset"]), color="#1d4ed8")
        self.diff_table.resizeColumnsToContents()
        self.diff_table.setColumnWidth(0, 220)
        self.diff_table.horizontalHeader().setStretchLastSection(True)

    def _copy_diff(self):
        diffs = [r for r in self._rows_cache if r.get("diff")]
        if not diffs:
            return
        lines = [f"{r['group']} / {r['label']}（{r['key']}）："
                 f"{_fmt(r['field'], r['current'])} → {_fmt(r['field'], r['preset'])}"
                 for r in diffs]
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        self.diff_note.setText(f"已复制 {len(diffs)} 项差异到剪贴板")

    def _fill_conditions(self, resolved: dict):
        rows = resolved.get("pressure_conditions") or []
        self.cond_table.setRowCount(len(rows))
        for i, c in enumerate(rows):
            self._set_item(self.cond_table, i, 0, _kind_text(c.get("kind")))
            self._set_item(self.cond_table, i, 1, c.get("tag") or "—")
            self._set_item(self.cond_table, i, 2, _condition_physical(c))
            self._set_item(self.cond_table, i, 3, "%.6g ns" % float(c.get("duration_ns") or 0))
            self._set_item(self.cond_table, i, 4, c.get("note") or "")
        self.cond_table.resizeColumnsToContents()
        self.cond_table.setColumnWidth(4, 260)
        self.cond_table.horizontalHeader().setStretchLastSection(True)

    # ------------------------------------------------------------ 动作
    def _apply(self):
        p = self._selected()
        if p:
            self.result_action, self.result_name = "apply", p.name
            self.accept()

    def _edit(self):
        p = self._selected()
        if p:
            self.result_action, self.result_name = "edit", p.name
            self.accept()

    def _duplicate(self):
        p = self._selected()
        if not p:
            return
        suggested = preset_store.unique_name(p.name + " 副本", set(preset_store.all_names()))
        dlg = PresetNameDialog(self, "复制预设", suggested, p.description)
        if dlg.exec_() != QtWidgets.QDialog.Accepted:
            return
        name, desc = dlg.values()
        try:
            new = preset_store.duplicate(p.name, name, self.current_cfg)
            if desc != p.description:
                preset_store.update(new.name, preset_store.resolve(new, self.current_cfg),
                                    description=desc)
            self._selected_name = new.name
            self.refresh()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "复制失败", str(e))

    def _rename(self):
        p = self._selected()
        if not p or p.builtin:
            return
        text, ok = QtWidgets.QInputDialog.getText(self, "重命名预设", "新名称：",
                                                  text=p.name)
        if not ok:
            return
        try:
            new = preset_store.rename(p.name, text)
            self._selected_name = new.name
            self.refresh()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "重命名失败", str(e))

    def _delete(self):
        p = self._selected()
        if not p or p.builtin:
            return
        r = QtWidgets.QMessageBox.question(
            self, "删除预设",
            f"确定删除「{p.name}」吗？\n\n"
            "只会从 presets.yaml 删除这条预设，不会删除 config.yaml、轨迹和已有结果。\n"
            "写文件前会自动保留一份 presets.yaml.bak。",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No)
        if r != QtWidgets.QMessageBox.Yes:
            return
        try:
            preset_store.delete(p.name)
            self._selected_name = ""
            self.refresh()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "删除失败", str(e))

    def _new(self):
        default = "我的预设_" + time.strftime("%Y%m%d_%H%M")
        dlg = PresetNameDialog(self, "新建预设（当前参数）", default, "")
        if dlg.exec_() != QtWidgets.QDialog.Accepted:
            return
        name, desc = dlg.values()
        try:
            p = preset_store.save_from_config(name, desc, self.current_cfg)
            self._selected_name = p.name
            self.refresh()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "新建失败", str(e))

    def _import(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "导入预设", "", "YAML (*.yaml *.yml)")
        if not path:
            return
        try:
            items = preset_store.read_yaml(path)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导入失败", str(e))
            return
        imported = 0
        for p in items:
            existing = preset_store.get(p.name)
            if existing:
                choice = self._ask_conflict(p.name, existing.builtin)
                if choice == "skip":
                    continue
                if choice == "rename":
                    p.name = preset_store.unique_name(p.name, set(preset_store.all_names()))
                elif choice == "overwrite" and existing.builtin:
                    p.name = preset_store.unique_name(p.name, set(preset_store.all_names()))
            try:
                preset_store.put_preset(p, overwrite=bool(existing and not existing.builtin
                                                          and p.name == existing.name))
                imported += 1
            except Exception as e:
                QtWidgets.QMessageBox.warning(self, "导入项失败", f"{p.name}\n{e}")
        self.refresh()
        QtWidgets.QMessageBox.information(self, "导入完成", f"已导入 {imported} 个预设。")

    def _ask_conflict(self, name: str, builtin: bool) -> str:
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("名称冲突")
        box.setIcon(QtWidgets.QMessageBox.Question)
        if builtin:
            box.setText(f"「{name}」与内置预设重名。\n内置预设不能覆盖，只能另存为新名称或跳过。")
            b_rename = box.addButton("另存为…", QtWidgets.QMessageBox.AcceptRole)
            b_skip = box.addButton("跳过", QtWidgets.QMessageBox.RejectRole)
            box.addButton("取消", QtWidgets.QMessageBox.DestructiveRole)
            box.exec_()
            clicked = box.clickedButton()
            if clicked is b_rename:
                return "rename"
            if clicked is b_skip:
                return "skip"
            return "skip"
        box.setText(f"已经有一个名为「{name}」的预设。")
        b_over = box.addButton("覆盖", QtWidgets.QMessageBox.AcceptRole)
        b_rename = box.addButton("另存为…", QtWidgets.QMessageBox.ActionRole)
        b_skip = box.addButton("跳过", QtWidgets.QMessageBox.RejectRole)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is b_over:
            return "overwrite"
        if clicked is b_rename:
            return "rename"
        return "skip"

    def _export(self):
        p = self._selected()
        if not p:
            return
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("导出预设")
        box.setText("导出当前选中的预设，还是全部预设？")
        b_one = box.addButton("导出所选", QtWidgets.QMessageBox.AcceptRole)
        b_all = box.addButton("导出全部", QtWidgets.QMessageBox.ActionRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.exec_()
        names = None
        if box.clickedButton() is b_one:
            names = [p.name]
        elif box.clickedButton() is not b_all:
            return
        default = os.path.join(os.path.expanduser("~"), "Desktop",
                               "ITIM2_预设_" + time.strftime("%Y%m%d_%H%M") + ".yaml")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出预设", default, "YAML (*.yaml)")
        if not path:
            return
        try:
            preset_store.export_yaml(names, path, self.current_cfg)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "导出失败", str(e))
            return
        QtWidgets.QMessageBox.information(self, "已导出", path)
