# -*- coding: utf-8 -*-
"""界面样式（QSS）

Qt 的样式表不支持用 CSS 的 border 三角来画下拉箭头，
必须给 `::down-arrow` / `::up-arrow` 提供真实图片。
这里在导入时用纯 Python 现画几张 PNG（不依赖 Qt，也不依赖外部素材），
再把路径替换进 QSS 模板。
"""
import os
import re
import struct
import tempfile
import threading
import zlib

from . import runtime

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

# 随程序自带的中文字体。macOS 有 PingFang，Linux/WSL 往往一个中文字体都没有，
# 不注册就会整屏方块。字体用 SIL OFL 授权，可以随程序分发。
_FONT_DIR = os.path.join(runtime.assets_dir(), "fonts")


def load_bundled_fonts():
    """把 assets/fonts 里的字体注册到 Qt，返回注册到的字体族名。"""
    try:
        from .qt_compat import QFontDatabase
    except Exception:
        return []
    fams = []
    if not os.path.isdir(_FONT_DIR):
        return fams
    for name in sorted(os.listdir(_FONT_DIR)):
        if name.lower().endswith((".otf", ".ttf", ".ttc")):
            fid = QFontDatabase.addApplicationFont(os.path.join(_FONT_DIR, name))
            if fid >= 0:
                try:
                    fams.extend(QFontDatabase.applicationFontFamilies(fid))
                except Exception:
                    pass
    # 去重，保持注册顺序
    return list(dict.fromkeys(fams))


def resolve_ui_font_family(loaded=None):
    """选出当前系统确实可用、且能显示中文的界面字体。

    Qt 对 QSS 里 font-family 的逗号列表支持并不一致（有些版本只取第一个），
    所以这里直接解析出一个确定的族名：
      1) 优先用随包自带的 Noto Sans CJK SC（Linux/WSL）；
      2) Windows 同样优先用随包字体，自带字体不可用时再回退系统字体；
      3) macOS 优先用系统原生苹方，缺失时再回退随包字体；
      4) 都没有时退回 Qt 默认字体，并在 stderr 给出明确提示。
    这样即使 WSL 是刚装好的精简 Ubuntu（没有 fonts-noto-cjk），界面也不会整屏方块。
    """
    import sys as _sys
    try:
        from .qt_compat import QFontDatabase
    except Exception:
        return "Noto Sans CJK SC" if not _sys.platform.startswith(("darwin", "win")) else (
            "PingFang SC" if _sys.platform.startswith("darwin") else "Microsoft YaHei")

    available = set(QFontDatabase.families())
    if loaded:
        available.update(loaded)

    if _sys.platform.startswith("darwin"):
        preferred = ["PingFang SC", "Hiragino Sans GB", "Heiti SC",
                     "Noto Sans CJK SC"]
    elif _sys.platform.startswith("win"):
        preferred = ["Noto Sans CJK SC", "Microsoft YaHei", "SimHei"]
    else:
        preferred = ["Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                     "WenQuanYi Zen Hei", "WenQuanYi Micro Hei",
                     "Droid Sans Fallback", "AR PL UMing CN"]

    for fam in preferred:
        if fam in available:
            return fam

    # 兜底：从已安装字体里挑一个名字像中文字体的。
    keys = ("CJK", "Han", "Hei", "Ming", "Song", "Kai", "YaHei",
            "PingFang", "WenQuanYi", "Droid Sans Fallback")
    for fam in sorted(available):
        if any(k.lower() in fam.lower() for k in keys):
            return fam

    fallback = QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()
    print("[font] 未找到可用的中文字体，界面可能显示方块。"
          "请安装 fonts-noto-cjk，或确认 08_gui/assets/fonts 未被删除。",
          file=_sys.stderr)
    return fallback


def ui_font_family():
    """兼容旧调用：按平台给出界面字体族名。"""
    return resolve_ui_font_family()


def _platform_default_font():
    """不访问 QFontDatabase 的平台默认族名（用于模块导入时的静态 QSS）。"""
    import sys as _sys
    if _sys.platform.startswith("darwin"):
        return "PingFang SC"
    if _sys.platform.startswith("win"):
        return "Microsoft YaHei"
    return "Noto Sans CJK SC"


