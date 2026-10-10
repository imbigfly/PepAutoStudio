# -*- coding: utf-8 -*-
"""渲染界面各页完整内容为 PNG"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PyQt5 import QtWidgets, QtCore
from gui.theme import QSS
from gui.main_window import MainWindow, NAV
from gui.widgets import InfoDialog
from gui import schema

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
os.makedirs(out, exist_ok=True)

app = QtWidgets.QApplication(sys.argv)
app.setStyleSheet(QSS)
w = MainWindow()
w.resize(1280, 900)
w.show()

def grab():
    for i, (pid, label) in enumerate(NAV):
        w.nav.setCurrentRow(i)
        app.processEvents(); QtCore.QThread.msleep(150)
        page = w.stack.currentWidget()
        target = page.widget() if isinstance(page, QtWidgets.QScrollArea) else page
        target.resize(max(target.sizeHint().width(), 1100), target.sizeHint().height())
        app.processEvents(); QtCore.QThread.msleep(120)
        target.grab().save(os.path.join(out, f"{i+1:02d}_{pid}.png"))
    # ⓘ 弹窗示意
    f = [x for x in schema.all_fields() if x.key == "common.dt"][0]
    d = InfoDialog(f, w); d.show(); app.processEvents(); QtCore.QThread.msleep(200)
    d.grab().save(os.path.join(out, "09_infotip.png"))
    print("saved to", out)
    app.quit()

QtCore.QTimer.singleShot(800, grab)
app.exec_()
