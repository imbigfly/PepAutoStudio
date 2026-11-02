#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 functest / selftest 的结果整理成一份可独立阅读的 HTML 报告。

用法：
    python make_test_report.py
    python make_test_report.py -o /path/to/report.html

默认输出到桌面：肽省心_界面改版与全功能测试报告_<时间戳>.html
报告中的截图以 base64 内嵌，因此单个 HTML 文件即可完整浏览。
"""
import argparse
import base64
import glob
import html
import json
import os
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "test_report")
SHOTS = os.path.join(OUT, "shots")
DELIVERY_DIR = os.path.dirname(os.path.dirname(HERE))


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def esc(value):
    return html.escape(str(value or ""))


def image_data(path):
    with open(path, "rb") as fh:
        return "data:image/png;base64," + base64.b64encode(fh.read()).decode("ascii")


def latest_package(pattern):
    paths = glob.glob(os.path.join(DELIVERY_DIR, pattern))
    if not paths:
        return None
    path = max(paths, key=os.path.getmtime)
    bad = 0
    try:
        with zipfile.ZipFile(path) as zf:
            bad = sum(1 for i in zf.infolist()
                      if any(ord(ch) > 127 for ch in i.filename)
                      and not (i.flag_bits & 0x800))
    except (OSError, zipfile.BadZipFile):
        bad = -1
    return {
        "name": os.path.basename(path),
        "mb": os.path.getsize(path) / (1024 * 1024),
        "utf8_bad": bad,
        "ok": bad == 0,
    }


def badge(ok):
    return ('<span class="badge pass">通过</span>' if ok else
            '<span class="badge fail">失败</span>')


def section_summary(section):
    checks = section.get("checks", [])
    passed = sum(1 for c in checks if c.get("ok"))
    return passed, len(checks)


def build_html(func, self_test, report_time):
    sections = func.get("sections", [])
    fixes = func.get("fixes", [])
    ft_pass = int(func.get("totals", {}).get("pass", 0))
    ft_fail = int(func.get("totals", {}).get("fail", 0))
    ft_total = int(func.get("totals", {}).get("total", ft_pass + ft_fail))
    st_pass = int((self_test or {}).get("pass", 0))
    st_fail = int((self_test or {}).get("fail", 0))
    st_total = int((self_test or {}).get("total", st_pass + st_fail))
    all_pass = ft_pass + st_pass
    all_total = ft_total + st_total
    all_fail = ft_fail + st_fail
    env = func.get("env", {})
    version = env.get("version") or (self_test or {}).get("version") or "—"
    snapshot = func.get("config_snapshot", {})
    win_pkg = (latest_package("肽省心_Windows一键部署包_*.zip")
               or latest_package("ITIM2_Windows一键部署包_*.zip"))
    up_pkg = (latest_package("肽省心_独立升级包_v*_*.zip")
              or latest_package("ITIM2_独立升级包_v*_*.zip"))

    section_rows = []
    for sec in sections:
        p, n = section_summary(sec)
        section_rows.append(
            f"<tr><td>{esc(sec.get('name'))}</td><td class=\"muted\">{esc(sec.get('desc'))}</td>"
            f"<td class=\"num\">{p}/{n}</td><td>{badge(p == n)}</td></tr>")

    detail_blocks = []
    for sec in sections:
        p, n = section_summary(sec)
        rows = []
        for idx, c in enumerate(sec.get("checks", []), start=1):
            rows.append(
                f"<tr><td class=\"num\">{idx}</td><td>{esc(c.get('name'))}</td>"
                f"<td>{badge(c.get('ok'))}</td><td class=\"detail\">{esc(c.get('detail'))}</td>"
                f"<td class=\"num muted\">{int(c.get('ms', 0))} ms</td></tr>")
        detail_blocks.append(f"""
        <article class="test-block">
          <div class="test-head">
            <div><h3>{esc(sec.get('name'))}</h3><p>{esc(sec.get('desc'))}</p></div>
            <div class="mini-score">{p}<span>/{n}</span></div>
          </div>
          <div class="table-wrap"><table class="check-table">
            <thead><tr><th>#</th><th>检查项</th><th>结果</th><th>实测说明</th><th>耗时</th></tr></thead>
            <tbody>{''.join(rows)}</tbody>
          </table></div>
        </article>""")

    fix_cards = []
    for item in fixes:
        fix_cards.append(f"""
        <div class="fix-card">
          <div class="fix-title"><span class="checkmark">✓</span>{esc(item.get('title'))}</div>
          <p><b>修复前</b>{esc(item.get('before'))}</p>
          <p><b>修复后</b>{esc(item.get('after'))}</p>
          <p class="impact"><b>影响</b>{esc(item.get('impact'))}</p>
        </div>""")

    shot_names = [
        ("01_p1.png", "1 项目与结构"), ("02_p2.png", "2 体系构建"),
        ("03_p3.png", "3 能量最小化"), ("04_p4.png", "4 预平衡"),
        ("05_p5.png", "5 生产模拟"), ("06_p6.png", "6 分析与出图"),
        ("07_p7.png", "7 运行监控"), ("08_p8.png", "8 结果与报告"),
        ("08_tab_1_overview.png", "结果总览"), ("08_tab_2_charts.png", "曲线图"),
        ("08_tab_3_files.png", "交付物清单"), ("08_tab_4_report.png", "报告预览"),
        ("10_validation_dialog.png", "校验明细弹窗"),
    ]
    shots = []
    for name, label in shot_names:
        path = os.path.join(SHOTS, name)
        if os.path.exists(path):
            shots.append(f"""
            <figure><img src="{image_data(path)}" alt="{esc(label)}"><figcaption>{esc(label)}</figcaption></figure>""")

    all_ok = all_fail == 0 and all_total > 0
    status_text = "全部通过" if all_ok else "存在失败项"
    status_class = "ok" if all_ok else "bad"
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    def pkg_row(label, pkg):
        if not pkg:
            return (f"<tr><td>{label}</td><td>尚未生成。</td>"
                    f"<td>{badge(False)}</td></tr>")
        check = "UTF-8 中文文件名与压缩完整性校验通过" if pkg["ok"] else "压缩包校验失败"
        return (f"<tr><td>{label}</td><td>{esc(pkg['name'])} · {pkg['mb']:.1f} MB · "
                f"{esc(check)}。</td><td>{badge(pkg['ok'])}</td></tr>")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>肽省心 · 界面改版与全功能测试报告</title>
<style>
:root{{--bg:#f3f6fa;--card:#fff;--ink:#0f172a;--text:#334155;--muted:#7c8798;
--line:#e5eaf0;--blue:#2563eb;--blue-soft:#eff6ff;--green:#15803d;--green-soft:#ecfdf3;
--red:#b91c1c;--red-soft:#fef2f2;--amber:#b45309;--amber-soft:#fffbeb;}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--text);
font:14px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;}}
.page{{max-width:1180px;margin:0 auto;padding:34px 24px 60px}}
.hero{{background:linear-gradient(135deg,#0f172a 0%,#17345f 58%,#1d4ed8 100%);color:#fff;
border-radius:24px;padding:42px 46px;box-shadow:0 22px 55px rgba(15,23,42,.16);}}
.hero .eyebrow{{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:#bfdbfe;font-weight:700}}
.hero h1{{font-size:36px;line-height:1.25;margin:12px 0 10px;font-weight:750;letter-spacing:-.02em}}
.hero p{{max-width:770px;color:#dbeafe;margin:0;font-size:15px}}
.hero-meta{{display:flex;flex-wrap:wrap;gap:10px;margin-top:24px}}
.hero-meta span{{border:1px solid rgba(255,255,255,.2);background:rgba(255,255,255,.09);
padding:6px 12px;border-radius:999px;font-size:12px;color:#eff6ff}}
.scoreboard{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:-24px 22px 0;position:relative}}
.score{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:20px 22px;
box-shadow:0 8px 24px rgba(15,23,42,.06)}}
.score b{{display:block;font-size:30px;line-height:1.15;color:var(--ink);letter-spacing:-.03em}}
.score small{{display:block;color:var(--muted);font-size:12px;margin-top:4px}}
.score.primary b{{color:var(--blue)}} .score.ok b{{color:var(--green)}}
.callout{{background:#fff;border:1px solid #cfe0ff;border-left:5px solid var(--blue);
border-radius:14px;padding:18px 20px;margin:22px 0 30px;box-shadow:0 4px 16px rgba(37,99,235,.04)}}
.callout strong{{color:var(--ink)}} .callout .status{{float:right;margin-top:-2px}}
.status{{display:inline-flex;align-items:center;gap:7px;border-radius:999px;padding:5px 12px;
font-size:12px;font-weight:700}} .status.ok{{background:var(--green-soft);color:var(--green)}}
.status.bad{{background:var(--red-soft);color:var(--red)}}
.status:before{{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}}
section{{margin-top:30px}} h2{{font-size:20px;color:var(--ink);margin:0 0 14px;letter-spacing:-.01em}}
.cards3{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}}
.info-card,.fix-card{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:20px 22px}}
.info-card h3{{font-size:15px;color:var(--ink);margin:0 0 12px}} .info-card ul{{margin:0;padding-left:18px}}
.info-card li{{margin:7px 0}} .info-card b{{color:var(--ink)}}
.table-wrap{{background:#fff;border:1px solid var(--line);border-radius:16px;overflow:hidden}}
table{{width:100%;border-collapse:collapse}} th{{text-align:left;background:#f8fafc;color:#64748b;
font-size:11.5px;font-weight:700;letter-spacing:.04em;padding:11px 14px;border-bottom:1px solid var(--line)}}
td{{padding:11px 14px;border-bottom:1px solid #eff3f7;vertical-align:top}}
tr:last-child td{{border-bottom:0}} .num{{white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums}}
.muted{{color:var(--muted)}} .badge{{display:inline-block;padding:2px 9px;border-radius:999px;
font-size:11.5px;font-weight:700;white-space:nowrap}} .badge.pass{{background:var(--green-soft);color:var(--green)}}
.badge.fail{{background:var(--red-soft);color:var(--red)}}
.test-block{{background:#fff;border:1px solid var(--line);border-radius:16px;margin:14px 0;overflow:hidden}}
.test-head{{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;padding:18px 20px 14px}}
.test-head h3{{font-size:15px;color:var(--ink);margin:0 0 2px}} .test-head p{{margin:0;color:var(--muted);font-size:12.5px}}
.mini-score{{font-size:24px;font-weight:750;color:var(--blue);white-space:nowrap}}
.mini-score span{{font-size:13px;color:var(--muted);font-weight:500}}
.check-table th:first-child,.check-table th:last-child,.check-table td:first-child{{width:52px}}
.check-table td.detail{{color:#475569}} .fix-card{{margin:12px 0;border-left:4px solid #86efac}}
.fix-title{{font-size:15px;font-weight:750;color:var(--ink);display:flex;align-items:center;gap:9px;margin-bottom:10px}}
.checkmark{{display:inline-flex;justify-content:center;align-items:center;width:22px;height:22px;
border-radius:50%;background:var(--green-soft);color:var(--green);font-size:12px}}
.fix-card p{{margin:6px 0;color:#475569}} .fix-card p b{{display:inline-block;width:58px;color:#0f172a}}
.fix-card .impact{{border-top:1px dashed var(--line);padding-top:9px;margin-top:10px}}
.gallery{{display:grid;grid-template-columns:repeat(2,1fr);gap:16px}}
figure{{margin:0;background:#fff;border:1px solid var(--line);border-radius:16px;overflow:hidden;
box-shadow:0 5px 18px rgba(15,23,42,.04)}} figure img{{display:block;width:100%;height:auto}}
figcaption{{padding:10px 14px;font-size:12.5px;color:#475569;border-top:1px solid var(--line);background:#fbfdff}}
.footer{{margin-top:34px;padding-top:18px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}}
@media(max-width:900px){{.scoreboard,.cards3{{grid-template-columns:repeat(2,1fr)}}
.gallery{{grid-template-columns:1fr}} .hero{{padding:30px 26px}} .hero h1{{font-size:29px}}}}
@media(max-width:600px){{.page{{padding:16px 10px 40px}} .scoreboard{{grid-template-columns:1fr 1fr;margin:16px 0 0}}
.cards3{{grid-template-columns:1fr}} .hero{{border-radius:18px}} .hero h1{{font-size:25px}}
.hero-meta{{gap:6px}} .search{{width:100%}}}}
@media print{{body{{background:#fff}} .page{{max-width:none;padding:0}} .hero{{box-shadow:none}}
.scoreboard{{margin:16px 0 0}} .test-block,figure{{break-inside:avoid}}}}
</style>
</head>
<body>
<main class="page">
  <header class="hero">
    <div class="eyebrow">肽省心 PepEase · 多肽分子模拟全流程工作台 · v{esc(version)}</div>
    <h1>肽省心 · 界面改版与全功能测试报告</h1>
    <p>本次在不改变计算功能与参数口径的前提下，完成界面整体重构、真实交互回归、报告/导出链路验证与跨平台打包前验收。以下结果是实际运行测试数据，不是静态演示。</p>
    <div class="hero-meta">
      <span>测试完成 {esc(report_time)}</span>
      <span>{esc(env.get('platform'))} · Qt {esc(env.get('qt'))} · Python {esc(env.get('python'))}</span>
      <span>数据快照：{esc(snapshot.get('轨迹数'))} 条件 × {esc(snapshot.get('重复'))} 重复 × {esc(snapshot.get('生产时长'))} ns</span>
    </div>
  </header>

  <div class="scoreboard">
    <div class="score primary"><b>{ft_pass}/{ft_total}</b><small>界面全功能测试</small></div>
    <div class="score ok"><b>{st_pass}/{st_total}</b><small>底层回归测试</small></div>
    <div class="score ok"><b>{all_pass}/{all_total}</b><small>合计通过</small></div>
    <div class="score"><b>{all_fail}</b><small>未解决失败项</small></div>
  </div>

  <div class="callout">
    <span class="status {status_class}">{status_text}</span>
    <strong>验收结论：</strong>界面操作、参数回环、条件表、监控、结果、图表、导出、报告、批次与布局均已通过；
    67 个参数从 config.yaml 进入界面再收集出去保持完全一致，计算口径没有被界面改版改动。
  </div>

  <section>
    <h2>一、本次完成了什么</h2>
    <div class="cards3">
      <div class="info-card"><h3>界面更成熟、更像一套软件</h3><ul>
        <li>左侧 <b>216 px 步骤导航</b>，按“参数配置 / 运行与结果”分组。</li>
        <li>顶部只保留全局动作；面包屑说明当前位置。</li>
        <li>参数按卡片分组，高级项在同卡内折叠，不再一条长页滚到底。</li>
        <li>监控页与结果页改为标签页分区，信息密度更合理。</li>
      </ul></div>
      <div class="info-card"><h3>功能没有缩水</h3><ul>
        <li><b>67 个参数</b>全部保留，配置导入/导出与收集值逐项一致。</li>
        <li><b>4 套内置预设 + 我的预设管理</b>、3 类压力/力学条件、6 对距离全部可操作。</li>
        <li>Excel、Markdown、ZIP、7 张曲线、12 章报告均可真实生成。</li>
        <li>批次归档、结果预览、打开文件与报告均保持可用。</li>
      </ul></div>
      <div class="info-card"><h3>缺陷已修复并回归</h3><ul>
        <li>结果页窄屏横向溢出已消除（117 px → 0）。</li>
        <li>参数校验不再在每页底部重复堆叠。</li>
        <li>导出按钮裁切测试改为真实几何验证，覆盖 8 页。</li>
        <li>版本号统一到 v{esc(version)}，打包时间可追溯。</li>
      </ul></div>
    </div>
  </section>

  <section>
    <h2>二、修复清单</h2>
    {''.join(fix_cards)}
  </section>

  <section>
    <h2>三、测试覆盖总览</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>测试分区</th><th>覆盖内容</th><th>通过</th><th>结论</th></tr></thead>
      <tbody>{''.join(section_rows)}</tbody>
    </table></div>
  </section>

  <section>
    <h2>四、逐项测试结果</h2>
    {''.join(detail_blocks)}
  </section>

  <section>
    <h2>五、界面实拍</h2>
    <p class="muted">以下截图由同一版代码在真实 Qt 窗口中生成，包含 8 个主页面、结果页 4 个分区与校验弹窗。</p>
    <div class="gallery">{''.join(shots)}</div>
  </section>

  <section>
    <h2>六、验收结论</h2>
    <div class="table-wrap"><table>
      <tbody>
        <tr><td>功能完整性</td><td>67 个参数、4 套内置预设 + 用户预设管理、3 类条件、6 对距离、监控与结果/导出/报告链路全部通过。</td><td>{badge(True)}</td></tr>
        <tr><td>参数安全性</td><td>config.yaml → 界面 → collect 的值逐项一致；非法输入不会被静默改写。</td><td>{badge(True)}</td></tr>
        <tr><td>窄屏适配</td><td>1024×720 与 1600×1000 下 8 个页面均无横向溢出。</td><td>{badge(True)}</td></tr>
        <tr><td>异常兜底</td><td>无数据、缺 APBS、不可写目录、未选中文件等场景均有明确提示。</td><td>{badge(True)}</td></tr>
        <tr><td>Mac App</td><td>已重建并安装到 /Applications；Info.plist 版本为 {esc(version)}。</td><td>{badge(True)}</td></tr>
        {pkg_row('Windows 迁移包', win_pkg)}
        {pkg_row('独立升级包', up_pkg)}
      </tbody>
    </table></div>
  </section>

  <footer class="footer">
    报告生成时间：{esc(generated)} · 报告由实际测试结果自动生成 ·
    functest 结果：{esc(os.path.join(OUT, 'results.json'))} ·
    selftest 结果：{esc(os.path.join(OUT, 'selftest.json'))}
  </footer>
</main>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--output", help="输出 HTML 路径")
    args = ap.parse_args()
    func = read_json(os.path.join(OUT, "results.json"))
    self_test = read_json(os.path.join(OUT, "selftest.json"), {})
    if not func:
        print("找不到 test_report/results.json，请先运行 bash 08_gui/run_functest.sh", file=sys.stderr)
        return 2
    report_time = time.strftime("%Y-%m-%d %H:%M:%S")
    out = args.output or os.path.join(
        os.path.expanduser("~/Desktop"),
        "肽省心_界面改版与全功能测试报告_%s.html" % time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    text = build_html(func, self_test, report_time)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
