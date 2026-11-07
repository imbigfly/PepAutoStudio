# -*- coding: utf-8 -*-
"""渲染界面各页完整内容为 PNG"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui.qt_compat import QtWidgets, QtCore
from gui.theme import apply_ui_font
from gui.main_window import MainWindow, NAV
from gui.widgets import InfoDialog
from gui import schema

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
os.makedirs(out, exist_ok=True)

app = QtWidgets.QApplication(sys.argv)
apply_ui_font(app)
w = MainWindow()
w.resize(1360, 900)
w.show()

def grab():
    app.processEvents(); QtCore.QThread.msleep(350)
    for i, (pid, label) in enumerate(NAV):
        w.goto(pid)
        app.processEvents(); QtCore.QThread.msleep(180)
        w.grab().save(os.path.join(out, f"{i+1:02d}_{pid}.png"))
    # 结果页四个分区
    w.goto("p8")
    for j, name in enumerate(["overview", "charts", "files", "report"]):
        w.result.tabs.setCurrentIndex(j)
        app.processEvents(); QtCore.QThread.msleep(120)
        w.result.grab().save(os.path.join(out, f"09_tab_{j+1}_{name}.png"))
    # ⓘ 弹窗示意
    f = [x for x in schema.all_fields() if x.key == "common.dt"][0]
    d = InfoDialog(f, w); d.show(); app.processEvents(); QtCore.QThread.msleep(200)
    d.grab().save(os.path.join(out, "10_infotip.png"))
    print("saved to", out)
    app.quit()

QtCore.QTimer.singleShot(800, grab)
app.exec()
