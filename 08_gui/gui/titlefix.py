# -*- coding: utf-8 -*-
"""Window-title compatibility for WSLg.

WSLg's window manager has no CJK font, so native title bars render Chinese
as boxes.  On Linux we use short English titles; dialog bodies stay Chinese.
macOS and Windows keep the original Chinese title.
"""
import sys

_INSTALLED = False
_LINUX = sys.platform.startswith("linux")

_TITLE_EN = {
    "参数说明": "Parameter Help",
    "关于": "About",
    "名词解释": "Glossary",
    "肽省心": "PepEase",
    "重建体系": "Rebuild System",
    "重建任务": "Rebuild Task",
    "平衡质量检查": "Equilibrium Check",
    "有任务在跑": "Task Running",
    "质量检查失败": "Quality Check Failed",
    "参数有误": "Invalid Parameters",
    "参数同步失败": "Parameter Sync Failed",
    "无法启动": "Cannot Start",
    "导入失败": "Import Failed",
    "导入配置": "Import Config",
    "导出配置": "Export Config",
    "导出失败": "Export Failed",
    "出图失败": "Plot Failed",
    "报告已生成": "Report Ready",
    "分析完成": "Analysis Finished",
    "分析进行中": "Analysis Running",
    "还没有生产轨迹": "No Production Trajectory",
    "还没有分析数据": "No Analysis Data",
    "还没有报告": "No Report",
    "已有分析数据": "Existing Analysis Data",
    "未选中": "Nothing Selected",
    "打不开": "Cannot Open",
    "已导出": "Exported",
    "已出图": "Plots Ready",
    "套用预设": "Apply Preset",
    "导出距离时间序列": "Export Distance CSV",
    "选择图片输出目录": "Choose Image Folder",
    "选择曲线图输出目录": "Choose Plot Folder",
    "保存曲线图": "Save Plot",
    "选择工作目录": "Choose Working Directory",
    "界面内部错误": "Internal Error",
    "REMD 运行环境": "REMD Environment",
    "REMD 运行环境未就绪": "REMD Env Not Ready",
    "安装/修复 REMD 环境": "Install REMD Environment",
    "REMD 环境已就绪": "REMD Environment Ready",
    "环境仍不完整": "Environment Incomplete",
    "安装失败": "Install Failed",
    "无法安装": "Cannot Install",
    "无需安装": "No Install Needed",
    "仅 Windows 可用": "Windows Only",
}


def english_title(text):
    """把已知中文窗口标题映射成英文短标题（WSLg 标题栏没有中文字体）。"""
    text = str(text or "")
    if all(ord(ch) < 128 for ch in text):
        return text
    base = text.split("·")[0].split("「")[0].strip()
    if base in _TITLE_EN:
        return _TITLE_EN[base]
    for prefix, english in _TITLE_EN.items():
        if text.startswith(prefix):
            return english
    return "PepEase"


def safe_title(text):
    """Linux/WSL 下返回可正常显示的英文标题；其他平台保持原文。"""
    if not _LINUX:
        return str(text or "")
    return english_title(text)


def _patch_static(cls, name):
    original = getattr(cls, name)

    def wrapper(parent=None, title="", *args, **kwargs):
        return original(parent, safe_title(title), *args, **kwargs)

    wrapper.__name__ = name
    setattr(cls, name, staticmethod(wrapper))


def install():
    global _INSTALLED
    if _INSTALLED or not _LINUX:
        return
    _INSTALLED = True
    from .qt_compat import QDialog, QFileDialog, QMessageBox
    for name in ("information", "warning", "critical", "question", "about", "aboutQt"):
        _patch_static(QMessageBox, name)
    for name in ("getOpenFileName", "getOpenFileNames", "getSaveFileName",
                 "getExistingDirectory", "getOpenFileUrl", "getSaveFileUrl",
                 "getExistingDirectoryUrl"):
        if hasattr(QFileDialog, name):
            _patch_static(QFileDialog, name)
    _mb_set = QMessageBox.setWindowTitle
    def _mb_title(self, title):
        return _mb_set(self, safe_title(title))
    QMessageBox.setWindowTitle = _mb_title
    _dlg_set = QDialog.setWindowTitle
    def _dlg_title(self, title):
        return _dlg_set(self, safe_title(title))
    QDialog.setWindowTitle = _dlg_title
