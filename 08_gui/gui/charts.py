# -*- coding: utf-8 -*-
"""结果曲线图：从 05_analysis/data/*.csv 读数据并画图。

结果页承诺了"数值表 + 曲线图"，这里把曲线图真正做出来：
    RMSD 时间序列 / 回转半径 / 总 SASA / 每残基 RMSF /
    原子对距离（均值±标准差）/ 二级结构占比（堆叠）
"""
import glob
import os
import sys

import pandas as pd
from PyQt5 import QtWidgets, QtCore
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

from . import schema
from . import runtime
from .theme import current_font_scale as current_scale, scaled_px

import matplotlib
from matplotlib import font_manager


def _register_bundled_cjk_font():
    """把随包的 Noto Sans CJK SC 注册进 matplotlib，返回字体族名（失败返回 None）。

    matplotlib 默认的 DejaVu Sans 不含汉字。macOS 靠系统苹方还能撑住；
    Linux/WSL 往往一个中文字体都没有，每个汉字都会报
    "Glyph ... missing from font(s) DejaVu Sans"，图上全是方框。
    界面（Qt）已经用 theme.load_bundled_fonts() 注册了 assets/fonts 里的
    Noto Sans CJK SC（SIL OFL 授权，可随程序分发），这里对 matplotlib 做同样的事，
    让曲线图的中文不再依赖系统装了什么字体。
    """
    try:
        font_dir = os.path.join(runtime.assets_dir(), "fonts")
        if not os.path.isdir(font_dir):
            return None
        for name in sorted(os.listdir(font_dir)):
            if name.lower().endswith((".otf", ".ttf", ".ttc")):
                font_manager.fontManager.addfont(os.path.join(font_dir, name))
        path = os.path.join(font_dir, "NotoSansCJKsc-Regular.otf")
        if not os.path.exists(path):
            return None
        return str(font_manager.FontProperties(fname=path).get_name())
    except Exception:
        return None


_BUNDLED_CJK = _register_bundled_cjk_font()

# 各平台系统中文字体作后备；随包字体注册成功时排最前，保证跨平台表现一致。
if sys.platform.startswith("darwin"):
    _SYSTEM_CJK = ["PingFang SC", "Heiti SC", "Arial Unicode MS",
                   "Hiragino Sans GB", "STHeiti"]
elif sys.platform.startswith("win"):
    _SYSTEM_CJK = ["Microsoft YaHei", "SimHei"]
else:
    _SYSTEM_CJK = ["Noto Sans CJK SC", "Noto Sans SC", "WenQuanYi Zen Hei",
                   "WenQuanYi Micro Hei", "Droid Sans Fallback"]
matplotlib.rcParams["font.sans-serif"] = (
    ([_BUNDLED_CJK] if _BUNDLED_CJK else []) + _SYSTEM_CJK + ["DejaVu Sans"])
matplotlib.rcParams["axes.unicode_minus"] = False

SS_ORDER = [("H", "α-螺旋"), ("G", "3(10)-螺旋"), ("I", "π-螺旋"), ("E", "β-折叠"),
            ("B", "β-桥"), ("T", "转角"), ("S", "弯曲"), ("C", "卷曲")]

CHARTS = ["Y702 溶剂暴露 (SASA)", "RMSD 时间序列", "回转半径 Rg", "总 SASA",
          "每残基 RMSF", "原子对距离（均值±标准差）", "二级结构占比",
          "链间接触（多拷贝）"]


