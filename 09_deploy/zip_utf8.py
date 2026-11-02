#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用标准 UTF-8 标记打包目录，确保 Windows 解压后中文文件名不乱码。

用法：python3 zip_utf8.py <源目录> <输出.zip>

macOS 自带的 zip(1) 不会给中文文件名写 UTF-8 标志位（0x800），
Windows 资源管理器可能按本地代码页解码，出现“Σ╕ÇΘö«...”之类乱码。
Python 的 zipfile 在遇到非 ASCII 名称时会自动置 0x800，并保留文件权限位。
"""
import os
import stat
import sys
import zipfile


def add_tree(zf, src, root_name):
    for root, dirs, files in os.walk(src):
        dirs.sort()
        files.sort()
        rel = os.path.relpath(root, src)
        arc_root = root_name if rel == "." else os.path.join(root_name, rel)
        # 显式写入目录项，保留空目录与权限。
        zi = zipfile.ZipInfo(arc_root.rstrip("/") + "/")
        zi.create_system = 3
        zi.external_attr = ((stat.S_IFDIR | 0o755) & 0xFFFF) << 16
        zf.writestr(zi, b"")
        for name in files:
            path = os.path.join(root, name)
            arc = os.path.join(arc_root, name)
            if os.path.islink(path):
                continue
            zf.write(path, arc, compress_type=zipfile.ZIP_DEFLATED,
                     compresslevel=6)


def main():
    if len(sys.argv) != 3:
        print("用法: zip_utf8.py <源目录> <输出.zip>", file=sys.stderr)
        return 2
    src, out = map(os.path.abspath, sys.argv[1:3])
    if not os.path.isdir(src):
        print("源目录不存在: " + src, file=sys.stderr)
        return 2
    if os.path.exists(out):
        os.remove(out)
    root_name = os.path.basename(src.rstrip(os.sep))
    with zipfile.ZipFile(out, "w", allowZip64=True) as zf:
        add_tree(zf, src, root_name)
    # 校验：所有含中文的条目都必须带 UTF-8 标志位。
    with zipfile.ZipFile(out) as zf:
        bad = [i.filename for i in zf.infolist()
               if any(ord(ch) > 127 for ch in i.filename)
               and not (i.flag_bits & 0x800)]
    if bad:
        print("✗ 仍有非 UTF-8 文件名: " + bad[0], file=sys.stderr)
        return 1
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