def font_supports_chinese(family):
    """检查指定字体族是否真的包含常用汉字字形。"""
    try:
        from .qt_compat import QFont, QFontMetrics
    except Exception:
        return False
    fm = QFontMetrics(QFont(family))
    # 必须走 inFontUcs4(ord(ch))：PySide6 对 str 字符的隐式转换有 bug
    # （如 U+7701「省」inFont() 误报 False，但字形明明存在、advance 正常）。
    return all(fm.inFontUcs4(ord(ch)) for ch in "肽省心分子模拟报告")


def qss_for(family=None, scale=None):
    """生成绑定到指定字体族的 QSS；scale 为界面字体缩放系数。"""
    return _scale_qss_px(
        QSS_TEMPLATE.replace("__UI_FONT__", family or _platform_default_font()),
        current_font_scale() if scale is None else scale)


# ---------------------------------------------------------------- 字体缩放
# 设置里的「字体大小」= 把 QSS 里所有 px 尺寸（字号/内边距/圆角/控件高度）
# 按同一系数缩放，界面比例保持不变、整体变大变小。图标尺寸除外
# （down-arrow/spin 箭头绑定的是按原始尺寸生成的 PNG，缩放会糊）。
SCALE_MIN, SCALE_MAX = 0.85, 1.5
FONT_SCALE_PRESETS = [
    ("小（90%）", 0.90),
    ("标准（100%）", 1.00),
    ("大（115%）", 1.15),
    ("特大（130%）", 1.30),
    ("超大（150%）", 1.50),
]
BASE_FONT_PX = 13          # QSS 里 QWidget 的基准字号

_SCALE = 1.0
_SCALE_LOCK = threading.Lock()
_PX_RE = re.compile(r"(\d+(?:\.\d+)?)px")
_PROP_RE = re.compile(r"\s*(-?[a-z-]+)\s*:")
# 内边距/外边距用阻尼系数（字号增量的一半）：文本本身已按字号放大，
# padding 不必线性放大，否则按钮条/导出按钮排在 1024 宽的窗口会放不下。
_DAMP_PROPS = ("padding", "margin")


