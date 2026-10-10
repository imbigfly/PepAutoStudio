# -*- coding: utf-8 -*-
"""
从 gui/schema.py 生成设计预览稿 08_gui/mockup.html。

为什么要有这个脚本：
  以前 mockup.html 是手写的静态稿，参数说明和选项会跟真机界面慢慢脱节
  （已经出现过：稿子里还写着 50 ns、charmm36m，而真机是 100 ns、4 个力场）。
  现在稿子的参数区、ⓘ 说明、压强条件表、原子对表、工期预估全部由 schema 生成，
  改 schema 后重跑一次即可，不可能再对不上。

用法:
  cd 08_gui && ./run_selftest.sh          # 顺手确认 schema 没问题
  python make_mockup.py                   # 重新生成 mockup.html

第 7 页「运行监控」与第 8 页「结果与报告」是静态示意（真机是实时数据），
直接从旧稿里原样保留。
"""
import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gui import schema, config_io, build_stamp         # noqa: E402

OUT = os.path.join(HERE, "mockup.html")

# 第 7/8 页 + 脚本原样保留（第一次生成时用来当模板）
TAIL_MARK = "  <!-- ============ 7 运行监控 ============ -->"
HEAD_MARK = "  <!-- ============ 1 项目与结构 ============ -->"
# 标题栏那行「界面设计稿 vX」，每次生成都重写成 版本号 + 打包时间。
STAMP_RE = re.compile(r'(<div class="sub">)([^<]*)(</div>)')
FIRST_SECTION_MARK = '  <section id="p1" class="page active">'


def esc(s):
    return html.escape(str(s), quote=True)


def label_html(f):
    return esc(f.label) + '<span class="req">*</span>'


def input_html(f, v):
    if f.widget == "check":
        return ('<label class="chk"><input type="checkbox"%s> 启用</label>'
                % (" checked" if v else ""))
    if f.widget == "select":
        opts = "".join('<option%s>%s</option>' % (" selected" if o == v else "", esc(o))
                       for o in (f.options or []))
        return "<select>%s</select>" % opts
    if f.widget == "multi":
        cur = v if isinstance(v, list) else []
        return ('<input value="已选 %d 项 ▾" readonly style="background:#f9fafb">' % len(cur))
    if f.widget == "readonly":
        return '<input value="%s" readonly style="background:#f9fafb">%s' % (
            esc(v), '<span class="unit">%s</span>' % esc(f.unit) if f.unit else "")
    if f.widget == "path" and f.locked:
        return ('<input value="%s" readonly style="background:#f9fafb">'
                '<span class="unit">🔒 自动</span>' % esc(v))
    if f.widget == "path":
        return ('<input value="%s"><button class="btn" type="button">选择…</button>' % esc(v))
    if f.widget == "text":
        return '<input type="text" value="%s">%s' % (
            esc(v), '<span class="unit">%s</span>' % esc(f.unit) if f.unit else "")
    if f.widget == "int":
        return '<input type="number" step="1" value="%s">%s' % (
            esc(v), '<span class="unit">%s</span>' % esc(f.unit) if f.unit else "")
    step = ' step="%s"' % (f.step if f.step else "any")
    return '<input type="number" value="%s"%s>%s' % (
        esc(v), step, '<span class="unit">%s</span>' % esc(f.unit) if f.unit else "")


def desc_html(f):
    out = esc(f.desc)
    if f.recommended:
        out += '<span class="def">推荐 %s</span>' % esc(f.recommended)
    return out


def row_html(f, values):
    return ('      <div class="param">\n'
            '        <div class="p-label">%s</div>\n'
            '        <div class="p-input">%s</div>\n'
            '        <div class="p-desc">%s</div>\n'
            '      </div>' % (label_html(f), input_html(f, values.get(f.key, f.default)),
                               desc_html(f)))


def card_html(title, note, rows, extra=""):
    tag = ' <span class="tag">%s</span>' % esc(note) if note else ""
    return ('    <div class="card">\n      <h3>%s%s</h3>\n%s%s    </div>'
            % (esc(title), tag,
               "\n".join(rows) + "\n" if rows else "", extra))


def group_cards(g, values):
    basic = [f for f in g.fields if not f.advanced]
    adv = [f for f in g.fields if f.advanced]
    out = []
    if basic:
        out.append(card_html(g.title, g.note, [row_html(f, values) for f in basic]))
    if adv:
        inner = "\n".join(row_html(f, values) for f in adv)
        det = ('      <details class="adv">\n'
               '        <summary>▸ 高级参数（%d 项，一般无需修改）</summary>\n'
               '%s\n      </details>\n' % (len(adv), inner))
        out.append(card_html(g.title + " · 高级", g.note, [], det))
    return out


