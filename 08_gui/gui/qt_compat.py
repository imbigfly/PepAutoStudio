# -*- coding: utf-8 -*-
"""Qt 后端兼容层 —— 全 GUI 唯一允许 import Qt 的模块（v2.0 起绑定 PySide6）。

背景：v1.x 使用 PyQt5（GPL v3，闭源商用需购买 Riverbank 授权）。
v2.0 起产品确定迁移到 PySide6（LGPL v3）。PyQt5 在 conda 环境中仍保留，
但那只是 pymol-open-source 的运行时依赖（PyMOL 以独立子进程运行，互不干扰）；
产品代码一律经由本模块访问 Qt。

使用方式（三种都支持，导入形式与旧 `from PyQt5 import ...` 逐行等价）：

    from .qt_compat import QtCore, QtGui, QtWidgets      # 模块级
    from .qt_compat import QDialog, QFontDatabase        # 任意类名直接导入
    from .qt_compat import Qt, QProcess                  # 跨模块类名

PyQt5 → PySide6 的全部差异收敛在本文件，业务代码不做任何后端判断：
  - QtCore.pyqtSignal → QtCore.Signal（保留 pyqtSignal 别名兜底）
  - QAction / QShortcut / QActionGroup 从 QtWidgets 归位 QtGui
    （本模块按 QtCore → QtGui → QtWidgets 顺序转发，两种写法都能解析）
  - QFontDatabase 全静态化（theme.py 已同步改为静态调用）
  - matplotlib 后端：charts.py 直接使用 backend_qtagg（Qt5/Qt6 通用）
"""
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401  (re-export)

# ---- 插件路径修复（conda 环境必需）----
# conda 在 <env>/bin/ 下放了一份 Qt5 的 qt.conf（python 可执行文件旁边）。
# Qt 启动时会优先读"可执行文件旁边"的 qt.conf，把插件前缀劫持到 conda 的
# Qt5 插件目录 → Qt6 一个平台插件都找不到，QApplication 直接启动失败。
# 这里在创建任何 QApplication 之前，把 PySide6 轮子自带的插件目录显式加进
# 搜索路径。不要用 QT_PLUGIN_PATH 环境变量：会随继承环境泄漏给 PyMOL 等
# Qt5 子进程，反而把它们带偏。
import os as _os

_PLUGINS_DIR = _os.path.join(_os.path.dirname(QtCore.__file__), "Qt", "plugins")
if _os.path.isdir(_PLUGINS_DIR):
    QtCore.QCoreApplication.addLibraryPath(_PLUGINS_DIR)

# ---- PyQt5 时代名称的兼容别名（避免逐处改写业务代码）----
pyqtSignal = QtCore.Signal
pyqtSlot = QtCore.Slot
pyqtProperty = QtCore.Property


def qt_version():
    """Qt 运行库版本串（PyQt5 是 QtCore.QT_VERSION_STR，PySide6 用 qVersion()）。"""
    return QtCore.qVersion()


def receiver_count(obj, bound_signal):
    """连接到 bound_signal 的接收者数量。

    PyQt5 支持 obj.receivers(绑定信号)，PySide6 只接受 SIGNAL 串
    （'clicked()' 裸名匹配不上，必须 '2clicked(bool)' 归一化形式）；
    而 PySide6 的 SignalInstance 又拿不到自身签名，这里从元对象反查。
    selftest / functest 用它验证"按钮是否真的接了线"。
    """
    mm = QtCore.QMetaMethod.fromSignal(bound_signal)
    if not mm.isValid():
        return 0
    return obj.receivers("2" + mm.methodSignature().data().decode())

# ---- 模块级 __getattr__：任意 Qt 类名按 QtCore → QtGui → QtWidgets 转发 ----
# 这样 `from .qt_compat import QDialog`、`from .qt_compat import Qt` 等
# 直接类名导入无需逐个 re-export，也与 QAction 在两代 Qt 中归属模块不同无关。
_QT_MODULES = (QtCore, QtGui, QtWidgets)


def __getattr__(name):
    for mod in _QT_MODULES:
        try:
            return getattr(mod, name)
        except AttributeError:
            continue
    raise AttributeError(
        "qt_compat: PySide6 的 QtCore/QtGui/QtWidgets 中均不存在 %r" % name)
