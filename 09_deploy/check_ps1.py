#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PowerShell 脚本交付前静态检查（包装闸门）。

为什么需要：PowerShell 5.1 读「无 UTF-8 BOM」的脚本会按系统 ANSI 编码
（中文 Windows 是 GBK）解码，中文注释/字符串变乱码时会吞掉引号与花括号，
报出一堆「意外的标记 }」的假语法错误——2026-11-10 客户实测踩过。
本检查强制两件事：
  1. 每个 .ps1 必须带 UTF-8 BOM，且能按 UTF-8 完整解码；
  2. 引号 / 括号 / here-string 必须配平（我们脚本用到的语法子集）。

用法：python 09_deploy/check_ps1.py <目录或文件...>
退出码：0 通过；1 有问题。
"""
import pathlib
import sys


# 本项目脚本约定的助手函数：调用了就必须在同一个文件里定义。
# 2026-11-11 客户实测：build_gromacs_win.ps1 调用了未定义的 Warn，
# 运行到该分支时整脚本崩掉（「无法将 Warn 项识别为 cmdlet」）。
HELPERS = ("Info", "Ok", "Warn", "Fail", "Say", "Banner", "Pause-Exit",
           "Test-Admin", "Download-File", "Download-Any", "Start-AndWait",
           "Find-Msvc", "Find-CudaRoot", "Find-Cmake", "Test-AlreadyBuilt")


def check_helpers(path, text):
    """调用的助手函数必须已定义；顺带抓 $var.0 这类插值错误。"""
    import re
    errs = []
    defined = set(re.findall(r"^\s*function\s+([A-Za-z][\w-]*)", text, re.M))
    called = set()
    for m in re.finditer(r"^\s*([A-Za-z][\w-]*)(?=[\s(])", text, re.M):
        name = m.group(1)
        if name not in HELPERS:
            continue
        line = text[m.start():text.find("\n", m.start())]
        if re.match(r"^\s*function\b", line):
            continue
        called.add(name)
    missing = sorted(called - defined)
    if missing:
        errs.append("调用未定义的助手函数：" + "、".join(missing))
    # "$CudaVersion.0" 会被 PowerShell 当成属性访问而不是字符串拼接
    for m in re.finditer(r'\$[A-Za-z_]\w*\.\d', text):
        line_no = text[:m.start()].count("\n") + 1
        errs.append("第 %d 行疑似插值错误 %r（应写成 ${变量}.数字）"
                    % (line_no, m.group(0)))
    return errs


def check(path):
    raw = pathlib.Path(path).read_bytes()
    errs = []
    if raw[:3] != b"\xef\xbb\xbf":
        errs.append("缺少 UTF-8 BOM（PowerShell 5.1 会按 GBK 解码导致语法错误）")
        text = raw.decode("utf-8", "replace")
    else:
        text = raw[3:].decode("utf-8", "replace")
    if "\ufffd" in text:
        errs.append("UTF-8 解码出现替换符（文件不是合法 UTF-8）")

    stack, in_here = [], None
    for ln, s in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        st = s.strip()
        if in_here:
            if st.startswith(in_here + "@"):        # 结束行：'@ / "@（可带管道）
                in_here = None
            continue
        if st.startswith("@'") and (len(st) == 2 or st[2] in " \t"):
            in_here = "'"
            continue
        if st.startswith('@"') and (len(st) == 2 or st[2] in " \t"):
            in_here = '"'
            continue
        j = 0
        while j < len(s):
            c = s[j]
            if c == "#":
                prev = s[j - 1] if j else " "
                if prev in " \t;(|":
                    break
            if c == "'":
                j += 1
                while j < len(s):
                    if s[j] == "'":
                        if j + 1 < len(s) and s[j + 1] == "'":
                            j += 2
                            continue
                        break
                    j += 1
            elif c == '"':
                j += 1
                while j < len(s):
                    if s[j] == "`":
                        j += 2
                        continue
                    if s[j] == '"':
                        break
                    j += 1
            elif c in "({[":
                stack.append((c, ln))
            elif c in ")}]":
                pairs = {")": "(", "}": "{", "]": "["}
                if not stack or stack[-1][0] != pairs[c]:
                    errs.append("第 %d 行出现不匹配的 %r" % (ln, c))
                else:
                    stack.pop()
            j += 1
    if in_here:
        errs.append("here-string 未闭合")
    if stack:
        errs.append("未闭合括号：" + "、".join("%s@L%d" % x for x in stack[:5]))
    errs += check_helpers(path, text)
    return errs


def main(argv):
    targets = []
    for a in argv:
        p = pathlib.Path(a)
        if p.is_dir():
            targets += sorted(p.rglob("*.ps1"))
        elif p.suffix.lower() == ".ps1":
            targets.append(p)
    if not targets:
        print("没有找到 .ps1 文件")
        return 1
    bad = 0
    for p in targets:
        errs = check(p)
        print(("✓ " if not errs else "✗ ") + str(p))
        for e in errs:
            print("    " + e)
        bad += bool(errs)
    print("结果：%s（%d 个文件）" % ("全部通过" if not bad else "%d 个有问题" % bad,
                                   len(targets)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