def clamp_font_scale(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 1.0
    return max(SCALE_MIN, min(SCALE_MAX, v))


def set_font_scale(scale):
    """记录当前缩放系数（立即影响 qss_for / scaled_px）。"""
    global _SCALE
    with _SCALE_LOCK:
        _SCALE = clamp_font_scale(scale)
    return _SCALE


def current_font_scale():
    return _SCALE


def scaled_px(n, scale=None):
    """Python 侧固定尺寸（侧栏宽、行高…）按同一系数缩放，与 QSS 保持一致。"""
    s = current_font_scale() if scale is None else scale
    return max(1, int(round(float(n) * s)))


def scaled_row_px(n, scale=None):
    """参数行内部固定宽度的「阻尼」缩放。

    侧栏/导航可以跟着字号全量放大，但参数行必须保证 1024×720 窗口在
    最大字号（150%）下仍无横向滚动：说明列会先被压缩，行内标签列与
    编辑器列只放大字号增量的一半（1.0→1.0，1.3→1.15，1.5→1.25）。
    """
    s = current_font_scale() if scale is None else scale
    return max(1, int(round(float(n) * (1.0 + (s - 1.0) * 0.5))))


def _fmt_px(v):
    v = round(v, 2)
    return ("%d" % int(v)) if v == int(v) else ("%g" % v)


def _scale_qss_px(qss, scale):
    scale = clamp_font_scale(scale)
    if scale == 1.0:
        return qss
    damp = 1.0 + (scale - 1.0) * 0.5
    out = []
    for line in qss.splitlines():
        if "image:" in line:      # 图标尺寸绑定 PNG 原始大小，不缩放
            out.append(line)
            continue
        m = _PROP_RE.match(line)
        factor = damp if (m and any(
            m.group(1).startswith(p) for p in _DAMP_PROPS)) else scale
        out.append(_PX_RE.sub(
            lambda mm, f=factor: _fmt_px(float(mm.group(1)) * f) + "px", line))
    return "\n".join(out)


def scaled_qss(text):
    """把【控件级内联样式 / 富文本 HTML】里的 px 尺寸按当前字体缩放。

    全局 QSS 走 qss_for() 缩放；但弹窗内联样式表、导航委托的像素字号、
    QTextBrowser 里的 HTML（名词解释/报告预览/预设预览）都是写死 px 的，
    不接进来就会出现"放大后有的字还是小"。弹窗在打开时构造，
    用当时的缩放系数即可；常驻控件由主窗口在切换字号时重设。
    """
    return _scale_qss_px(text, current_font_scale())


def apply_ui_font(app, scale=None):
    """注册随包字体、解析中文字体、应用 QSS；返回最终字体族名。

    scale 不传时保持当前缩放（模块级 _SCALE）；run() 启动时会把
    ui_settings 里保存的缩放先 set_font_scale() 再调到这里。
    """
    from .qt_compat import QFont
    if scale is not None:
        set_font_scale(scale)
    loaded = load_bundled_fonts()
    family = resolve_ui_font_family(loaded)
    app.setFont(QFont(family))
    app.setStyleSheet(qss_for(family))
    return family


QSS_TEMPLATE = """
/* =====================================================================
   肽省心 设计规范 v1.4
   底色 #f5f7fa / 卡片 #ffffff / 分隔线 #e8ecf1 / 主色 #2563eb
   正文 13px，标题 20px，说明 12px；圆角卡片 12px、输入 8px
   ===================================================================== */
* { font-family: "__UI_FONT__"; }
QMainWindow, QWidget#Root, QStackedWidget { background: #f5f7fa; }
QWidget { font-size: 13px; color: #0f172a; }
QToolTip { background: #111827; color: #f9fafb; border: none; padding: 6px 8px;
           border-radius: 6px; font-size: 12px; }

/* ---------- 左侧导航 ---------- */
QFrame#Sidebar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #ffffff, stop:0.72 #ffffff, stop:1 #f7faff);
    border-right: 1px solid #e6edf5;
}
QWidget#Brand { background: transparent; border-bottom: 1px solid #f2f6fb; }
QLabel#BrandName { font-size: 15px; font-weight: 700; color: #0f172a; }
QLabel#BrandSub  { font-size: 10px; color: #94a3b8; }
QLabel#BrandSlogan { font-size: 10.5px; color: #718096; }
QLabel#NavSection { font-size: 10px; font-weight: 700; color: #94a3b8;
                    letter-spacing: 1px; padding: 14px 14px 6px 14px; }
QListWidget#Nav { background: transparent; border: none; padding: 2px 0 8px 0; outline: none; }
QListWidget#Nav::item { padding: 0; margin: 0; border: none; background: transparent; }
QListWidget#Nav::item:hover, QListWidget#Nav::item:selected { background: transparent; }
QListWidget#Nav QScrollBar:vertical { background: transparent; width: 6px;
                                      margin: 4px 2px 4px 0; }
QListWidget#Nav QScrollBar::handle:vertical { background: #dbe3ec; border-radius: 3px;
                                               min-height: 28px; }
QListWidget#Nav QScrollBar::handle:vertical:hover { background: #c6d0dc; }
QFrame#SideFoot { background: rgba(248, 250, 253, 0.72); border-top: 1px solid #eef2f7; }

/* ---------- 顶部操作栏 ---------- */
QFrame#Topbar { background: #ffffff; border-bottom: 1px solid #e8ecf1; }
QLabel#Crumb { font-size: 12.5px; color: #64748b; }
QLabel#Crumb b { color: #0f172a; }
QLabel#AppSub { font-size: 11px; color: #94a3b8; }

/* ---------- 页面标题 ---------- */
QLabel#PageTitle { font-size: 20px; font-weight: 700; color: #0f172a; }
QLabel#PageHint  { font-size: 12.5px; color: #64748b; }
QLabel#PageStep  { font-size: 11px; font-weight: 700; color: #2563eb;
                   background: #eef4ff; border-radius: 9px; padding: 2px 9px; }

/* ---------- 卡片 ---------- */
QFrame#Card { background: #ffffff; border: 1px solid #e8ecf1; border-radius: 12px; }
QLabel#CardTitle { font-size: 14px; font-weight: 700; color: #0f172a; }
QLabel#CardNote  { font-size: 12px; color: #94a3b8; }
QLabel#ParamLabel { font-size: 13px; color: #334155; }
QLabel#ParamDesc  { font-size: 12px; color: #7b8794; }
QLabel#GroupNote  { font-size: 11.5px; color: #94a3b8; }
QLabel#Unit      { font-size: 12px; color: #94a3b8; }
QFrame#Divider { background: #eef1f5; border: none; max-height: 1px; min-height: 1px; }

/* ---------- 按钮 ---------- */
QPushButton { border: 1px solid #dfe4ea; background: #ffffff; border-radius: 8px;
              padding: 7px 14px; color: #1e293b; }
QPushButton:hover { background: #f8fafc; border-color: #cbd5e1; }
QPushButton:pressed { background: #f1f5f9; }
QPushButton:disabled { color: #a8b0ba; background: #f8fafc; border-color: #edf0f3; }
QPushButton#Primary { background: #2563eb; border-color: #2563eb; color: #ffffff; font-weight: 600; }
QPushButton#Primary:hover { background: #1d4ed8; border-color: #1d4ed8; }
QPushButton#Primary:pressed { background: #1e40af; }
QPushButton#Primary:disabled { background: #bfd3fb; border-color: #bfd3fb; color: #ffffff; }
QPushButton#Danger { color: #b91c1c; border-color: #f0d2d2; background: #fffafa; }
QPushButton#Danger:hover { background: #fef2f2; border-color: #f3bcbc; }
QPushButton#DangerGhost { border: none; background: transparent; color: #b91c1c; padding: 6px 9px; }
QPushButton#DangerGhost:hover { background: #fef2f2; border-radius: 7px; }
QPushButton#DangerGhost:disabled { color: #c8cdd5; background: transparent; }
QPushButton#Ghost { border: none; background: transparent; color: #475569; padding: 6px 9px; }
QPushButton#Ghost:hover { background: #f1f5f9; border-radius: 7px; }
QPushButton#Link { border: none; background: transparent; color: #2563eb; padding: 2px 4px; }
QPushButton#Link:hover { color: #1d4ed8; text-decoration: underline; }

QPushButton#Pill { border-radius: 13px; padding: 5px 13px; font-size: 12px; font-weight: 600; }
QPushButton#PillOk   { border-radius: 13px; padding: 5px 13px; font-size: 12px;
                       font-weight: 600; color: #067647; background: #ecfdf3;
                       border: 1px solid #c7f0da; }
QPushButton#PillWarn { border-radius: 13px; padding: 5px 13px; font-size: 12px;
                       font-weight: 600; color: #b45309; background: #fffbeb;
                       border: 1px solid #fde9b8; }
QPushButton#PillErr  { border-radius: 13px; padding: 5px 13px; font-size: 12px;
                       font-weight: 600; color: #b91c1c; background: #fef2f2;
                       border: 1px solid #f6d3d3; }

QToolButton#Preset { border: 1px solid #dfe4ea; border-radius: 8px; padding: 6px 12px;
                     background: #ffffff; color: #1e293b; }
QToolButton#Preset:hover { border-color: #2563eb; color: #1d4ed8; }
QToolButton#Preset::menu-indicator { image: none; width: 0; }

/* ---------- 输入控件 ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit, QPlainTextEdit#PathBox {
    border: 1px solid #dfe4ea; border-radius: 8px; padding: 6px 9px; background: #ffffff;
    min-height: 20px; selection-background-color: #dbeafe; }
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover { border-color: #c7d2e0; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border-color: #2563eb; background: #ffffff; }
QLineEdit[readOnly="true"], QLineEdit[locked="true"],
QSpinBox[locked="true"], QDoubleSpinBox[locked="true"],
QComboBox[locked="true"] { background: #f8fafc; color: #64748b; border-color: #e8ecf1; }

QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right;
    width: 26px; border: none; border-left: 1px solid #f1f4f8; background: transparent; }
QComboBox::down-arrow { image: url("%(A)s/arrow_down.png"); width: 13px; height: 13px; }
QComboBox::down-arrow:on { image: url("%(A)s/arrow_down_on.png"); }
QComboBox::down-arrow:disabled { image: url("%(A)s/arrow_down_dis.png"); }
QComboBox QAbstractItemView { border: 1px solid #e8ecf1; background: #ffffff;
    selection-background-color: #eef4ff; selection-color: #1d4ed8; padding: 4px; outline: none; }

QSpinBox, QDoubleSpinBox { padding-right: 20px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 19px; height: 50%%; border: none; border-left: 1px solid #f1f4f8;
    background: transparent; border-top-right-radius: 8px; }
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 19px; height: 50%%; border: none; border-left: 1px solid #f1f4f8;
    background: transparent; border-bottom-right-radius: 8px; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background: #f1f5f9; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("%(A)s/spin_up.png"); width: 9px; height: 9px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("%(A)s/spin_down.png"); width: 9px; height: 9px; }
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover { image: url("%(A)s/spin_up_hover.png"); }
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover { image: url("%(A)s/spin_down_hover.png"); }
QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off, QDoubleSpinBox::up-arrow:disabled {
    image: url("%(A)s/arrow_down_dis.png"); width: 9px; height: 9px; }

QCheckBox { spacing: 7px; color: #334155; }
QCheckBox::indicator { width: 16px; height: 16px; }

/* ---------- 多选下拉 ---------- */
QToolButton#MultiSelect { border: 1px solid #dfe4ea; border-radius: 8px; padding: 6px 9px;
    background: #ffffff; text-align: left; min-height: 20px; color: #334155; }
QToolButton#MultiSelect:hover { border-color: #2563eb; }
QToolButton#MultiSelect::menu-indicator { image: none; width: 0; }

/* ---------- ⓘ 提示按钮 ---------- */
QToolButton#InfoIcon { border: none; background: transparent; color: #b6c0cc;
    font-size: 12px; font-weight: 700; padding: 0; }
QToolButton#InfoIcon:hover { color: #2563eb; }

/* ---------- 高级折叠 ---------- */
QToolButton#AdvToggle { border: none; background: transparent; color: #64748b;
    font-size: 12px; font-weight: 600; text-align: left; padding: 9px 0 3px 0; }
QToolButton#AdvToggle:hover { color: #2563eb; }

/* ---------- 表格 ---------- */
QTableWidget, QTableView { border: 1px solid #e8ecf1; border-radius: 9px;
    background: #ffffff; gridline-color: #f1f4f8; alternate-background-color: #fbfcfd;
    selection-background-color: #eef4ff; selection-color: #1d4ed8; }
QHeaderView::section { background: #f8fafc; border: none; border-bottom: 1px solid #e8ecf1;
    border-right: 1px solid #f1f4f8; padding: 8px 10px; color: #5b6776;
    font-weight: 600; font-size: 12px; }
QTableWidget::item { padding: 5px 7px; border-bottom: 1px solid #f6f8fa; }
QTableCornerButton::section { background: #f8fafc; border: none; }

/* ---------- 日志 ---------- */
QPlainTextEdit#Log { background: #0b1220; color: #cbd5e1; border: none;
    border-radius: 10px; padding: 12px; font-family: Menlo, "Cascadia Mono", "Courier New";
    font-size: 11.5px; selection-background-color: #1e3a8a; }

/* ---------- 进度条 ---------- */
QProgressBar { border: none; background: #e9edf3; border-radius: 5px;
    height: 10px; text-align: center; color: transparent; }
QProgressBar::chunk { background: #2563eb; border-radius: 5px; }

/* ---------- 标签页 ---------- */
QTabWidget::pane { border: none; background: transparent; top: -1px; }
QTabBar::tab { background: transparent; color: #64748b; padding: 9px 18px;
    border: none; border-bottom: 2px solid transparent; margin-right: 6px; font-size: 13px; }
QTabBar::tab:hover { color: #1e293b; }
QTabBar::tab:selected { color: #1d4ed8; font-weight: 600; border-bottom: 2px solid #2563eb; }

/* ---------- 统计卡片 ---------- */
QFrame#StatTile { background: #ffffff; border: 1px solid #e8ecf1; border-radius: 11px; }
QLabel#StatLabel { font-size: 11.5px; color: #94a3b8; }
QLabel#StatValue { font-size: 20px; font-weight: 700; color: #0f172a; }
QLabel#StatSub   { font-size: 11.5px; color: #7b8794; }

/* ---------- 提示条 ---------- */
QLabel#BannerWarn { background: #fffbeb; color: #92400e; border: 1px solid #fde9b8;
    border-radius: 9px; padding: 10px 13px; font-size: 12.2px; }
QLabel#BannerInfo { background: #eff6ff; color: #1e40af; border: 1px solid #dbeafe;
    border-radius: 9px; padding: 10px 13px; font-size: 12.2px; }
QLabel#EmptyState { color: #94a3b8; font-size: 12.5px; }

/* ---------- 状态栏 ---------- */
QStatusBar { background: #ffffff; border-top: 1px solid #e8ecf1; color: #64748b;
             font-size: 11.5px; }
QStatusBar::item { border: none; }
QLabel#StatusText { color: #64748b; font-size: 11.5px; }

/* ---------- 滚动条 ---------- */
QScrollBar:vertical { background: transparent; width: 11px; margin: 2px 2px 2px 0; }
QScrollBar::handle:vertical { background: #d5dbe4; border-radius: 5px; min-height: 36px; }
QScrollBar::handle:vertical:hover { background: #b9c2ce; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 0 2px 2px 2px; }
QScrollBar::handle:horizontal { background: #d5dbe4; border-radius: 5px; min-width: 36px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: transparent; }
QSplitter::handle { background: #eef1f5; }

/* ---------- 菜单栏 / 菜单 ---------- */
QMenuBar { background: #ffffff; border-bottom: 1px solid #e8ecf1; padding: 2px 10px; }
QMenuBar::item { background: transparent; padding: 4px 10px; border-radius: 6px; }
QMenuBar::item:selected { background: #f1f5f9; }
QMenu { background: #ffffff; border: 1px solid #e8ecf1; border-radius: 8px; padding: 6px; }
QMenu::item { padding: 7px 26px 7px 12px; border-radius: 6px; color: #1e293b; }
QMenu::item:selected { background: #eef4ff; color: #1d4ed8; }
QMenu::separator { height: 1px; background: #eef1f5; margin: 4px 8px; }

/* ---------- 禁用态 ---------- */
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled { background: #f8fafc; color: #b9c2ce; border-color: #edf0f3; }
QTableWidget QComboBox { padding: 2px 6px; border-radius: 6px; }
QTableWidget QLineEdit { padding: 2px 6px; }

/* ---------- 对话框 ---------- */
QDialog { background: #ffffff; }
QDialog QLabel#DlgTitle { font-size: 16px; font-weight: 700; color: #0f172a; }
QDialog QLabel#DlgSub { font-size: 12px; color: #94a3b8; }
QFrame#PresetFooter { background: #f8fafc; border: 1px solid #e8ecf1; border-radius: 10px; }
QFrame#PresetFooter QFrame#ActionDivider { background: #dbe3ec; border: none; }
QListWidget#CheckList { border: 1px solid #e8ecf1; border-radius: 10px; background: #ffffff;
    padding: 4px; outline: none; }
QListWidget#CheckList::item { padding: 7px 8px; border-radius: 6px; }
""" % {"A": _A}

# 兼容旧代码（shot.py / functest.py 仍可能直接取 QSS）。
QSS = qss_for()

LEVEL_COLOR = {"error": "#dc2626", "warn": "#d97706", "info": "#059669"}
