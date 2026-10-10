# -*- coding: utf-8 -*-
"""界面样式（QSS）

Qt 的样式表不支持用 CSS 的 border 三角来画下拉箭头，
必须给 `::down-arrow` / `::up-arrow` 提供真实图片。
这里在导入时用纯 Python 现画几张 PNG（不依赖 Qt，也不依赖外部素材），
再把路径替换进 QSS 模板。
"""
import os
import struct
import tempfile
import zlib

# --------------------------------------------------------------------------
# 极简 PNG 写出（RGBA，无过滤），用来画箭头
# --------------------------------------------------------------------------
def _png_bytes(w, h, px):
    raw = bytearray()
    for y in range(h):
        raw.append(0)  # filter: none
        for x in range(w):
            r, g, b, a = px(x, y)
            raw += bytes((r, g, b, a))

    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _seg_dist(px_, py_, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return ((px_ - x1) ** 2 + (py_ - y1) ** 2) ** 0.5
    t = ((px_ - x1) * dx + (py_ - y1) * dy) / float(dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return ((px_ - (x1 + t * dx)) ** 2 + (py_ - (y1 + t * dy)) ** 2) ** 0.5


def _chevron(size, color, up=False, weight=1.5, ss=3):
    """一只 V 形（或倒 V）箭头，抗锯齿用超采样实现。"""
    r, g, b = _hex(color)
    s = size - 1
    pad = size * 0.24
    y_far, y_near = (size - 1 - pad, pad) if up else (pad, size - 1 - pad)
    x1, x2, xm = pad, size - 1 - pad, size / 2.0 - 0.5

    def shade(x, y):
        hit = 0
        for sy in range(ss):
            for sx in range(ss):
                p = x + (sx + 0.5) / ss - 0.5
                q = y + (sy + 0.5) / ss - 0.5
                d = min(_seg_dist(p, q, x1, y_far, xm, y_near),
                        _seg_dist(p, q, xm, y_near, x2, y_far))
                if d <= weight / 2.0:
                    hit += 1
        return hit * 255 // (ss * ss)

    return _png_bytes(size, size, lambda x, y: (r, g, b, shade(x, y)))


def _tri(size, color, up=False, ss=3):
    """实心小三角，给微调按钮用。"""
    r, g, b = _hex(color)
    pad = size * 0.22
    top, bot = pad, size - 1 - pad
    if up:
        top, bot = bot, top
    height = abs(bot - top) or 1.0
    xm = size / 2.0 - 0.5

    def shade(x, y):
        hit = 0
        for sy in range(ss):
            for sx in range(ss):
                p = x + (sx + 0.5) / ss - 0.5
                q = y + (sy + 0.5) / ss - 0.5
                t = (q - top) / height            # 0 = 顶点行
                if not (0.0 <= t <= 1.0):
                    continue
                half = (size / 2.0 - pad) * t
                if abs(p - xm) <= half:
                    hit += 1
        return hit * 255 // (ss * ss)

    return _png_bytes(size, size, lambda x, y: (r, g, b, shade(x, y)))


_ASSET_DIR = os.path.join(tempfile.gettempdir(), "itim2_gui_qss")
_ICONS = {
    "arrow_down.png": lambda: _chevron(14, "#6b7280"),
    "arrow_down_on.png": lambda: _chevron(14, "#2563eb"),
    "arrow_down_dis.png": lambda: _chevron(14, "#c4c9d1"),
    "spin_up.png": lambda: _tri(9, "#6b7280", up=True),
    "spin_down.png": lambda: _tri(9, "#6b7280"),
    "spin_up_hover.png": lambda: _tri(9, "#2563eb", up=True),
    "spin_down_hover.png": lambda: _tri(9, "#2563eb"),
}


def _build_assets():
    os.makedirs(_ASSET_DIR, exist_ok=True)
    for name, fn in _ICONS.items():
        path = os.path.join(_ASSET_DIR, name)
        data = fn()
        # 内容变了才写盘，避免每次启动都动磁盘
        if not (os.path.exists(path) and open(path, "rb").read() == data):
            with open(path, "wb") as fh:
                fh.write(data)
    return _ASSET_DIR.replace("\\", "/")


_A = _build_assets()

QSS = """
* { font-family: "PingFang SC", "Helvetica Neue", "Arial"; }
QMainWindow, QWidget#Root { background: #f4f6f9; }
QWidget { font-size: 13px; color: #1f2937; }

/* ---- 顶部工具栏 ---- */
QFrame#Toolbar { background: #ffffff; border-bottom: 1px solid #e5e7eb; }
QLabel#AppTitle { font-size: 15px; font-weight: 700; color: #111827; }
QLabel#AppSub   { font-size: 12px; color: #9ca3af; }

QPushButton { border: 1px solid #e5e7eb; background: #fff; border-radius: 7px;
              padding: 6px 13px; color: #1f2937; }
QPushButton:hover { background: #f9fafb; }
QPushButton:pressed { background: #f3f4f6; }
QPushButton#Primary { background: #2563eb; border-color: #2563eb; color: #fff; font-weight: 600; }
QPushButton#Primary:hover { background: #1d4ed8; }
QPushButton#Primary:disabled { background: #93c5fd; border-color: #93c5fd; }
QPushButton#Ghost { color: #6b7280; }

/* ---- 左侧导航 ---- */
QListWidget#Nav { background: #fff; border: none; border-right: 1px solid #e5e7eb;
                  padding: 10px 8px; outline: none; }
QListWidget#Nav::item { padding: 9px 11px; border-radius: 8px; color: #374151; margin-bottom: 2px; }
QListWidget#Nav::item:hover { background: #f3f4f6; }
QListWidget#Nav::item:selected { background: #eff6ff; color: #2563eb; font-weight: 600; }

/* ---- 卡片 ---- */
QFrame#Card { background: #fff; border: 1px solid #e5e7eb; border-radius: 11px; }
QLabel#CardTitle { font-size: 13.5px; font-weight: 700; color: #111827; padding-top: 4px; }
QLabel#PageTitle { font-size: 17px; font-weight: 700; color: #111827; }
QLabel#PageHint  { font-size: 12.5px; color: #6b7280; }
QLabel#ParamLabel { font-size: 13px; color: #374151; }
QLabel#ParamDesc  { font-size: 12.3px; color: #6b7280; }
QLabel#GroupNote  { font-size: 12px; color: #9ca3af; }

/* ---- 输入控件 ---- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit, QPlainTextEdit#PathBox {
    border: 1px solid #d1d5db; border-radius: 7px; padding: 5px 8px; background: #fff;
    min-height: 20px; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #2563eb; }
QLineEdit[readOnly="true"], QLineEdit[locked="true"],
QSpinBox[locked="true"], QDoubleSpinBox[locked="true"],
QComboBox[locked="true"] { background: #f9fafb; color: #6b7280; }

/* 下拉框：箭头必须是图片，Qt 不支持 CSS 三角形 */
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right;
    width: 24px; border: none; border-left: 1px solid #eef0f3; background: transparent; }
QComboBox::down-arrow { image: url("%(A)s/arrow_down.png"); width: 14px; height: 14px; }
QComboBox::down-arrow:on { image: url("%(A)s/arrow_down_on.png"); }
QComboBox::down-arrow:disabled { image: url("%(A)s/arrow_down_dis.png"); }
QComboBox QAbstractItemView { border: 1px solid #e5e7eb; background: #fff;
    selection-background-color: #eff6ff; selection-color: #2563eb; padding: 3px; outline: none; }

/* 数值框：微调按钮 */
QSpinBox, QDoubleSpinBox { padding-right: 20px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 19px; height: 50%%; border: none; border-left: 1px solid #eef0f3;
    background: transparent; }
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 19px; height: 50%%; border: none; border-left: 1px solid #eef0f3;
    background: transparent; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background: #f3f4f6; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("%(A)s/spin_up.png"); width: 9px; height: 9px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("%(A)s/spin_down.png"); width: 9px; height: 9px; }
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover { image: url("%(A)s/spin_up_hover.png"); }
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover { image: url("%(A)s/spin_down_hover.png"); }
QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off, QDoubleSpinBox::up-arrow:disabled {
    image: url("%(A)s/arrow_down_dis.png"); width: 9px; height: 9px; }

QCheckBox { spacing: 7px; }
QCheckBox::indicator { width: 16px; height: 16px; }

/* ---- 多选下拉 ---- */
QToolButton#MultiSelect { border: 1px solid #d1d5db; border-radius: 7px; padding: 5px 8px;
    background: #fff; text-align: left; min-height: 20px; }
QToolButton#MultiSelect:hover { border-color: #2563eb; }
QToolButton#MultiSelect::menu-indicator { image: none; width: 0; }

/* ---- ⓘ 提示按钮 ---- */
QToolButton#InfoIcon { border: none; background: transparent; color: #9ca3af;
    font-size: 13px; font-weight: 700; padding: 0; }
QToolButton#InfoIcon:hover { color: #2563eb; }

/* ---- 高级折叠 ---- */
QToolButton#AdvToggle { border: none; background: transparent; color: #b45309;
    font-size: 12.5px; font-weight: 600; text-align: left; padding: 6px 0; }
QToolButton#AdvToggle:hover { color: #92400e; }

/* ---- 表格 ---- */
QTableWidget { border: 1px solid #e5e7eb; border-radius: 8px; background: #fff;
    gridline-color: #eef0f3; }
QHeaderView::section { background: #f9fafb; border: none; border-bottom: 1px solid #e5e7eb;
    border-right: 1px solid #eef0f3; padding: 6px 9px; color: #4b5563; font-weight: 600; }
QTableWidget::item { padding: 4px 6px; }

/* ---- 日志 ---- */
QPlainTextEdit#Log { background: #0f172a; color: #cbd5e1; border: none;
    font-family: Menlo, "Courier New"; font-size: 11.7px; }

/* ---- 进度条 ---- */
QProgressBar { border: none; background: #e5e7eb; border-radius: 5px;
    height: 9px; text-align: center; color: transparent; }
QProgressBar::chunk { background: #2563eb; border-radius: 5px; }

/* ---- 滚动条 ---- */
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #d1d5db; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #9ca3af; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollArea { border: none; background: transparent; }
""" % {"A": _A}

LEVEL_COLOR = {"error": "#dc2626", "warn": "#d97706", "info": "#059669"}
