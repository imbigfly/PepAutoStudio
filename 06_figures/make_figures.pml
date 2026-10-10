# ============================================================
# PyMOL 出图脚本：标注 Y702 位点与关键原子对距离
#
# 用法:
#   pymol -cq make_figures.pml -- <输入结构.pdb> <输出图.png> [标题] [dpi]
#
# 注意：旧版脚本里写的是 `load @inp@, mol` / `png @out@`，
# 那是模板占位符，PyMOL 并不会替换，所以它从来就出不了图。
# 现在改成在 python 块里用 cmd API，参数从 sys.argv 真实读取。
# ============================================================
python
import sys
from pymol import cmd

# 实测：PyMOL 会把 `--` 和脚本名都吃掉，sys.argv[0] 是 pymol/__init__.py，
# 真正的自定义参数从 sys.argv[1] 开始。
argv = sys.argv[1:]
inp = argv[0] if len(argv) > 0 else "frame.pdb"
out = argv[1] if len(argv) > 1 else "figure.png"
try:
    dpi = int(argv[3]) if len(argv) > 3 else 300
except ValueError:
    dpi = 300

cmd.reinitialize()
cmd.load(inp, "mol")

# ---- 显示风格：只留侧链，主链收细；Y702 高亮成青色（与原报告一致）----
cmd.bg_color("white")
cmd.hide("everything")
cmd.show("sticks", "mol")
cmd.set("stick_radius", 0.14)
cmd.color("grey80", "mol")
cmd.color("cyan", "mol and resi 702")
try:
    cmd.util.cnc("mol")
except Exception:
    pass

# ---- 关键距离标注 ----
pairs = [("Y702-K707", 702, "OH", 707, "NZ"),
         ("Y702-D709", 702, "OH", 709, "CG"),
         ("S703-K707", 703, "OG", 707, "NZ"),
         ("E704-K707", 704, "CD", 707, "NZ"),
         ("T700-R706", 700, "OG1", 706, "CZ"),
         ("V701-R706", 701, "CA", 706, "CA")]
cmd.hide("labels")
cmd.set("dash_color", "yellow")
cmd.set("dash_width", 2.5)
cmd.set("dash_gap", 0.25)

def _first_coord(sel):
    m = cmd.get_model(sel)
    return list(m.atom[0].coord) if m.atom else None

# 注意：PyMOL 3.x 里 "distance" 不是合法的选择名（会报 Invalid selection name），
# 所以不能靠 cmd.label("distance") 来标数字。改用「在虚线中点放一个带标签的
# 伪原子」这个确定性做法。
# 相机坐标系下的 z 轴，用来把标签沿"垂直于连线"的方向错开，避免互相压字
def _cam_z():
    v = cmd.get_view()
    return [v[6], v[7], v[8]]

def _norm(v):
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]

def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]

for _i, (name, r1, a1, r2, a2) in enumerate(pairs):
    s1 = "resi %d and name %s" % (r1, a1)
    s2 = "resi %d and name %s" % (r2, a2)
    if cmd.count_atoms(s1) == 0:
        s1 = "resi %d and not name H*" % r1
    if cmd.count_atoms(s2) == 0:
        s2 = "resi %d and not name H*" % r2
    if not (cmd.count_atoms(s1) and cmd.count_atoms(s2)):
        print("[pymol] 跳过原子对 %s" % name)
        continue
    cmd.distance(name, s1, s2)
    # cmd.distance() 会自己在虚线中点画一个"数值标签"；我们再放一个伪原子标签，
    # 结果就是同一个距离显示两遍（数字上下叠着，如图所见）。
    # 这里把 distance 对象自带的标签关掉，只留我们自己的（位置可控、可错开）。
    cmd.hide("labels", name)
    c1, c2 = _first_coord(s1), _first_coord(s2)
    if not (c1 and c2):
        continue
    d = sum((c2[i] - c1[i]) ** 2 for i in range(3)) ** 0.5
    axis = _norm([c2[i] - c1[i] for i in range(3)])
    perp = _norm(_cross(axis, _cam_z()))
    off = [perp[i] * (1.1 if _i % 2 == 0 else -1.1) for i in range(3)]
    mid = [(c1[i] + c2[i]) / 2.0 + off[i] for i in range(3)]
    lbl = "_lbl_" + name.replace("-", "_")
    cmd.pseudoatom(lbl, pos=mid, label="%.1f" % d)
    cmd.hide("spheres", lbl)
    cmd.set("label_size", 16, lbl)
    cmd.set("label_color", "black", lbl)
    cmd.set("label_font_id", 7, lbl)
    cmd.set("label_outline_color", "white", lbl)

cmd.set("ray_shadows", 0)
cmd.set("ray_opaque_background", 1)
cmd.set("antialias", 2)
cmd.orient("mol")
cmd.zoom("mol", 1.2)
cmd.set("ray_trace_mode", 0)
cmd.png(out, width=2000, height=1400, dpi=dpi, ray=1)
print("[pymol] wrote %s" % out)
python end