class ChartPanel(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.tags = []
        self.data_dir = None

        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.combo = QtWidgets.QComboBox()
        self.combo.addItems(CHARTS)
        self.combo.setMinimumContentsLength(14)
        self.combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumWidth(scaled_px(176))
        self.combo.setMaximumWidth(scaled_px(300))
        self.combo.currentIndexChanged.connect(lambda *_: self.redraw())
        self.btn_png = QtWidgets.QPushButton("保存 PNG")
        self.btn_png.setToolTip("把当前显示的曲线图保存为 PNG")
        self.btn_png.clicked.connect(lambda: self.save_png())
        self.btn_all = QtWidgets.QPushButton("导出全部")
        self.btn_all.setToolTip(f"一次导出全部 {len(CHARTS)} 张曲线图")
        self.btn_all.clicked.connect(lambda: self.export_all_clicked())
        self.lbl = QtWidgets.QLabel("")
        self.lbl.setObjectName("GroupNote")
        self.lbl.setMinimumWidth(0)
        self.lbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                               QtWidgets.QSizePolicy.Preferred)
        bar.addWidget(self.combo)
        bar.addWidget(self.btn_png)
        bar.addWidget(self.btn_all)
        bar.addWidget(self.lbl, 1)
        v.addLayout(bar)

        self.fig = Figure(figsize=(7.2, 3.0), dpi=100)
        self.fig.subplots_adjust(left=0.10, right=0.97, top=0.90, bottom=0.16)
        self.canvas = FigureCanvas(self.fig)
        self.canvas.setMinimumHeight(self._canvas_h())
        v.addWidget(self.canvas, 1)
        self._apply_mpl_font_scale()
        self.redraw()

    def _canvas_h(self):
        return scaled_px(300)

    def apply_scale(self):
        """界面字体缩放后重设本面板（由主窗口调用）。

        matplotlib 有自己的一套字体系统，不吃 Qt 的 QSS：
        这里把 rcParams 的字号按同一系数重设并强制重绘，
        曲线图的标题/轴标签/刻度/图例才会跟界面一起放大。
        """
        self._apply_mpl_font_scale()
        self.combo.setMinimumWidth(scaled_px(176))
        self.combo.setMaximumWidth(scaled_px(300))
        self.canvas.setMinimumHeight(self._canvas_h())
        self.redraw()

    @staticmethod
    def _apply_mpl_font_scale():
        matplotlib.rcParams.update({
            "font.size": scaled_px(10),
            "axes.titlesize": scaled_px(11),
            "axes.labelsize": scaled_px(10),
            "xtick.labelsize": scaled_px(9),
            "ytick.labelsize": scaled_px(9),
            "legend.fontsize": scaled_px(9),
        })

    # ---------------------------------------------------------- 数据
    def refresh(self, data_dir, tags):
        self.data_dir = data_dir
        self.tags = list(tags or [])
        self.redraw()

    def _csv(self, tag, suffix):
        if not self.data_dir:
            return None
        p = os.path.join(self.data_dir, f"{tag}_{suffix}.csv")
        if not os.path.exists(p):
            return None
        try:
            return pd.read_csv(p)
        except Exception:
            return None

    # ---------------------------------------------------------- 绘图
    def redraw(self):
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        kind = self.combo.currentText()
        tags = [t for t in self.tags]
        if not tags:
            ax.text(0.5, 0.5, "尚无分析数据", ha="center", va="center",
                    transform=ax.transAxes, color="#9ca3af",
                    fontsize=scaled_px(13))
            ax.set_axis_off()
            self.lbl.setText("先运行分析（轨迹 → 数据），这里就会出现曲线")
            self.canvas.draw()
            return
        try:
            getattr(self, "_draw_" + {
                "Y702 溶剂暴露 (SASA)": "y702", "RMSD 时间序列": "rmsd",
                "回转半径 Rg": "rg", "总 SASA": "sasa",
                "每残基 RMSF": "rmsf", "原子对距离（均值±标准差）": "dist",
                "二级结构占比": "ss", "链间接触（多拷贝）": "interchain"}[kind])(ax, tags)
            self.lbl.setText(f"{len(tags)} 条轨迹：" + "、".join(tags))
        except Exception as ex:
            ax.text(0.5, 0.5, f"绘图失败：{ex}", ha="center", va="center",
                    transform=ax.transAxes, color="#b91c1c",
                    fontsize=scaled_px(10), wrap=True)
            self.lbl.setText("")
        self.canvas.draw()

    def _ts(self, ax, tags, suffix, ycol, ylabel):
        n = 0
        for t in tags:
            df = self._csv(t, suffix)
            if df is None or ycol not in df:
                continue
            ax.plot(df.get("time_ps", range(len(df))), df[ycol], lw=1.1, label=t)
            n += 1
        ax.set_xlabel("时间 (ps)")
        ax.set_ylabel(ylabel)
        ax.grid(alpha=.25, lw=.6)
        if n:
            ax.legend(fontsize=8, ncol=2, frameon=False)
        else:
            ax.text(0.5, 0.5, f"没有 {ylabel} 数据（分析时可能未勾选该项）",
                    ha="center", va="center", transform=ax.transAxes,
                    color="#9ca3af", fontsize=11)

    def _draw_y702(self, ax, tags):
        """Y702 的溶剂可及面积随时间变化 —— 方案第 2 页点名的核心指标：
        酪氨酸残基在力作用下的溶剂暴露程度。

        多拷贝时优先画 Y702_mean（各链平均），并用阴影给出链间范围。"""
        n = 0
        for t in tags:
            df = self._csv(t, "sasa_perres")
            if df is None:
                continue
            cols = [c for c in df.columns if c != "time_ps"]
            chain_cols = [c for c in cols if c.endswith(":Y702")]
            ycol = ("Y702_mean" if "Y702_mean" in cols else
                    ("Y702" if "Y702" in cols else next(
                        (c for c in cols if c.startswith("Y")
                         and any(ch.isdigit() for ch in c)), None)))
            if ycol is None:
                continue
            x = df["time_ps"] if "time_ps" in df else range(len(df))
            ax.plot(x, df[ycol], lw=1.3, label=f"{t}（{ycol}）")
            if chain_cols:
                ax.fill_between(x, df[chain_cols].min(axis=1),
                                df[chain_cols].max(axis=1),
                                alpha=0.12, lw=0)
            n += 1
        ax.set_xlabel("时间 (ps)")
        ax.set_ylabel("Y702 溶剂可及面积 (Å²)")
        ax.grid(alpha=.25, lw=.6)
        if n:
            ax.legend(fontsize=8, frameon=False)
        else:
            ax.text(.5, .5, "没有逐残基 SASA 数据（分析时未勾选 SASA？）",
                    ha="center", va="center", transform=ax.transAxes,
                    color="#9ca3af", fontsize=11)

    def _draw_rmsd(self, ax, tags):
        self._ts(ax, tags, "rmsd", "rmsd_A", "骨架 RMSD (Å)")

    def _draw_rg(self, ax, tags):
        self._ts(ax, tags, "rg", "rg_A", "回转半径 (Å)")

    def _draw_sasa(self, ax, tags):
        self._ts(ax, tags, "sasa_total", "sasa_total_A2", "总 SASA (Å²)")

    def _draw_rmsf(self, ax, tags):
        n = 0
        for t in tags:
            df = self._csv(t, "rmsf")
            if df is None or "rmsf_A" not in df:
                continue
            if "chain" in df.columns and df["chain"].nunique() > 1:
                g = df.groupby("resid")["rmsf_A"].agg(["mean", "min", "max"])
                ax.plot(g.index, g["mean"], marker="o", ms=3, lw=1.0, label=t)
                ax.fill_between(g.index, g["min"], g["max"], alpha=0.12, lw=0)
            else:
                ax.plot(df["resid"], df["rmsf_A"], marker="o", ms=3,
                        lw=1.0, label=t)
            n += 1
        ax.set_xlabel("残基编号")
        ax.set_ylabel("RMSF (Å)")
        ax.grid(alpha=.25, lw=.6)
        if n:
            ax.legend(fontsize=8, frameon=False)
        else:
            ax.text(.5, .5, "没有 RMSF 数据", ha="center", va="center",
                    transform=ax.transAxes, color="#9ca3af", fontsize=11)

    def _draw_interchain(self, ax, tags):
        n = 0
        for t in tags:
            df = self._csv(t, "interchain_contacts")
            if df is None or "n_contacts" not in df:
                continue
            x = df["time_ps"] if "time_ps" in df else range(len(df))
            ax.plot(x, df["n_contacts"], lw=1.2, label=f"{t} 接触对数")
            if "n_contacting_chains" in df:
                ax.plot(x, df["n_contacting_chains"], lw=1.0, ls="--",
                        label=f"{t} 接触链数")
            n += 1
        ax.set_xlabel("时间 (ps)")
        ax.set_ylabel("链间接触（Cα < 0.8 nm）")
        ax.grid(alpha=.25, lw=.6)
        if n:
            ax.legend(fontsize=8, frameon=False)
        else:
            ax.text(.5, .5, "没有链间接触数据（只有多拷贝体系才计算）",
                    ha="center", va="center", transform=ax.transAxes,
                    color="#9ca3af", fontsize=11)

    def _draw_dist(self, ax, tags):
        rows = {}
        for t in tags:
            df = self._csv(t, "distances")
            if df is None:
                continue
            cols = [c for c in df.columns if c != "time_ps"]
            rows[t] = (cols, [df[c].mean() for c in cols], [df[c].std() for c in cols])
        if not rows:
            ax.text(.5, .5, "没有原子对距离数据", ha="center", va="center",
                    transform=ax.transAxes, color="#9ca3af", fontsize=11)
            return
        names = list(next(iter(rows.values()))[0])
        k = len(rows)
        w = 0.8 / max(k, 1)
        for i, (t, (cols, mean, std)) in enumerate(rows.items()):
            x = [j + (i - (k - 1) / 2.0) * w for j in range(len(names))]
            ax.bar(x, mean, width=w, yerr=std, capsize=2, label=t, alpha=.85)
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels(names, rotation=20, ha="right", fontsize=8)
        ax.set_ylabel("距离 (Å)")
        ax.grid(alpha=.25, lw=.6, axis="y")
        ax.legend(fontsize=8, frameon=False)

    def _draw_ss(self, ax, tags):
        codes, labels = zip(*SS_ORDER)
        xs, bottoms = [], None
        vals = {}
        for t in tags:
            df = self._csv(t, "dssp_summary")
            if df is None:
                continue
            row = df.iloc[0].to_dict()
            vals[t] = [float(row.get(c, 0.0) or 0.0) for c in codes]
        if not vals:
            ax.text(.5, .5, "没有二级结构数据", ha="center", va="center",
                    transform=ax.transAxes, color="#9ca3af", fontsize=11)
            return
        names = list(vals.keys())
        xs = range(len(names))
        bottoms = [0.0] * len(names)
        for ci, c in enumerate(codes):
            h = [vals[t][ci] for t in names]
            ax.bar(xs, h, bottom=bottoms, label=labels[ci], width=.5)
            bottoms = [b + x for b, x in zip(bottoms, h)]
        ax.set_xticks(list(xs))
        ax.set_xticklabels(names, rotation=15, ha="right", fontsize=8)
        ax.set_ylabel("占比 (%)")
        ax.set_ylim(0, 100)
        ax.legend(fontsize=7.5, ncol=4, frameon=False, loc="upper center",
                  bbox_to_anchor=(.5, -.22))
        ax.grid(alpha=.25, lw=.6, axis="y")

    # ---------------------------------------------------------- 导出
    def export_all_clicked(self):
        from PyQt5.QtWidgets import QFileDialog, QMessageBox
        d = QFileDialog.getExistingDirectory(self, "选择曲线图输出目录",
                                             self.data_dir or ".")
        if not d:
            return
        made = self.save_all(d)
        QMessageBox.information(self, "已导出",
                                f"共 {len(made)} 张：\n\n" + "\n".join(made))

    def save_png(self):
        from PyQt5.QtWidgets import QFileDialog
        name = self.combo.currentText().replace(" ", "_").replace("（", "(").replace("）", ")")
        default = os.path.join(self.data_dir or ".", f"曲线_{name}.png")
        p, _ = QFileDialog.getSaveFileName(self, "保存曲线图", default, "PNG (*.png)")
        if not p:
            return None
        self.fig.savefig(p, dpi=300, bbox_inches="tight")
        return p

    def save_all(self, outdir, dpi=300):
        """把 6 张图全部导出到 outdir（报告/交付用）。"""
        os.makedirs(outdir, exist_ok=True)
        made = []
        cur = self.combo.currentIndex()
        for i, name in enumerate(CHARTS):
            self.combo.setCurrentIndex(i)
            self.redraw()
            safe = name.replace(" ", "_").replace("（", "(").replace("）", ")")
            p = os.path.join(outdir, f"曲线_{i+1}_{safe}.png")
            self.fig.savefig(p, dpi=dpi, bbox_inches="tight")
            made.append(p)
        self.combo.setCurrentIndex(cur)
        self.redraw()
        return made