def table_html(columns, rows):
    th = "".join("<th>%s</th>" % esc(c[1]) for c in columns)
    trs = []
    for r in rows:
        tds = "".join("<td>%s</td>" % esc(r.get(c[0], "")) for c in columns)
        trs.append("        <tr>%s</tr>" % tds)
    return ("      <table>\n        <thead><tr>%s</tr></thead>\n"
            "        <tbody>\n%s\n        </tbody>\n      </table>" % (th, "\n".join(trs)))


EST_WARN = (
    '<div class="p-desc" style="background:#fffbeb;color:#92400e;border-radius:8px;'
    'padding:9px 12px;margin:4px 0 10px">'
    '⚠️ 方案原文写「0.2–0.5 大气压」，<b>比常压还低</b>，物理上属于减压。'
    '11 肽受到的实际作用力比热噪声还小 3 个数量级，几乎不可能产生构象差异。'
    '建议同时保留一个 1000–5000 bar 的高压条件做对照。</div>')


def section_html(pg, values, custom_after, first):
    lines = ['  <section id="%s" class="page%s">' % (pg.pid, " active" if first else ""),
             "    <h2>%s</h2>" % esc(pg.title),
             '    <div class="hint">%s</div>' % esc(pg.hint)]
    if pg.pid == "p1":
        pres = schema.PRESETS
        lines.append('    <div class="preset">')
        for name, pv in pres.items():
            lines.append('      <div class="p"><b>%s</b><span>%s</span></div>'
                         % (esc(name), esc(pv.get("desc", ""))))
        lines.append("    </div>")
    for g in pg.groups:
        lines += group_cards(g, values)
    lines += custom_after
    lines.append("  </section>")
    return "\n".join(lines)


def build_help(values):
    h = {}
    for f in schema.all_fields():
        rng = ""
        if f.vmin is not None and f.vmax is not None:
            rng = "%s ～ %s" % (f.vmin, f.vmax) + (" %s" % f.unit if f.unit else "")
        elif f.options:
            rng = " / ".join(f.options)
        h[f.label] = {"what": f.what, "how": f.how, "rec": f.recommended or "", "rng": rng}
    for name, pv in schema.PRESETS.items():
        h[name] = {"what": pv.get("desc", ""), "how": "", "rec": "", "rng": ""}
    return h


# 第 7/8 页是静态示意（真机是实时数据），单独标注，避免被当成真实结果；
# 顺便把旧稿里写死的 50 ns 对齐到当前默认的 100 ns。
TAIL_FIXES = (
    ("<h3>任务列表</h3>", '<h3>任务列表 <span class="tag">示意数据</span></h3>'),
    ("18.5 / 50 ns", "38.5 / 100 ns"),
    ("/ 25,000,000 (", "/ 50,000,000 ("),
    ("step 5,000,000 / 25,000,000", "step 5,000,000 / 50,000,000"),
)

HELP_RE = re.compile(r"var HELP = \{.*?\};\n", re.S)


def normalize_tail(tail):
    for a, b in TAIL_FIXES:
        tail = tail.replace(a, b)
    return tail


def put_help(body, help_json):
    """把 HELP 写进 HTML。

    必须用 lambda：re.sub 的替换串会把 `\n` / `\1` 当转义处理，
    而 help_json 里全是 `\n`（参数说明是多行的），直接传字符串会把它们
    变成真换行，生成出来的 JS 字符串字面量因此断行、整个 HELP 解析失败，
    表现就是"设计稿里点 ⓘ 没反应"。
    """
    repl = "var HELP = " + help_json + ";\n"
    body, n = HELP_RE.subn(lambda _m: repl, body, count=1)
    if n != 1:
        raise SystemExit("找不到 HELP 定义，无法写入 ⓘ 文案")
    return body


def check_help(path):
    """写盘后自检：HELP 能不能被 JSON 解析（即 JS 里不会断行）。"""
    txt = open(path, encoding="utf-8").read()
    m = HELP_RE.search(txt)
    if not m:
        raise SystemExit("自检失败：生成结果里没有 HELP 定义")
    lit = m.group(0)[len("var HELP = "):-2]
    try:
        parsed = json.loads(lit)
    except ValueError as ex:
        raise SystemExit("自检失败：HELP 不是合法 JSON（ⓘ 会点不开）：%s" % ex)
    return parsed


