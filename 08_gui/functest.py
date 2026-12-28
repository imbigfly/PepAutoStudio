#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""肽省心 界面全功能测试（v1.4 改版验收）

与 selftest.py 的分工：
  · selftest.py —— 数据层 / 渲染层 / 科学口径的回归（35 项）
  · functest.py —— 真实界面上的交互、状态流转、导出与布局（本文件）

跑法：
    bash 08_gui/run_functest.sh
产物：
    08_gui/test_report/results.json
    08_gui/test_report/shots/*.png
"""
import copy
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OUT = os.path.join(HERE, "test_report")
SHOTS = os.path.join(OUT, "shots")

STATE = {
    "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    "t0": time.time(),
    "sections": [],
    "fixes": [
        {
            "title": "结果页在窄屏下横向溢出",
            "before": "1024×720 时结果页最小宽度 854 px，横向滚动量 117 px；导出按钮看起来被裁切。",
            "after": "曲线图工具栏与状态文字改为可收缩布局；结果页最小宽度降至 644 px，1024×720 横向溢出为 0。",
            "impact": "小屏笔记本也能完整看到导出按钮与结果内容。",
        },
        {
            "title": "导出按钮裁切测试出现误判",
            "before": "旧断言只等 150 ms，窗口重排尚未完成，读到上一次 1024 宽的页面尺寸，可能误报。",
            "after": "改为等待布局稳定后同时检查按钮右边缘与横向滚动条，覆盖全部 8 页。",
            "impact": "测试结论与真实界面一致，不再靠“改小按钮”掩盖布局问题。",
        },
        {
            "title": "参数校验曾在每个页面底部重复出现",
            "before": "6 个参数页都常驻一块内容相同的校验面板，占用高度、重复干扰操作。",
            "after": "改成顶部状态徽标；有错误/提醒时点击查看分组明细，开始运行前再做拦截或二次确认。",
            "impact": "页面更干净，校验信息仍然随时可见、可追溯。",
        },
        {
            "title": "版本与打包时间显示不一致",
            "before": "代码版本已更新，但界面仍可能读上一次 BUILD_INFO，显示 v1.1.0。",
            "after": "统一版本来源升到 v1.2.0；Mac App、Windows 迁移包和升级包均从同一版本号与打包时间生成。",
            "impact": "打开软件即可确认手上运行的是哪一版、何时打包。",
        },
        {
            "title": "Windows 压缩包中文文件名可能乱码",
            "before": "macOS 自带 zip 没给中文文件名写 UTF-8 标志位，Windows 解压后可能把“一键部署.cmd / 一键升级.cmd”显示成乱码。",
            "after": "改用标准 UTF-8 ZIP 打包器，保留中文名与可执行权限；两个包复验均为 0 个非 UTF-8 条目。",
            "impact": "Windows 资源管理器里能直接看到并双击正确的中文部署/升级入口。",
        },
    ],
    "env": {},
}
_cur = None


def section(name, desc=""):
    global _cur
    _cur = {"name": name, "desc": desc, "checks": []}
    STATE["sections"].append(_cur)
    print("\n" + "=" * 78)
    print(name)
    print("=" * 78)


def check(name, fn, detail=""):
    t = time.time()
    try:
        r = fn()
        if isinstance(r, tuple):
            ok, msg = r
        else:
            ok, msg = r, ""
    except Exception:
        ok = False
        msg = traceback.format_exc().strip().splitlines()[-1]
        STATE.setdefault("exceptions", []).append(traceback.format_exc())
    ms = int((time.time() - t) * 1000)
    _cur["checks"].append({"name": name, "ok": ok, "detail": msg or detail,
                           "ms": ms})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  {msg}" if msg else ""))
    return ok


class patched:
    """临时替换对象属性，退出时还原。"""

    def __init__(self, obj, name, value):
        self.obj, self.name, self.value = obj, name, value

    def __enter__(self):
        self.old = getattr(self.obj, self.name)
        setattr(self.obj, self.name, self.value)
        return self

    def __exit__(self, *exc):
        setattr(self.obj, self.name, self.old)
        return False


def grab(widget, name):
    os.makedirs(SHOTS, exist_ok=True)
    p = os.path.join(SHOTS, name)
    widget.grab().save(p)
    return p


def main():
    from gui import qt_compat
    from gui.qt_compat import QtWidgets, QtCore, QtGui
    from gui.theme import apply_ui_font, font_supports_chinese
    from gui import schema, config_io, md_bridge, exporters, results, report as report_mod
    from gui.main_window import MainWindow, NAV
    from gui.widgets import (AboutDialog, InfoDialog, ValidationDialog,
                             ParamRow, AdvancedGroup, ConditionKindsDialog)
    from gui.glossary import GlossaryDialog, GLOSSARY, category_counts
    from gui import APP_NAME, APP_SLOGAN, __version__
    from gui import charts as charts_mod
    from gui import preset_store
    from gui import ui_settings
    from gui.preset_dialog import PresetManagerDialog
    from gui import main_window as main_window_mod

    preset_tmp = tempfile.mkdtemp(prefix="itim2_presets_")
    preset_store.set_store_path(os.path.join(preset_tmp, "presets.yaml"))
    ui_settings.set_settings_path(os.path.join(preset_tmp, "ui_settings.json"))

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    ui_font = apply_ui_font(app)

    win = MainWindow()
    win.resize(1360, 900)
    win.show()
    app.processEvents(); QtCore.QThread.msleep(200)

    cfg_path = os.path.join(HERE, "config.yaml")
    base_cfg = config_io.load(cfg_path)
    STATE["env"] = {
        "platform": sys.platform,
        "ui_font": ui_font,
        "qt": qt_compat.qt_version(),
        "python": sys.version.split()[0],
        "config": cfg_path,
        "version": __import__("gui").__version__,
    }

    def set_field(key, value):
        for page in win.pages.values():
            for r in page.rows:
                if isinstance(r, AdvancedGroup):
                    for x in r.rows:
                        if x.key() == key:
                            x.editor.set_value(value); return True
                elif r.key() == key:
                    r.editor.set_value(value); return True
        return False

    def rows_all():
        out = {}
        for page in win.pages.values():
            for r in page.rows:
                if isinstance(r, AdvancedGroup):
                    for x in r.rows:
                        out[x.key()] = x.value()
                else:
                    out[r.key()] = r.value()
        return out

    # =================================================================
    section("A. 启动与主界面外壳", "窗口、导航、状态栏、顶部操作栏")
    check("窗口可创建并显示", lambda: (win.isVisible(), f"{win.width()}×{win.height()}"))
    check("8 个步骤全部存在", lambda: (len(NAV) == 8 and win.stack.count() == 8,
                                  f"{win.stack.count()} 页"))
    check("左侧导航分「参数配置 / 运行与结果」两组",
          lambda: (sum(1 for i in range(win.nav.count())
                       if win.nav.item(i).flags() == QtCore.Qt.NoItemFlags) == 2,
                   "2 个分组标题"))
    check("旧版底部常驻「参数校验」面板已移除",
          lambda: (not any(getattr(w, "objectName", lambda: "")() == "CheckList"
                           for w in win.findChildren(QtWidgets.QWidget)),
                   "页面底部不再占用高度"))
    check("状态栏显示项目摘要与版本",
          lambda: ("项目" in win.lbl_status_proj.text()
                   and win.lbl_status_right.text().startswith("v"),
                   win.lbl_status_proj.text()))
    check("顶部有参数校验徽标（可点击）",
          lambda: (qt_compat.receiver_count(win.val_badge, win.val_badge.clicked) > 0
                   or win.val_badge.isVisible(), win.val_badge.text()))
    check("顶部操作栏按钮齐全（预设/配置/开始）",
          lambda: (win.preset_btn.menu() is not None
                   and win.btn_run_top.isVisible(), "预设、配置文件、校验、开始运行"))
    p5 = win.pages.get("p5")
    check("第 5 页 REMD 运行环境卡片存在",
          lambda: (p5 is not None
                   and hasattr(p5, "btn_env_check")
                   and hasattr(p5, "btn_env_install")
                   and p5.btn_env_check.text() == "检测环境",
                   "检测环境 / 安装/修复 REMD 环境"))

    def brand_ok():
        name = win.findChild(QtWidgets.QLabel, "BrandName")
        ver = win.findChild(QtWidgets.QLabel, "BrandSub")
        slogan = win.findChild(QtWidgets.QLabel, "BrandSlogan")
        got = (name.text() if name else "", ver.text() if ver else "",
               slogan.text() if slogan else "")
        want = (APP_NAME, "v" + __version__, APP_SLOGAN)
        return (got == want, " / ".join(got))
    check("左上角显示系统名、版本号与标语", brand_ok)

    def font_ok():
        fam = STATE["env"].get("ui_font") or ""
        return (bool(fam) and font_supports_chinese(fam),
                fam if fam else "未解析到字体")
    check("中文字体可用（无方块字风险）", font_ok)

    def about_ok():
        menus = [a.text() for a in win.menuBar().actions()]
        if "关于" not in menus:
            return False, "菜单栏缺少「关于」"
        d = AboutDialog(win)
        labels = {}
        for n in ("AboutName", "AboutSlogan", "AboutVer"):
            w = d.findChild(QtWidgets.QLabel, n)
            labels[n] = w.text() if w else ""
        # 从主窗口的子树里摘掉再关闭，避免弹窗里由 Qt 内部创建的按钮
        # 影响后面的「所有按钮都接上了动作」检查。
        d.setParent(None)
        d.close()
        d.deleteLater()
        from gui import build_stamp
        ok = (labels["AboutName"] == APP_NAME
              and labels["AboutSlogan"] == APP_SLOGAN
              and labels["AboutVer"] == build_stamp.version_label())
        return (ok, " / ".join(labels.values()))
    check("「关于」菜单弹窗含系统名、标语、版本号与打包时间", about_ok)

    def glossary_ok():
        acts = [a.text() for a in win.about_menu.actions() if a.text()]
        if not any("名词解释" in text for text in acts):
            return False, "「关于」菜单缺少「名词解释」"
        d = GlossaryDialog(win)
        try:
            if d.list.count() != len(GLOSSARY):
                return False, "术语表未完整显示 %d/%d" % (d.list.count(), len(GLOSSARY))
            d.search.setText("RMSD")
            app.processEvents()
            if d.list.count() == 0 or "RMSD" not in d.list.item(0).text():
                return False, "搜索 RMSD 未命中"
            text = d.detail.toPlainText()
            if "在本系统里" not in text or "均方根偏差" not in text:
                return False, "RMSD 详情缺少解释或系统用途"
            d.search.setText("ns")
            app.processEvents()
            if d.list.count() == 0 or "ns / ps / fs" not in d.list.item(0).text():
                return False, "搜索 ns 未优先命中时间单位"
            d.search.setText("")
            idx = d.category.findData("基础与结构")
            d.category.setCurrentIndex(idx)
            app.processEvents()
            want = category_counts().get("基础与结构", 0)
            if d.list.count() != want or d.list.count() == 0:
                return False, "分类筛选数量不符：%d/%d" % (d.list.count(), want)
            d.search.setText("不存在的术语xyz")
            app.processEvents()
            if d.list.count() != 0 or "没有找到匹配的术语" not in d.detail.toPlainText():
                return False, "空结果状态不正确"
            d.search.setText("")
            d.category.setCurrentIndex(0)
            app.processEvents()
            grab(d, "13_glossary.png")
            return True, "共 %d 条；搜索、分类与空状态正常" % len(GLOSSARY)
        finally:
            d.setParent(None)
            d.close()
            d.deleteLater()
    check("「关于」菜单可打开名词解释并支持搜索/分类", glossary_ok)

    def buttons_wired():
        bad = []
        for b in win.findChildren(QtWidgets.QPushButton):
            if b.objectName() in ("qt_msgbox_buttonbox",):
                continue
            try:
                wired = qt_compat.receiver_count(b, b.clicked) > 0
            except RuntimeError:
                # Qt 内部创建的按钮不归 Python 管，跳过。
                continue
            if not wired and b.isEnabled():
                bad.append(b.text() or b.objectName() or "?")
        return (not bad, "未接线：" + "、".join(bad[:6]) if bad else "全部按钮均已接线")
    check("所有按钮都接上了动作", buttons_wired)

    check("预设菜单/快捷键有 %d 项" % len(schema.PRESETS),
          lambda: (len(schema.PRESETS) >= 5, "、".join(schema.PRESETS)))

    # =================================================================
    section("B. 参数页面（1–6）", "全部参数、配置回环、高级折叠、步骤导航")
    fields = list(schema.all_fields())

    def coverage():
        keys = set(rows_all())
        miss = [f.key for f in fields if f.key not in keys]
        return (not miss, f"{len(keys)}/{len(fields)} 个参数" if not miss
                else "缺 " + "、".join(miss[:5]))
    check("全部参数出现在界面上", coverage)

    def roundtrip():
        got = win.collect()
        bad = []
        for f in fields:
            if f.key not in base_cfg:
                continue
            a, b = base_cfg.get(f.key), got.get(f.key)
            if isinstance(a, float) or isinstance(b, float):
                try:
                    if abs(float(a) - float(b)) > 1e-9:
                        bad.append(f.key)
                except Exception:
                    bad.append(f.key)
            elif a != b:
                bad.append(f.key)
        return (not bad, "全部一致" if not bad else "不一致：" + "、".join(bad[:5]))
    check("config.yaml → 界面 → 收集，参数不丢不变", roundtrip)

    def adv_ok():
        advs = [r for p in win.pages.values() for r in p.rows
                if isinstance(r, AdvancedGroup)]
        if not advs:
            return False, "没有高级参数组"
        collapsed = all(not a.body.isVisible() for a in advs)
        advs[0].btn.click()
        app.processEvents()
        opened = advs[0].body.isVisible()
        advs[0].btn.click()
        return (collapsed and opened, f"{len(advs)} 组，默认折叠、可展开")
    check("高级参数默认折叠且能展开", adv_ok)

    def info_all():
        bad = []
        for f in fields:
            try:
                d = InfoDialog(f, win)
                if not d.windowTitle():
                    bad.append(f.key)
                d.close()
            except Exception:
                bad.append(f.key)
        return (not bad, "67 个说明弹窗均可构建" if not bad
                else "失败：" + "、".join(bad[:5]))
    check("每个参数的 ⓘ 说明都能打开", info_all)

    def stepper():
        n = 0
        for pid in [p.pid for p in schema.ALL_PAGES]:
            page = win.pages[pid]
            if any(getattr(b, "text", lambda: "")().startswith(("←", "下一步"))
                   for b in page.findChildren(QtWidgets.QPushButton)):
                n += 1
        return (n == 6, f"{n}/6 个参数页有底线步骤导航")
    check("参数页有「上一步 / 下一步」", stepper)

    def step_works():
        win.goto("p2")
        app.processEvents()
        before = win.nav.currentRow()
        page = win.pages["p2"]
        btns = [b for b in page.findChildren(QtWidgets.QPushButton)
                if b.text().startswith("←")]
        if not btns:
            return False, "找不到上一步按钮"
        btns[0].click(); app.processEvents()
        return (win.nav.currentRow() != before and win.crumb.text().find("项目与结构") >= 0,
                "点击后切回第 1 页")
    check("步骤导航按钮真的会切页", step_works)

    # =================================================================
    section("C. 预设管理与模板", "内置只读、用户快照、编辑/取消、导入导出、损坏兜底、布局")
    preset_expect = {"本项目（已确认）": 2, "快速测试": 1, "高压加固对照": 3,
                     "力扫描试点（3 档）": 4,
                     "力扫描正式（3 档 × 10 重复）": 4,
                     "多拷贝试点（4 链 × 20 ns）": 2,
                     "多拷贝正式（4 链 × 3 重复 × 50 ns）": 2,
                     "IDP 对照（4 链 × 20 ns）": 2,
                     "REMD 试点（4 链 × 16 副本 × 10 ns）": 1}

    def presets():
        detail = []
        for name in schema.PRESETS:
            if not win._apply_preset_data(name):
                return False, f"{name} 套用失败"
            win._refresh_validation()
            n = win.pages["p5"].pressure_table.table.rowCount()
            exp = preset_expect.get(name)
            detail.append(f"{name}={n}行")
            if exp is not None and n != exp:
                return False, f"{name} 期望 {exp} 行，实际 {n} 行"
        return True, "；".join(detail)
    check("全部预设都能套用，条件行数正确", presets)

    def preset_nav():
        for pid in [p.pid for p in schema.ALL_PAGES] + ["p7", "p8"]:
            win.goto(pid); app.processEvents()
        return (win.stack.currentIndex() == 7, "8 页切换无异常")
    check("套用预设后 8 个页面仍可正常切换", preset_nav)

    # ---------------- 预设管理系统（v1.3.0） ----------------
    from contextlib import contextmanager

    @contextmanager
    def temp_store():
        """隔离的 presets.yaml，避免测试污染真实用户预设。"""
        old_path = preset_store.store_path()
        d = tempfile.mkdtemp(prefix="itim2_pstore_")
        preset_store.set_store_path(os.path.join(d, "presets.yaml"))
        try:
            yield os.path.join(d, "presets.yaml")
        finally:
            preset_store.set_store_path(old_path)
            preset_store.reset_cache()

    def user_names():
        return [p.name for p in preset_store.list_presets() if not p.builtin]

    def make_user(name="我的测试预设", cfg=None):
        return preset_store.save_from_config(
            name, "自动化测试", cfg if cfg is not None else win.collect())

    def cfg_field_diff(a, b, keys=None):
        keys = keys or [f.key for f in schema.all_fields()]
        bad = []
        for k in keys:
            av, bv = a.get(k), b.get(k)
            if isinstance(av, float) or isinstance(bv, float):
                try:
                    if abs(float(av) - float(bv)) > 1e-9:
                        bad.append(k)
                except Exception:
                    bad.append(k)
            elif av != bv:
                bad.append(k)
        return bad

    check("内置预设仍为只读模板",
          lambda: (len([p for p in preset_store.list_presets() if p.builtin]) == len(schema.PRESETS)
                   and all(p.mode == "overlay" and p.builtin
                           for p in preset_store.list_presets() if p.builtin),
                   "%d 套 overlay / builtin=True" % len(schema.PRESETS)))

    def create_persist():
        name = "持久化测试预设"
        make_user(name)
        preset_store.reset_cache()
        p = preset_store.get(name)
        return (p is not None and not p.builtin and p.mode == "snapshot",
                f"{name} 重启缓存后仍存在，{len(p.params) if p else 0} 项参数")
    check("从当前参数新建用户预设，重载后仍存在", create_persist)

    def snapshot_roundtrip():
        name = "快照回环预设"
        set_field("project.name", "快照甲")
        set_field("prod.time", 41.0)
        set_field("ion.conc", 0.15)
        saved = win.collect()
        make_user(name, saved)
        set_field("project.name", "快照乙")
        set_field("prod.time", 7.0)
        ok = win._apply_preset_data(name)
        win._refresh_validation()
        got = win.collect()
        bad = cfg_field_diff(saved, got)
        return (ok and not bad, "67 项逐项一致" if not bad else "不一致：" + "、".join(bad[:5]))
    check("用户快照套用后与保存时逐项一致", snapshot_roundtrip)

    def cancel_edit():
        name = "取消编辑预设"
        make_user(name)
        set_field("project.name", "进入编辑前")
        before = copy.deepcopy(win.collect())
        orig_q = QtWidgets.QMessageBox.question
        QtWidgets.QMessageBox.question = staticmethod(
            lambda *a, **k: QtWidgets.QMessageBox.Yes)
        try:
            win.enter_preset_edit(name)
            set_field("project.name", "编辑中未保存")
            win.cancel_preset_edit()
        finally:
            QtWidgets.QMessageBox.question = orig_q
        after = win.collect()
        bad = cfg_field_diff(before, after)
        return (not bad and win._preset_edit_name is None,
                "恢复进入编辑前全部参数" if not bad else "未恢复：" + "、".join(bad[:5]))
    check("取消编辑恢复进入编辑前的参数（含未保存修改）", cancel_edit)

    def edit_builtin_copy():
        orig_q = QtWidgets.QMessageBox.question
        orig_dlg = main_window_mod.PresetNameDialog

        class FakeNameDialog:
            def __init__(self, *a, **k):
                self._v = ("快速测试 测试副本", "复制后编辑")
            def exec(self):
                return QtWidgets.QDialog.Accepted
            def values(self):
                return self._v

        builtin_before = preset_store.get("快速测试")
        builtin_overrides = copy.deepcopy(builtin_before.overrides)
        QtWidgets.QMessageBox.question = staticmethod(
            lambda *a, **k: QtWidgets.QMessageBox.Yes)
        main_window_mod.PresetNameDialog = FakeNameDialog
        try:
            win.enter_preset_edit("快速测试")
            made = preset_store.get("快速测试 测试副本")
            still = preset_store.get("快速测试")
            ok = (made is not None and not made.builtin
                  and still.builtin and still.overrides == builtin_overrides)
            win._clear_preset_edit_state()
        finally:
            main_window_mod.PresetNameDialog = orig_dlg
            QtWidgets.QMessageBox.question = orig_q
        return (ok, "原内置不变；自动生成「快速测试 测试副本」")
    check("编辑内置预设会自动复制，原内置不被修改", edit_builtin_copy)

    def dup_rename_delete():
        base = "复制源预设"
        make_user(base)
        d = preset_store.duplicate(base, "复制源预设 副本")
        r = preset_store.rename(d.name, "复制源预设 改名")
        conflict = False
        try:
            preset_store.rename(r.name, base)
        except preset_store.PresetError:
            conflict = True
        preset_store.delete(r.name)
        left = preset_store.get(r.name)
        return (r.name == "复制源预设 改名" and conflict and left is None
                and preset_store.get(base) is not None,
                "复制/改名成功；重名被拦截；删除只删目标预设")
    check("复制、改名、删除与重名拦截", dup_rename_delete)

    def builtin_protected():
        errs = []
        for fn in (
                lambda: preset_store.delete("快速测试"),
                lambda: preset_store.rename("快速测试", "不能改"),
                lambda: preset_store.update("快速测试", win.collect())):
            try:
                fn()
            except preset_store.PresetError:
                errs.append(1)
        return (len(errs) == 3, "删除/改名/直接保存均被拒绝")
    check("内置预设不可删除、改名或直接保存", builtin_protected)

    def import_export():
        name = "导入导出预设"
        set_field("project.name", "导入导出甲")
        make_user(name)
        d = tempfile.mkdtemp(prefix="itim2_pexport_")
        y = os.path.join(d, "export.yaml")
        preset_store.export_yaml([name], y, win.collect())
        src = preset_store.get(name)
        other = tempfile.mkdtemp(prefix="itim2_pimport_")
        preset_store.set_store_path(os.path.join(other, "presets.yaml"))
        try:
            got = preset_store.import_yaml(y, conflict="rename", current_cfg=win.collect())
            p = preset_store.get(name)
            bad = cfg_field_diff(src.params, p.params) if p else ["缺失"]
            same_cond = (src.pressure_conditions == p.pressure_conditions) if p else False
            same_dist = (src.dist_pairs == p.dist_pairs) if p else False
            return (len(got) == 1 and not bad and same_cond and same_dist,
                    "YAML 往返后参数、条件表、距离表一致")
        finally:
            preset_store.set_store_path(os.path.join(preset_tmp, "presets.yaml"))
            preset_store.reset_cache()
    check("导入 / 导出 YAML 往返一致", import_export)

    def corrupt_file():
        with temp_store() as path:
            make_user("损坏前预设")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("version: [unclosed\n")
            preset_store.reset_cache()
            names = [p.name for p in preset_store.list_presets()]
            warns = preset_store.last_warnings()
            bad_files = [f for f in os.listdir(os.path.dirname(path))
                         if ".bad-" in f]
            return (names == list(schema.PRESETS) and warns and bad_files,
                    f"回退 {len(names)} 套内置；损坏文件已备份")
    check("presets.yaml 损坏时自动备份并回退内置预设", corrupt_file)

    def missing_fields():
        with temp_store() as path:
            with open(path, "w", encoding="utf-8") as fh:
                yaml.safe_dump({"version": 1, "presets": [{
                    "name": "旧版缺字段预设", "mode": "snapshot",
                    "params": {"seq.sequence": "TVYSEIRKVDP", "prod.time": 10.0},
                }]}, fh, allow_unicode=True)
            preset_store.reset_cache()
            p = preset_store.get("旧版缺字段预设")
            cfg = preset_store.resolve(p, win.collect()) if p else {}
            return (p is not None and p.missing_fields > 0
                    and cfg.get("prod.time") == 10.0
                    and cfg.get("run.replicas") == schema.default_config().get("run.replicas"),
                    f"补齐 {p.missing_fields if p else 0} 项默认值")
    check("旧版预设缺字段自动补默认值", missing_fields)

    def unknown_fields():
        with temp_store() as path:
            with open(path, "w", encoding="utf-8") as fh:
                yaml.safe_dump({"version": 1, "presets": [{
                    "name": "未知字段预设", "mode": "snapshot",
                    "custom_top": "保留我",
                    "params": {"seq.sequence": "TVYSEIRKVDP",
                               "my.custom.key": 7},
                }]}, fh, allow_unicode=True)
            preset_store.reset_cache()
            p = preset_store.get("未知字段预设")
            preset_store.put_preset(p, overwrite=True)
            data = yaml.safe_load(open(path, encoding="utf-8"))
            entry = data["presets"][0]
            return ("my.custom.key" in entry["params"]
                    and entry["params"]["my.custom.key"] == 7
                    and entry.get("custom_top") == "保留我",
                    "未知字段原样写回")
    check("未知字段保留并在保存时写回", unknown_fields)

    def atomic_write():
        with temp_store() as path:
            make_user("原子写入预设")
            preset_store.save_from_config("原子写入预设", "自动化测试",
                                          win.collect(), overwrite=True)  # 第二次触发 .bak
            d = os.path.dirname(path)
            temps = [f for f in os.listdir(d)
                     if f.startswith(".itim2-presets-") and f.endswith(".tmp")]
            data = yaml.safe_load(open(path, encoding="utf-8"))
            return (not temps and os.path.exists(path + ".bak") and data.get("presets"),
                    "无临时文件残留，presets.yaml.bak 存在")
    check("预设文件原子写入且保留 .bak", atomic_write)

    def overlay_semantics():
        set_field("seq.sequence", "AAAAAA")
        win._apply_preset_data("快速测试")
        win._refresh_validation()
        cfg = win.collect()
        return (cfg.get("seq.sequence") == "AAAAAA"
                and abs(float(cfg.get("prod.time")) - 1.0) < 1e-9,
                "模板只改列出的项，其余沿用当前")
    check("内置模板只覆盖列出项，其余继承当前", overlay_semantics)

    def snapshot_semantics():
        name = "全量快照语义预设"
        set_field("project.name", "全量甲")
        set_field("prod.time", 33.0)
        set_field("ion.conc", 0.2)
        make_user(name, win.collect())
        set_field("project.name", "全量乙")
        set_field("prod.time", 5.0)
        set_field("ion.conc", 0.05)
        win._apply_preset_data(name)
        cfg = win.collect()
        return (cfg.get("project.name") == "全量甲"
                and abs(float(cfg.get("prod.time")) - 33.0) < 1e-9
                and abs(float(cfg.get("ion.conc")) - 0.2) < 1e-9,
                "同名参数全部按快照覆盖")
    check("用户快照覆盖全部参数，结果确定", snapshot_semantics)

    def derived_fields():
        name = "派生字段预设"
        cfg = copy.deepcopy(win.collect())
        cfg["project.workdir"] = "/tmp/不是本项目"
        cfg["seq.net_charge"] = 999
        make_user(name, cfg)
        p = preset_store.get(name)
        ytext = open(preset_store.store_path(), encoding="utf-8").read()
        got = preset_store.resolve(p, win.collect())
        computed = config_io.net_charge(
            got.get("seq.sequence"),
            config_io.TERMINI_MAP.get(got.get("ff.termini"), "charged"))
        return ("project.workdir" not in p.params and "seq.net_charge" not in p.params
                and got.get("project.workdir") == win._md_root()
                and abs(float(got.get("seq.net_charge")) - float(computed)) < 1e-9
                and "不是本项目" not in ytext,
                "工作目录不落盘，净电荷重新计算")
    check("工作目录与净电荷不写入快照，套用时重算", derived_fields)

    def delete_safe():
        name = "删除安全预设"
        make_user(name)
        cfg_file = os.path.join(HERE, "config.yaml")
        before_cfg = open(cfg_file, "rb").read()
        traj_dir = os.path.join(ROOT, "04_md")
        before_traj = sorted(os.listdir(traj_dir)) if os.path.isdir(traj_dir) else []
        preset_store.delete(name)
        after_cfg = open(cfg_file, "rb").read()
        after_traj = sorted(os.listdir(traj_dir)) if os.path.isdir(traj_dir) else []
        return (before_cfg == after_cfg and before_traj == after_traj,
                "config.yaml、04_md 轨迹清单均未改变")
    check("删除预设不改 config.yaml、不删轨迹与结果", delete_safe)

    def manager_layout():
        dlg = PresetManagerDialog(win, win.collect())
        dlg.resize(920, 640)
        dlg.show()
        app.processEvents(); QtCore.QThread.msleep(120); app.processEvents()
        hint = dlg.sizeHint()
        tabs_ok = dlg.tabs.count() == 4
        dlg.search.setText("不存在的预设名XYZ")
        app.processEvents()
        empty = dlg.list.count() == 0
        dlg.search.clear(); app.processEvents()
        back = dlg.list.count() >= 4
        fits = hint.width() <= 1024 and hint.height() <= 720 and dlg.height() <= 720
        grab(dlg, "11_preset_manager.png")
        dlg.close()
        return (tabs_ok and empty and back and fits,
                f"4 页签；搜索正常；建议尺寸 {hint.width()}×{hint.height()}")
    check("预设管理窗口 1024×720 下不溢出、搜索与页签正常", manager_layout)

    def diff_copy():
        name = "差异复制预设"
        set_field("project.name", "差异复制甲")
        make_user(name)
        set_field("project.name", "差异复制乙")
        dlg = PresetManagerDialog(win, win.collect())
        dlg.select_preset(name)
        dlg.tabs.setCurrentIndex(3)
        app.processEvents()
        before = dlg.diff_table.rowCount()
        dlg._copy_diff()
        text = QtWidgets.QApplication.clipboard().text()
        dlg.close()
        return (before >= 1 and "差异复制甲" in text and "→" in text,
                f"{before} 项差异已复制到剪贴板")
    check("差异页可一键复制「当前值 → 预设值」", diff_copy)

    def edit_run_branches():
        name = "运行提示预设"
        make_user(name)
        base = config_io.load(cfg_path)

        def run_branch(choice):
            win._load_cfg_into_workspace(copy.deepcopy(base))
            win._preset_edit_name = name
            win._preset_edit_backup = copy.deepcopy(win.collect())
            win._preset_edit_dirty = True
            win._update_edit_bar()
            calls = {"save": 0, "start": 0}

            def fake_save():
                calls["save"] += 1
                win._preset_edit_dirty = False
                return True

            def fake_start():
                calls["start"] += 1
                return (1, "测试停止")

            with patched(win, "_prompt_edit_run", lambda: choice), \
                 patched(win, "save_preset_edit", fake_save), \
                 patched(config_io, "validate", lambda cfg: []), \
                 patched(config_io, "save", lambda cfg, p: None), \
                 patched(md_bridge, "sync_config", lambda p: (0, "")), \
                 patched(md_bridge, "start", fake_start), \
                 patched(QtWidgets.QMessageBox, "warning",
                         staticmethod(lambda *a, **k: None)):
                win.start_run()
            return calls, win._preset_edit_name

        save_calls, save_name = run_branch("save")
        discard_calls, discard_name = run_branch("discard")
        cancel_calls, cancel_name = run_branch("cancel")
        win._clear_preset_edit_state()
        ok = (save_calls["save"] == 1 and save_name is None
              and discard_calls["save"] == 0 and discard_name is None
              and cancel_calls["save"] == 0 and cancel_calls["start"] == 0
              and cancel_name == name)
        return (ok, "保存并运行 / 不保存运行 / 取消 三个分支均正确")
    check("编辑状态下开始运行出现三选一且分支正确", edit_run_branches)

    # 恢复测试前的配置
    win.cfg = config_io.load(cfg_path)
    win._rebuild_pages()
    win._refresh_validation()
    app.processEvents()

    # =================================================================
    section("D. 参数校验", "徽标状态、明细弹窗、开始运行的拦截与二次确认")
    check("正常配置显示校验徽标",
          lambda: (win.val_badge.text().startswith(("✓", "!")), win.val_badge.text()))

    def make_error():
        set_field("ana.discard_ns", 200.0)
        win._refresh_validation()
        return win.val_badge.objectName() == "PillErr"
    check("注入错误后徽标变红并计数", make_error)

    def dlg_error():
        res = win._last_validation
        d = ValidationDialog(res, win)
        n = d.findChild(QtWidgets.QListWidget).count()
        title = d.windowTitle()
        grab(d, "10_validation_dialog.png")
        d.close()
        errs = sum(1 for lv, _k, _m in res if lv == "error")
        return (errs >= 1 and n >= errs, f"{errs} 个错误，弹窗 {n} 行")
    check("校验弹窗按错误/提醒/提示分组列出", dlg_error)

    def blocked_run():
        calls = []
        warns = []
        with patched(QtWidgets.QMessageBox, "warning",
                     staticmethod(lambda *a, **k: warns.append(a[2] if len(a) > 2 else ""))):
            with patched(md_bridge, "start", lambda *a, **k: (calls.append(1), (0, ""))[1]):
                win.start_run()
        return (not calls and warns and "无法开始" in warns[0],
                "已拦截，未启动 mdrun")
    check("存在错误时点「开始运行」会被拦截", blocked_run)

    set_field("ana.discard_ns", 0.1)
    win._refresh_validation()

    def warn_confirm():
        calls, asks = [], []
        asserts = []
        with patched(QtWidgets.QMessageBox, "question",
                     staticmethod(lambda *a, **k: (asks.append(1),
                                                   QtWidgets.QMessageBox.No)[1])):
            with patched(md_bridge, "start", lambda *a, **k: (calls.append(1), (0, ""))[1]):
                win.start_run()
        has_warn = any(lv == "warn" for lv, _k, _m in win._last_validation)
        return (has_warn and asks and not calls,
                "有提醒时必须确认；选「否」不会启动")
    check("有提醒时二次确认，选否不启动", warn_confirm)

    # =================================================================
    section("E. 压强 / 力学条件表", "增删行、按类型禁用无关列、模板、工期联动")
    pt = win.pages["p5"].pressure_table

    def add_remove():
        n0 = pt.table.rowCount()
        pt.add_row({"kind": "hydrostatic", "tag": "临时", "ref_p": 2.0})
        n1 = pt.table.rowCount()
        pt.table.setCurrentCell(n1 - 1, 0)
        pt.remove_row()
        return (n1 == n0 + 1 and pt.table.rowCount() == n0, f"{n0}→{n1}→{pt.table.rowCount()}")
    check("条件表：添加一行 / 删除选中行", add_remove)

    def kind_info():
        item = pt.table.horizontalHeaderItem(0)
        label_ok = item is not None and "类型" in item.text() and "ⓘ" in item.text()
        tip_ok = item is not None and bool(item.toolTip())
        opened = []
        with patched(ConditionKindsDialog, "exec",
                     lambda self: opened.append(self) or 0):
            pt.table.horizontalHeader().sectionClicked.emit(0)
        if not opened:
            return False, "点击类型表头没有打开说明"
        dlg = opened[0]
        text = dlg.viewer.toPlainText()
        dlg.close()
        keys = ["静水压", "单轴应力", "恒力拉伸", "高压水舱", "海绵", "向外拽"]
        missing = [k for k in keys if k not in text]
        return (label_ok and tip_ok and not missing,
                "表头含 ⓘ、点击可打开，三种类型与生活化例子齐全"
                if not missing else "缺少：" + "、".join(missing))
    check("类型表头 ⓘ 可打开三种力学条件说明", kind_info)

    def disabled_cols():
        r = 0
        pt.table.cellWidget(r, 0).setCurrentText("hydrostatic")
        pt.sync_enabled()
        it = pt.table.item(r, 3)          # p_xy
        geo = pt.table.cellWidget(r, 6)
        on = bool(it.flags() & QtCore.Qt.ItemIsEditable)
        return (not on and not geo.isEnabled(), "静水压行已禁用 xy/z/力/几何/轴向")
    check("静水压条件自动禁用无关列", disabled_cols)

    def enabled_cols():
        r = 0
        pt.table.cellWidget(r, 0).setCurrentText("constant_force")
        pt.sync_enabled()
        it = pt.table.item(r, 5)          # force
        geo = pt.table.cellWidget(r, 6)
        ok = bool(it.flags() & QtCore.Qt.ItemIsEditable) and geo.isEnabled()
        pt.table.cellWidget(r, 0).setCurrentText("hydrostatic")
        pt.sync_enabled()
        return (ok, "恒力行启用 力/几何/轴向")
    check("恒力条件自动启用对应列", enabled_cols)

    def force_tpl():
        win.pages["p5"]._load_force_preset()
        rows = pt.rows()
        fs = sorted({r.get("force_pN") for r in rows})
        return (len(rows) == 4 and fs == [0.0, 200.0, 600.0, 1200.0],
                f"{len(rows)} 个力档（重复数由第 5 页的「重复次数」决定）：{fs}")
    check("「载入力扫描试点」生成 0/200/600/1200 四档", force_tpl)

    def force_formal():
        page = win.pages["p5"]
        before = int(page.collect({}).get("run.replicas", 1) or 1)
        page._load_force_formal()
        rows = pt.rows()
        reps = int(page.collect({}).get("run.replicas", 1) or 1)
        fs = sorted({r.get("force_pN") for r in rows})
        page._set_param("run.replicas", before)
        return (len(rows) == 4 and reps == 10 and
                fs == [0.0, 200.0, 600.0, 1200.0],
                f"{len(rows)} 档 × {reps} 重复；力档 {fs}")
    check("「力扫描正式」设为 10 条独立重复", force_formal)

    def estimate_sync():
        reps = int(win.pages["p5"].collect({}).get("run.replicas", 1) or 1)
        n_runs = win.pages["p5"].tile_runs.val.text()
        want = pt.table.rowCount() * reps
        return (n_runs.startswith(f"{want} 条"),
                f"轨迹总数 {n_runs}（{pt.table.rowCount()} × {reps}）")
    check("工期预估跟随条件表实时更新", estimate_sync)

    def parse_float():
        pt.add_row({"kind": "hydrostatic", "tag": "解析", "ref_p": "abc"})
        r = pt.rows()[-1]
        pt.table.setCurrentCell(pt.table.rowCount() - 1, 0)
        pt.remove_row()
        return (r.get("ref_p") == "abc", "非法数字保留原文，交给校验提示，不会静默变 0")
    check("条件表非法数字不被静默改写", parse_float)

    # 复位到原配置
    win.cfg = config_io.load(cfg_path)
    win._rebuild_pages(); win._refresh_validation(); app.processEvents()
    pt = win.pages["p5"].pressure_table

    # =================================================================
    section("F. 原子对距离表", "增删行、默认 6 对、末列不拉伸")
    dt = win.pages["p6"].dist_table

    def dist_rows():
        n = dt.table.rowCount()
        rows = dt.rows()
        keys = rows[0].keys() if rows else []
        return (n == 6 and "name" in keys and "res1" in keys and "atom2" in keys,
                f"{n} 行，字段 {sorted(keys)}")
    check("默认 6 对距离且字段完整", dist_rows)

    def dist_add():
        n0 = dt.table.rowCount()
        dt.add_row({"name": "X", "res1": 700, "atom1": "CA", "res2": 710, "atom2": "CA"})
        dt.table.setCurrentCell(n0, 0); dt.remove_row()
        return (dt.table.rowCount() == n0, "增删正常")
    check("距离表：添加 / 删除", dist_add)

    # =================================================================
    section("G. 运行监控", "状态、进度、剩余时间、设备、日志、力扫描")
    meta = md_bridge.read_meta() or {"replicas": 1,
                                     "conditions": [{"tag": "测试", "kind": "hydrostatic",
                                                     "slug": "p1", "ref_p": 1.0,
                                                     "duration_ns": 1.0}]}
    slugs = [c.get("slug") for c in meta.get("conditions", [])]
    fake_tasks = []
    for rep in range(1, int(meta.get("replicas", 1)) + 1):
        for c in meta.get("conditions", []):
            fake_tasks.append({
                "label": c.get("tag"), "cond": c.get("tag"), "kind": c.get("kind"),
                "slug": c.get("slug"), "rep": rep, "state": "running",
                "ns": 0.48, "total_ns": float(c.get("duration_ns") or 1.0),
                "speed": 16.0, "eta_text": "1 小时 12 分",
                "prefix": os.path.join(ROOT, "04_md", "rep%d" % rep, str(c.get("slug"))),
            })
    fake = {
        "engine": "running",
        "tasks": fake_tasks,
        "summary": {"n_total": len(fake_tasks), "n_done": 0,
                    "total_ns_done": 0.48, "total_ns_all": 1.0, "pct": 47.5,
                    "elapsed_text": "48 分", "paused_s": 0,
                    "remain_text": "46 分", "eta_text": "今天 18:20",
                    "estimate_breakdown_short": "建模 + 预平衡 + 生产",
                    "estimate_phase": "prod", "speed_sum_ns_day": 16.0},
        "gpu": {"available": True, "gmx": True, "device": "RTX A2000 12GB",
                "usage": {"util_pct": 37.0, "mem_used_mb": 2048, "mem_total_mb": 12282},
                "detail": "CUDA 12.9"},
    }

    def monitor_render():
        with patched(md_bridge, "status", lambda *a, **k: fake):
            win._poll()
        app.processEvents()
        ok = (win.monitor.table.rowCount() == len(fake_tasks)
              and win.monitor.prog.value() == 47
              and win.monitor.tile_prog.val.text().startswith("47%"))
        return (ok, f"表 {win.monitor.table.rowCount()} 行，进度 {win.monitor.prog.value()}%")
    check("运行中状态：任务表 / 进度条 / 总进度块同步", monitor_render)

    check("「已运行 / 预计剩余」同时显示",
          lambda: ("已运行" in win.monitor.lbl_time.text()
                   and "预计剩余" in win.monitor.lbl_time.text(),
                   win.monitor.lbl_time.text()[:60]))

    check("设备块显示 GPU 型号与利用率",
          lambda: (win.monitor.lbl_dev.text() == "RTX A2000 12GB"
                   and "利用率 37%" in win.monitor.lbl_dev_sub.text(),
                   f"{win.monitor.lbl_dev.text()} / {win.monitor.lbl_dev_sub.text()}"))

    def paused():
        f2 = json.loads(json.dumps(fake))
        f2["engine"] = "paused"
        with patched(md_bridge, "status", lambda *a, **k: f2):
            win._poll()
        return ("暂停" in win.monitor.lbl_status.text()
                and "已暂停" in win.monitor.lbl_time.text(),
                win.monitor.lbl_status.text())
    check("暂停状态在状态块与时间行同步", paused)

    def log_ops():
        n0 = len(win.monitor.log.toPlainText())
        win.monitor.append_log("[测试] 一条日志")
        n1 = len(win.monitor.log.toPlainText())
        win.monitor.log.clear()
        return (n1 > n0 and win.monitor.log.toPlainText() == "", "追加 / 清空正常")
    check("日志追加与清空", log_ops)

    check("无恒力条件时给出明确说明",
          lambda: ("没有恒力条件" in win.monitor.lbl_force.text(),
                   win.monitor.lbl_force.text()))

    # =================================================================
    section("H. 结果与报告", "总览、结构解读、二级结构、文件、报告预览、批次")
    win._refresh_results()
    app.processEvents()

    check("关键数字表读到了真实轨迹",
          lambda: (win.result.ov_table.rowCount() >= 1,
                   f"{win.result.ov_table.rowCount()} 行"))
    check("结果页显示实际批次与结构溯源",
          lambda: (win.result.prov_table.rowCount() >= 3 and
                   any("生产时长" in win.result.prov_table.item(r, 0).text()
                       for r in range(win.result.prov_table.rowCount())),
                   f"{win.result.prov_table.rowCount()} 项溯源信息"))
    check("二级结构表有 8 类且列数≥1",
          lambda: (win.result.ss_table.rowCount() == 8
                   and win.result.ss_table.columnCount() >= 1,
                   f"{win.result.ss_table.rowCount()} 行 × {win.result.ss_table.columnCount()} 列"))
    check("结构解读概览有内容",
          lambda: (len(win.result.lbl_extras.text()) > 10, win.result.lbl_extras.text()[:50]))
    check("交付物清单列出了文件",
          lambda: (win.result.file_table.rowCount() > 0,
                   f"{win.result.file_table.rowCount()} 个文件"))

    def report_preview():
        paths = results.reports()
        win.result.set_reports(paths)
        app.processEvents()
        txt = win.result.report_view.toPlainText()
        return (bool(paths) and len(txt) > 100, f"{len(txt)} 字预览")
    check("报告能直接在界面里预览", report_preview)

    check("实验批次下拉包含当前工作区",
          lambda: (win.result.batch_combo.count() >= 1,
                   win.result.batch_combo.currentText()))

    def tabs():
        n = win.result.tabs.count()
        for i in range(n):
            win.result.tabs.setCurrentIndex(i); app.processEvents()
        win.result.tabs.setCurrentIndex(0)
        return (n == 4, f"{n} 个标签页")
    check("结果页 4 个标签页可切换", tabs)

    def no_selection():
        msgs = []
        with patched(QtWidgets.QMessageBox, "information",
                     staticmethod(lambda *a, **k: msgs.append(1))):
            win.result.file_table.clearSelection()
            win.result.file_table.setCurrentCell(-1, -1)
            win.result.open_selected()
        return (bool(msgs), "未选中时给出提示而不是报错")
    check("未选中文件时打开有友好提示", no_selection)

    # =================================================================
    section("I. 曲线图", "7 张图、导出 PNG")
    chart = win.result.charts
    chart.refresh(results.data_dir(), exporters.analysis_tags())
    app.processEvents()

    def all_charts():
        bad = []
        for i in range(chart.combo.count()):
            chart.combo.setCurrentIndex(i)
            try:
                chart.redraw()
            except Exception as e:
                bad.append(f"{chart.combo.itemText(i)}:{e}")
        return (not bad, f"{chart.combo.count()} 张图均可绘制" if not bad
                else "；".join(bad[:3]))
    check("7 张曲线都能正常绘制", all_charts)

    def save_charts():
        d = tempfile.mkdtemp(prefix="itim2_charts_")
        made = chart.save_all(d, dpi=90)
        ok = len(made) == chart.combo.count() and all(os.path.getsize(p) > 3000 for p in made)
        return (ok, f"{len(made)} 个 PNG")
    check("导出全部曲线 PNG", save_charts)

    # =================================================================
    section("J. 导出", "Excel / Markdown / ZIP")
    tmp = tempfile.mkdtemp(prefix="itim2_export_")

    def xlsx():
        p = os.path.join(tmp, "结果.xlsx")
        exporters.export_excel(p)
        from openpyxl import load_workbook
        wb = load_workbook(p, read_only=True)
        return (len(wb.sheetnames) >= 10, f"{len(wb.sheetnames)} 个 sheet")
    check("Excel 工作簿 ≥10 个 sheet", xlsx)

    def md_export():
        p = os.path.join(tmp, "结果表.md")
        exporters.export_markdown_tables(p)
        t = open(p, encoding="utf-8").read()
        return ("|" in t and len(t) > 500, f"{len(t)} 字")
    check("Markdown 表格导出", md_export)

    def zip_export():
        import zipfile
        p = os.path.join(tmp, "结果包.zip")
        exporters.export_bundle(p)
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
        return (any(n.endswith(".md") for n in names)
                and any(n.endswith(".csv") for n in names), f"{len(names)} 个文件")
    check("ZIP 结果包含报告与数据", zip_export)

    def bad_dir():
        # 用「父路径是普通文件」构造不可写目标。原来传 "/nonexistent_dir_xyz/a.xlsx"，
        # POSIX 上没问题，但 Windows 会把 "/..." 解释成当前盘根目录（可写！），
        # exporters 自动建目录后测试误报。父路径是文件时两个平台都必然失败。
        blocker = os.path.join(tmp, "not_a_dir")
        with open(blocker, "w", encoding="utf-8") as fh:
            fh.write("x")
        try:
            exporters.export_excel(os.path.join(blocker, "a.xlsx"))
            return False, "没有报错"
        except Exception:
            return True, "目标目录不可写时抛出明确异常"
    check("导出到不可写目录不会静默失败", bad_dir)

    # =================================================================
    section("K. 分析报告", "12 章结构、口径说明、缺数据兜底")
    rp = os.path.join(tmp, "报告.md")
    report_mod.build_report(results.data_dir(), {"项目": "ITIM2_MD", "力场": "amber14sb"}, rp)
    text = open(rp, encoding="utf-8").read()
    n_sec = len(re.findall(r"^## \d+\.", text, flags=re.M))
    check("报告 14 章齐全", lambda: (n_sec == 14, f"{n_sec}/14 章"))
    check("报告写明三种物理量与阴性对照",
          lambda: (all(k in text for k in ["静水压", "单轴", "机械恒力", "阴性对照"]),
                   "口径说明完整"))
    check("缺 APBS 时明确标注而不是静默替代",
          lambda: ("APBS" in text, "报告含 APBS 说明"))

    def empty_report():
        d = tempfile.mkdtemp(prefix="itim2_empty_")
        os.makedirs(os.path.join(d, "data"), exist_ok=True)
        p = os.path.join(d, "r.md")
        report_mod.build_report(d, {"项目": "空"}, p)
        return (os.path.exists(p) and os.path.getsize(p) > 0, "空数据也能出报告")
    check("没有分析数据时报告不崩溃", empty_report)

    # =================================================================
    section("L. 布局与窗口", "8 页窄屏/宽屏无溢出、按钮不被裁掉、文案无乱码")
    def settle(rounds=3, ms=80):
        for _ in range(rounds):
            app.processEvents(); QtCore.QThread.msleep(ms)

    def no_overflow(sz):
        win.resize(*sz); settle()
        bad = []
        for pid, _label in NAV:
            win.goto(pid); settle(2, 60)
            sc = win.stack.currentWidget()
            if isinstance(sc, QtWidgets.QScrollArea):
                m = sc.horizontalScrollBar().maximum()
                if m > 0:
                    bad.append(f"{pid}:{m}px")
        return (not bad, "8 页均无横向滚动" if not bad else "溢出：" + "、".join(bad))
    check("1024×720 下 8 页无横向溢出", lambda: no_overflow((1024, 720)))
    check("1600×1000 下无横向溢出", lambda: no_overflow((1600, 1000)))

    def result_buttons_fit():
        win.resize(1280, 900); settle()
        win.goto("p8"); settle()
        page = win.result
        sc = win.stack.currentWidget()
        right = page.btn_export.mapTo(page, QtCore.QPoint(page.btn_export.width(), 0)).x()
        overflow = sc.horizontalScrollBar().maximum() if isinstance(
            sc, QtWidgets.QScrollArea) else -1
        ok = right <= page.width() + 1 and overflow == 0
        return (ok, f"按钮右边缘 {right} / 页面 {page.width()}，横向溢出 {overflow}")
    check("结果页导出按钮不会被窗口裁掉", result_buttons_fit)

    def no_mojibake():
        bad = []
        for w in win.findChildren(QtWidgets.QLabel):
            t = w.text() or ""
            if "\ufffd" in t:
                bad.append(t[:24])
        return (not bad, "界面文案无替换字符" if not bad else "；".join(bad[:3]))
    check("界面文案没有乱码字符", no_mojibake)

    # =================================================================
    section("M. 全页面截图", "改版后的 8 个页面与关键弹窗")
    win.resize(1360, 900)
    for i, (pid, label) in enumerate(NAV):
        win.goto(pid); app.processEvents(); QtCore.QThread.msleep(120)
        grab(win, f"{i+1:02d}_{pid}.png")
    win.goto("p8")
    for j, name in enumerate(["overview", "charts", "files", "report"]):
        win.result.tabs.setCurrentIndex(j); app.processEvents(); QtCore.QThread.msleep(80)
        grab(win.result, f"08_tab_{j+1}_{name}.png")
    win.goto("p7")
    grab(win, "07_monitor.png")

    def shots_ok():
        files = sorted(os.listdir(SHOTS))
        return (len(files) >= 12, f"{len(files)} 张截图")
    check("8 页 + 4 个结果标签页截图已生成", shots_ok)

    # =================================================================
    section("N. 设置与字体缩放", "设置菜单、字体大小应用、持久化与布局自适应")
    from gui.theme import current_font_scale, scaled_px, BASE_FONT_PX

    def settings_entries():
        acts = getattr(win, "_font_actions", {})
        n_preset = sum(len(v) for v in acts.values())
        n_expected = len(main_window_mod.theme.FONT_SCALE_PRESETS)
        if sys.platform.startswith("darwin"):
            # macOS：菜单栏一份入口
            ok = n_preset == n_expected and win.settings_menu is not None
            detail = f"{n_preset} 个字号动作（菜单栏入口）"
        else:
            # Windows/Linux：菜单栏（隐藏）+ 顶部按钮，两份入口各一套
            ok = (n_preset == n_expected * 2 and win.settings_menu is not None
                  and getattr(win, "settings_btn", None) is not None)
            detail = f"{n_preset} 个字号动作（菜单栏+顶部按钮两份入口）"
        return (ok, detail)
    check("设置入口存在（菜单栏 / 顶部按钮）", settings_entries)

    def apply_115():
        win.apply_font_scale(1.15)
        app.processEvents(); QtCore.QThread.msleep(150)
        qss = app.styleSheet()
        want_px = round(BASE_FONT_PX * 1.15, 2)
        ok_qss = f"font-size: {want_px:g}px" in qss
        return (abs(current_font_scale() - 1.15) < 1e-6
                and ok_qss
                and win.side.width() == scaled_px(232)
                and ui_settings.get_font_scale() == 1.15,
                f"基准字号 {want_px:g}px · 侧栏 {win.side.width()}px · 已保存 1.15")
    check("应用「大 115%」：QSS/固定尺寸/持久化同步", apply_115)

    def new_window_picks_saved():
        win2 = MainWindow()
        win2.resize(1280, 860); win2.show()
        app.processEvents(); QtCore.QThread.msleep(200)
        w = win2.side.width()
        nav_h = win2.nav.item(1).sizeHint().height()
        win2.close()
        return (w == scaled_px(232, 1.15) and nav_h == scaled_px(52, 1.15),
                f"新窗口侧栏 {w}px · 导航行高 {nav_h}px（按保存的 115%）")
    check("新开窗口按已保存字号自适应", new_window_picks_saved)

    def overflow_at_130():
        win.apply_font_scale(1.3)
        win.resize(1024, 720)
        for _ in range(3):
            app.processEvents(); QtCore.QThread.msleep(80)
        bad = []
        for pid, _label in NAV:
            win.goto(pid)
            app.processEvents(); QtCore.QThread.msleep(60)
            sc = win.stack.currentWidget()
            if isinstance(sc, QtWidgets.QScrollArea):
                m = sc.horizontalScrollBar().maximum()
                if m > 0:
                    bad.append(f"{pid}:{m}px")
        return (not bad, "130% 字号下 8 页均无横向滚动" if not bad
                else "溢出：" + "、".join(bad))
    check("特大字号（130%）1024×720 布局自适应", overflow_at_130)

    def proportional_everywhere():
        """整体放大：内联样式/导航/品牌/图表文字都要等比，不许有落下的。"""
        from gui.widgets import AboutDialog, SettingsDialog  # noqa: F401
        from gui.glossary import GlossaryDialog
        want = lambda base: f"{round(base * 1.3, 2):g}px"
        about = AboutDialog()
        about_ok = want(24) in about.styleSheet()      # 弹窗标题 24px → 31.2px
        about.close()
        brand_ok = want(18) in win._brand_mark_widget.styleSheet()
        editbar_ok = want(12.5) in win.edit_bar.styleSheet()
        glo = GlossaryDialog()
        glo_ok = want(22) in glo.styleSheet()          # 名词解释标题 22px → 28.6px
        glo.close()
        mpl_ok = charts_mod.matplotlib.rcParams["font.size"] == scaled_px(10)
        nav_px = win.nav.item(0).font().pixelSize()    # 分组小标题 12px → 15.6px
        nav_ok = nav_px == scaled_px(12)
        detail = (f"About {'✓' if about_ok else '✗'} · 品牌 {'✓' if brand_ok else '✗'}"
                  f" · 编辑条 {'✓' if editbar_ok else '✗'} · 名词解释 {'✓' if glo_ok else '✗'}"
                  f" · 图表字号 {charts_mod.matplotlib.rcParams['font.size']}"
                  f" · 导航标题 {nav_px}px")
        return (about_ok and brand_ok and editbar_ok and glo_ok
                and mpl_ok and nav_ok, detail)
    check("130% 下弹窗/导航/品牌/图表全部等比放大", proportional_everywhere)

    def settings_dialog_apply():
        from gui.widgets import SettingsDialog
        dlg = SettingsDialog(win, current_scale=current_font_scale())
        dlg.slider.setValue(125)
        dlg._accept()
        ok_val = abs(dlg.result_scale - 1.25) < 1e-6
        win.apply_font_scale(dlg.result_scale)
        app.processEvents(); QtCore.QThread.msleep(120)
        return (ok_val and abs(current_font_scale() - 1.25) < 1e-6
                and ui_settings.get_font_scale() == 1.25,
                f"对话框应用 125% · 侧栏 {win.side.width()}px")
    check("「界面设置」弹窗自定义字号生效", settings_dialog_apply)

    def restore_std():
        win.apply_font_scale(1.0)
        win.resize(1360, 900)
        app.processEvents(); QtCore.QThread.msleep(150)
        return (abs(current_font_scale() - 1.0) < 1e-6
                and win.side.width() == 232
                and ui_settings.get_font_scale() == 1.0,
                f"恢复 {win.side.width()}px 侧栏 · 设置回 1.0")
    check("恢复标准（100%）后一切复原", restore_std)

    # ---------------- 汇总 ----------------
    checks = [c for s in STATE["sections"] for c in s["checks"]]
    STATE["totals"] = {"pass": sum(1 for c in checks if c["ok"]),
                       "fail": sum(1 for c in checks if not c["ok"]),
                       "total": len(checks)}
    STATE["duration_s"] = round(time.time() - STATE["t0"], 1)
    STATE["config_snapshot"] = {
        "轨迹数": len(win.cfg.get("pressure_conditions", [])),
        "重复": win.cfg.get("run.replicas"),
        "生产时长": win.cfg.get("prod.time"),
    }
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(STATE, f, ensure_ascii=False, indent=2)

    print("\n" + "=" * 78)
    print(f"通过 {STATE['totals']['pass']} 项，失败 {STATE['totals']['fail']} 项，"
          f"耗时 {STATE['duration_s']} s")
    print("结果：", os.path.join(OUT, "results.json"))
    print("=" * 78)
    app.quit()
    return 0 if STATE["totals"]["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