def main():
    src = open(OUT, encoding="utf-8").read()
    # 幂等：第一次生成时稿子里有 HEAD_MARK，生成后标记被替换掉，
    # 之后再跑就从「第 1 页 section 的起点」切，保证多跑几次结果一致。
    if HEAD_MARK in src:
        head = src[:src.index(HEAD_MARK)]
    else:
        head = src[:src.index(FIRST_SECTION_MARK)]
    tail = src[src.index(TAIL_MARK):]
    tail = normalize_tail(tail)

    # 记下这次生成的时间，并写进标题栏 —— 一眼能看出这份稿子是什么时候打的
    version, stamp = build_stamp.write_build_info()
    stamp_text = "界面设计稿 v%s · 生成于 %s" % (version, stamp)

    def _stamp(match):
        # 必须用 lambda：re.sub 的替换串会把 \1 之类的当转义处理
        return match.group(1) + stamp_text + match.group(3)

    head, n_stamped = STAMP_RE.subn(_stamp, head, count=1)
    if not n_stamped:
        raise SystemExit("自检失败：标题栏里没找到 <div class=\"sub\">，版本号没法写进去")

    cfg = config_io.load(os.path.join(HERE, "config.yaml"))
    values = dict(schema.default_config())
    values.update({k: v for k, v in cfg.items() if k in values})

    # ---- 第 2 页末尾：体系预览（静态示意，逐字保留旧稿）----
    m = re.search(r"    <div class=\"card\">\n      <h3>体系预览（实时估算）</h3>.*?</div>\n(?=  </section>)",
                  src, re.S)
    preview = m.group(0).rstrip("\n") if m else ""
    # 旧稿的预览数字是按旧参数写死的，标注一下来源
    if preview:
        preview = preview.replace("<h3>体系预览（实时估算）</h3>",
                                  "<h3>体系预览（实时估算） <span class=\"tag\">按当前参数估算</span></h3>")

    conds = [{"tag": r.get("tag", ""), "ref_p": r.get("ref_p", ""), "note": r.get("note", "")}
             for r in schema.DEFAULT_PRESSURE_ROWS]
    pairs = schema.DEFAULT_DIST_ROWS

    est = config_io.estimate(schema.default_config())
    est_html = ('      <div class="p-desc" style="font-size:13px;line-height:2">'
                '压强条件数：<b>%d</b> 组　|　重复次数：<b>%d</b> 条　|　'
                '总轨迹数：<b>%d</b> 条<br>'
                '总模拟时长：<b style="color:#2563eb">%.0f ns</b>　|　'
                '单条速度：约 %.1f ns/天　|　预计总机时：'
                '<b style="color:#2563eb">≈ %.1f 天</b><br>'
                '预计轨迹体积：约 %.1f GB</div>'
                % (est["n_conditions"], est["replicas"], est["n_runs"], est["total_ns"],
                   est["speed_per_run"], est["days"], est["est_gb"]))

    CUSTOM = {
        "p2": [preview] if preview else [],
        "p5": [card_html("压强条件", "本项目的核心设置 — 每一行会产生一条独立的轨迹", [],
                         EST_WARN + "\n" + table_html(schema.PRESSURE_COLUMNS, conds)),
               card_html("任务量与工期预估", "", [], est_html)],
        "p6": [card_html("关注的原子对距离",
                         "对应交付物 ③⑤ — 测量这些原子对之间的距离随时间的分布", [],
                         table_html(schema.DIST_COLUMNS, pairs))],
    }

    sections = []
    for i, pg in enumerate(schema.ALL_PAGES):
        sections.append(section_html(pg, values, CUSTOM.get(pg.pid, []), i == 0))

    body = head + "\n".join(sections) + "\n\n" + tail

    # ---- 重新生成 HELP（ⓘ 弹窗文案）----
    help_json = json.dumps(build_help(values), ensure_ascii=False)
    body = put_help(body, help_json)

    with open(OUT, "w", encoding="utf-8") as f:
        f.write(body)
    n_help = len(check_help(OUT))
    print("[make_mockup] 已生成 %s（%d 个参数、%d 页、ⓘ %d 条）"
          % (OUT, len(list(schema.all_fields())), len(schema.ALL_PAGES), n_help))
    print("[make_mockup] 版本 %s · 生成于 %s" % (version, stamp))


if __name__ == "__main__":
    main()
