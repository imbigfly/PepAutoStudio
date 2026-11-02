# -*- coding: utf-8 -*-
"""
参数清单 —— 整个 GUI 的唯一真相源(single source of truth)

界面渲染、参数校验、config.yaml 读写、执行引擎 全部由这里驱动。
每个参数包含:
    label     中文名
    desc      一行短说明(参数行右侧常显)
    what      点 ⓘ 后:"这是什么"
    how       点 ⓘ 后:"怎么选/注意事项"
    unit      单位
    options   下拉选项
    default   默认值
    advanced  是否归入“高级(折叠)”
"""
from dataclasses import dataclass, field
from typing import Any, List, Optional


@dataclass
class Field:
    key: str
    label: str
    desc: str
    what: str
    how: str
    default: Any
    widget: str                      # text/int/float/select/check/path/readonly/multi
    unit: str = ""
    options: Optional[List[str]] = None
    vmin: Optional[float] = None
    vmax: Optional[float] = None
    step: Optional[float] = None
    decimals: int = 2
    advanced: bool = False
    locked: bool = False
    recommended: str = ""
    path_mode: str = "dir"            # path 控件：dir 选目录；file 选文件


@dataclass
class Group:
    title: str
    note: str = ""
    fields: List[Field] = field(default_factory=list)


@dataclass
class Page:
    pid: str
    title: str
    num: str
    hint: str
    groups: List[Group] = field(default_factory=list)


# =====================================================================
# 第 1 步  项目与结构
# =====================================================================
P1 = Page("p1", "项目与结构", "1",
          "确定工作目录、要模拟的肽段序列，以及用什么力场来描述原子间的相互作用。",
          [
            Group("基本设置", "", [
                Field("project.name", "项目名称",
                      "写进分析报告标题、报告文件名和出图标题。",
                      "这个项目的名字，会出现在：分析报告的标题与文件名、"
                      "结构图的图题、以及调度日志的开头。",
                      "建议用英文/数字，避免空格和特殊符号，方便脚本处理。\n"
                      "改名后重新出图 / 重新生成报告，就能看到新名字。",
                      "ITIM2_MD", "text"),
                Field("project.workdir", "工作目录",
                      "固定为本项目文件夹，自动填写，不需要改。",
                      "模拟产生的全部文件（结构、拓扑、轨迹、分析结果）都放在本项目文件夹下，"
                      "各步骤之间靠相对位置互相寻找产物，所以它不能单独挪走。",
                      "本项目是「整包可搬」的：把整个项目文件夹拷到另一台电脑（或另一块硬盘）"
                      "再跑 2_安装.sh 即可，工作目录会自动变成新位置。\n"
                      "想换硬盘 → 搬整个文件夹；不要只改这一项。\n"
                      "此项已锁定为自动值；若要腾空间，请把整个项目文件夹放到空闲 ≥50 GB 的 SSD 上。",
                      "", "path", locked=True, recommended="与本项目文件夹一致（自动）"),
                Field("project.resume", "断点续跑",
                      "开启＝中断后从检查点接着跑；关闭＝被中断的那一段从头重跑。",
                      "开启后，如果某一段模拟被中断（关机/断电/手动停止），下次启动会读取 .cpt "
                      "检查点文件，从断掉的地方继续。\n"
                      "关闭后，被中断的那一段会丢弃检查点、从头重跑；已经完全跑完的段仍然会跳过，不会重做。",
                      "强烈建议开启。分子模拟动辄几天，重跑代价极高。\n"
                      "只有当你怀疑检查点文件损坏、或想故意重跑某段结果时才关闭。",
                      True, "check"),
            ]),
            Group("肽段序列", "决定模拟的对象", [
                Field("seq.sequence", "氨基酸序列",
                      "单字母代码。当前为小鼠 PECAM-1 的 ITIM-2 功能肽段。",
                      "要模拟的肽段的氨基酸序列，用 20 种氨基酸的单字母缩写表示。",
                      "本项目的序列 TVYSEIRKVDP 对应 UniProt Q08481（小鼠 PECAM-1）第 700–710 位。\n"
                      "T=苏氨酸 V=缬氨酸 Y=酪氨酸 S=丝氨酸 E=谷氨酸 I=异亮氨酸\n"
                      "R=精氨酸 K=赖氨酸 V=缬氨酸 D=天冬氨酸 P=脯氨酸",
                      "TVYSEIRKVDP", "text", recommended="TVYSEIRKVDP"),
                Field("seq.first_resid", "起始残基编号",
                      "与全长蛋白编号对齐，Y702 对应全长第 702 位酪氨酸。",
                      "这条肽段第一个氨基酸在整个蛋白里的序号。",
                      "设为 700 后，肽段就是 700–710，其中酪氨酸（Y）正好是 702 号，\n"
                      "与客户方案和原报告中的 Y702 完全对应。改成别的值会导致位点对不上。",
                      700, "int", vmin=1, vmax=9999, recommended="700"),
                Field("seq.net_charge", "净电荷（自动计算）",
                      "由序列自动计算，决定是否需要补反离子。",
                      "整条肽段在生理 pH 下带的总电荷，由带正电的氨基酸（K/R）和带负电的（D/E）以及两端共同决定。",
                      "本序列 E、D 各带 -1，K、R 各带 +1，加上两端后正好抵消，净电荷 = 0，\n"
                      "因此按客户方案“电荷为 0 则不加中和离子”处理。此项自动计算，不可编辑。",
                      0, "readonly", unit="e"),
            ]),
            Group("初始结构来源", "不能静默回退成直链；构建前会校验序列与来源指纹", [
                Field("structure.source", "结构来源",
                      "决定 700–710 这段肽段从哪种三维结构出发。",
                      "初始构象决定了模拟能采样到什么。把一条完全伸展的直链摇 100 ns，"
                      "不能期待它自动折成稳定的 β-折叠；因此不能把直链当成 AlphaFold 或实验结构的替身。",
                      "推荐选择「AlphaFold 预测模型」，并指向本项目 02_structure/ITIM2_from_AF.pdb。\n"
                      "选择「上传 PDB/CIF」时，文件必须包含与序列一致的目标肽段。\n"
                      "「伸展链」只用于诊断对照；选择它时日志和报告会明确标注。",
                      "AlphaFold 预测模型", "select",
                      options=["AlphaFold 预测模型", "上传 PDB/CIF", "伸展链（仅诊断对照）"],
                      recommended="AlphaFold 预测模型"),
                Field("structure.path", "结构文件",
                      "AlphaFold CIF/PDB 或上传的 PDB/CIF；伸展链模式下忽略。",
                      "用于截取目标肽段的原始结构文件。构建时会记录 SHA256，并把目标区域统一重编号到 "
                      "700–710，保证 Y702 等位点编号一致。",
                      "AlphaFold 全长模型：02_structure/AF-Q08481-F1-model_v6.pdb\n"
                      "已截取的对照结构：02_structure/ITIM2_from_AF.pdb\n"
                      "如果文件缺失或序列不匹配，构建会停止并报出原因，不会改用直链。",
                      "02_structure/ITIM2_from_AF.pdb", "path", path_mode="file"),
                Field("structure.chain", "结构链",
                      "文件有多条链时指定使用哪一条；留空则自动搜索序列。",
                      "AlphaFold 单链模型通常为 A。多链复合物请明确填写链 ID，避免截到错误的同源肽段。",
                      "不区分大小写。找不到指定链或序列对不上时会直接报错。",
                      "A", "text"),
                Field("structure.role", "结构角色",
                      "区分正式生产结构与诊断/方法学对照结构。",
                      "production 表示用于正式结论；diagnostic 表示用于检验初始结构影响，"
                      "不能把诊断对照与正式批次混在一起解释。",
                      "同一序列的 α-螺旋、β-发夹等人工构象只能作为诊断对照；"
                      "不能为了匹配 CD 的某个百分比反向构造初始结构。",
                      "production", "select", options=["production", "diagnostic"]),
            ]),
            Group("力场与水模型", "与客户方案一致", [
                Field("ff.forcefield", "蛋白力场",
                      "描述原子间相互作用力的“规则书”。方案指定 amber14sb。",
                      "力场是一整套描述原子间作用力（键、键角、二面角、静电、范德华）的参数集合。\n"
                      "同一结构用不同力场模拟，结果会不同。",
                      "客户方案原文指定的就是 amber14sb，本机 GROMACS 已自带，无需额外安装。\n"
                      "amber99sb-ildn 是更老但同样常用的版本；charmm27 与 oplsaa 是另外两个通用力场。\n"
                      "注意：不同力场能搭配的水模型不一样，界面会自动校验。",
                      "amber14sb", "select",
                      options=["amber14sb", "amber99sb-ildn", "charmm27", "oplsaa"],
                      recommended="amber14sb（与方案一致）"),
                Field("ff.water", "水模型",
                      "水分子的建模方式，必须与力场配套。方案指定 TIP3P。",
                      "水分子有不同表示方法：3 个作用点的（TIP3P）或 4 个点的（TIP4P）。\n"
                      "不同水模型的密度、扩散系数略有差别。",
                      "TIP3P 与 amber 力场是标准搭配，也是客户方案指定值。\n"
                      "不同力场自带的水模型文件不同（例如 amber14sb 没有 TIP4P，charmm27 没有 TIP4P/Ew）；\n"
                      "界面会按所选力场校验，选了跑不通的组合会直接报错，不会跑到一半才失败。",
                      "TIP3P", "select",
                      options=["TIP3P", "TIP4P", "TIP4P/Ew", "SPC", "SPC/E", "OPC"],
                      recommended="TIP3P（与方案一致）"),
                Field("ff.termini", "端基处理",
                      "当前环境只有「带电端基」可行，其余两项会被拦截。",
                      "真实蛋白里这一段肽链两端连接着其它氨基酸；单独拿出来模拟时，\n"
                      "两端是自由的，理论上可以带电（NH3+ / COO-）、不带电（NH2 / COOH）\n"
                      "或用 ACE / NME 封端。",
                      "⚠ 实测结论：本机 GROMACS（2026.3）的 17 个力场目录里，\n"
                      "**没有任何一个定义了 `[ termini ]` 段**，也就是说 `pdb2gmx -ter`\n"
                      "根本不会询问端基，力场一律按“带电端基 NH3+ / COO-”生成。\n"
                      "因此：选「中性端基」或「封端」都会被参数校验直接拦下并说明原因，\n"
                      "不会等跑到一半才失败。\n"
                      "pH 7 下带电端基本来就是物理上正确的选择，保持默认即可。",
                      "带电端基 NH3+ / COO-", "select",
                      options=["带电端基 NH3+ / COO-", "中性端基 NH2 / COOH", "封端 ACE / NME"],
                      advanced=True),
                Field("ff.ignh", "自动补氢",
                      "由力场按规则重新生成氢原子，避免命名冲突。",
                      "结构文件里的氢原子命名方式常常与力场要求不一致，导致报错。",
                      "建议保持开启。程序会删掉原有氢原子，再按力场规则重新加上并自动加氢到正确位置。",
                      True, "check", advanced=True),
            ]),
          ])

# =====================================================================
# 第 2 步  体系构建
# =====================================================================
P2 = Page("p2", "体系构建", "2",
          "把肽段放进一个装水的盒子里——这一步直接决定模拟的速度和真实性。",
          [
            Group("模拟盒子", "", [
                Field("box.type", "盒子形状",
                      "装水的容器形状，影响模拟速度。",
                      "分子模拟使用“周期性边界”：盒子会在各个方向无限重复，\n"
                      "这样表面的分子就不会跑进真空。盒子可以是立方体或更“圆”的十二面体。",
                      "立方体直观、与客户方案一致；十二面体在相同安全距离下能少装约 30% 的水，\n"
                      "速度提升约 1.4 倍，是文献里的常规做法。追求速度可选十二面体。",
                      "立方体 cubic", "select",
                      options=["立方体 cubic", "十二面体 dodecahedron"],
                      recommended="立方体（与方案一致）；追求速度选十二面体"),
                Field("box.distance", "边界距离 d",
                      "肽段表面到盒子壁的最小距离 = 10 Å（方案值）。",
                      "盒子壁与溶质分子之间的最小间隔。",
                      "太小：分子会“看到”自己的周期性镜像并与之发生虚假相互作用，结果不可信；\n"
                      "太大：盒子里水太多，纯粹浪费算力。\n"
                      "常规取值 1.0–1.2 nm。本体系取 1.0 nm 即 10 Å，与客户方案一致。",
                      1.0, "float", unit="nm", vmin=0.5, vmax=3.0, step=0.1,
                      recommended="1.0 nm（方案值）"),
                Field("box.center", "溶质居中",
                      "把肽段摆到盒子正中间。",
                      "让溶质位于盒子几何中心，四周留白均匀。",
                      "建议开启，否则溶质可能贴着盒壁，导致局部水层过薄。",
                      True, "check"),
            ]),
            Group("离子与盐浓度", "", [
                Field("ion.conc", "盐浓度",
                      "已确认：本项目用 0.15 mol/L（生理盐水浓度）。",
                      "向水中额外加入溶解盐（NaCl）的浓度（不含中和反离子）。",
                      "客户 2026-10-09 确认：**盐浓度 = 0.15 mol/L**。\n"
                      "0.15 mol/L 是标准生理盐浓度，作用是屏蔽静电、更贴近体内环境，\n"
                      "也是客户方案里“电荷不为 0 时才加中和离子”之外额外指定的条件。\n"
                      "本肽净电荷为 0，所以不会有额外的中和离子，只有等量的 Na+ / Cl-。\n"
                      "⚠ 改动此值会改变体系成分 → 触发体系重建（已有轨迹会被归档）。",
                      0.15, "float", unit="mol/L", vmin=0.0, vmax=1.0, step=0.05,
                      recommended="0.15（本项目已确认）"),
                Field("ion.cation", "阳离子类型",
                      "用什么阳离子补足浓度，Na+ 是最常规的选择。",
                      "带正电的离子种类，用于中和负电荷或补足盐浓度。",
                      "Na+（钠）是最通用的选择。K+（钾）更接近细胞内环境。",
                      "Na+", "select", options=["Na+", "K+", "MG2+", "CA2+"]),
                Field("ion.anion", "阴离子类型",
                      "用什么阴离子补足浓度，Cl- 是最常规的选择。",
                      "带负电的离子种类。",
                      "Cl-（氯）与 Na+ 搭配即为生理盐水。",
                      "Cl-", "select", options=["Cl-", "BR-", "IOD-"]),
                Field("ion.neutralize", "中和体系电荷",
                      "净电荷不为 0 时自动补反离子使体系电中性。",
                      "如果整体带净电荷，模拟会产生人为的静电假象，必须加反离子中和。",
                      "本体系净电荷 = 0，此项不会生效（这是符合客户方案的）。\n"
                      "注意：这与上面的「盐浓度 0.15」是两回事——中和是为了电中性，\n"
                      "盐浓度是为了离子强度。本项目只需要后者。\n"
                      "如果将来换成带电肽段，请保持开启。",
                      True, "check", advanced=True),
            ]),
          ])

# =====================================================================
# 第 3 步  能量最小化
# =====================================================================
P3 = Page("p3", "能量最小化", "3",
          "刚建好的结构里原子可能“挤在一起”，这一步先让它们松开，避免模拟一开始就崩掉。",
          [
            Group("最小化参数", "", [
                Field("em.integrator", "最小化算法",
                      "寻找最低能量构象的方法，方案指定最陡下降。",
                      "计算机逐步移动原子，让整个体系的势能降到最低。\n"
                      "最陡下降(steep)：每一步都朝“下坡”方向走，稳健但慢；\n"
                      "共轭梯度(cg)：利用历史信息加速，收敛快但容易卡在局部极小。",
                      "经验做法：先用最陡下降跑一段，再用共轭梯度精修。\n"
                      "本方案按客户要求只用最陡下降即可。",
                      "最陡下降 steep", "select",
                      options=["最陡下降 steep", "共轭梯度 cg"], recommended="steep（方案指定）"),
                Field("em.emtol", "收敛判据 emtol",
                      "当所有原子受到的最大力小于此值，就认为“松开了”并停止。",
                      "能量最小化的停止标准，单位是力（kJ/mol/nm）。",
                      "1000 kJ/mol/nm 是常用值，也是客户方案指定值。\n"
                      "调小（如 100）会让结构更“干净”，但要多花时间。",
                      1000.0, "float", unit="kJ/mol/nm", vmin=1.0, vmax=100000.0,
                      recommended="1000（方案值）"),
                Field("em.emstep", "初始步长 emstep",
                      "每次移动原子的初始幅度，一般不用改。",
                      "最小化算法每次迭代移动原子的步长上限。",
                      "保持 0.01 即可。调大容易让结构“崩掉”，调小则收敛变慢。",
                      0.01, "float", unit="nm", vmin=0.0001, vmax=0.1, step=0.001,
                      advanced=True),
                Field("em.nsteps", "最大步数",
                      "跑多少步还没收敛就强制停止，防止无限循环。",
                      "能量最小化的迭代次数上限。",
                      "50000 步对本体系绰绰有余（实测 801 步就收敛了）。",
                      50000, "int", unit="步", vmin=1, vmax=1000000, advanced=True),
            ]),
          ])

# =====================================================================
# 第 4 步  预平衡
# =====================================================================
P4 = Page("p4", "预平衡", "4",
          "让体系先“适应”目标温度和压强，结构稳定后再开始正式采样。",
          [
            Group("温度控制（NVT）", "只控温、不控压", [
                Field("eq.temperature", "温度",
                      "模拟温度，298.15 K = 25 ℃（室温），方案指定值。",
                      "分子模拟的目标温度，直接影响原子运动剧烈程度。",
                      "人体生理温度其实是 310.15 K（37 ℃）。客户方案写的是 298.15 K（25 ℃），\n"
                      "本工具默认跟随方案；若要贴近生理可改为 310.15。",
                      298.15, "float", unit="K", vmin=1.0, vmax=1000.0, step=0.01,
                      recommended="298.15（方案值）/ 310.15（生理温度 37℃）"),
                Field("eq.tcoupl", "控温器",
                      "把温度“拉回”目标值的方式，方案指定 V-rescale。",
                      "模拟过程中温度会随机涨落，控温器负责把它维持在目标值附近。\n"
                      "V-rescale：能正确重现正则系综且不扭曲动力学，现代标准；\n"
                      "Nosé-Hoover：同样严谨，但振荡周期长；\n"
                      "Berendsen：控温快但会抑制涨落，不适合用于产出数据。",
                      "用 V-rescale。这是客户方案指定值，也是目前最推荐的做法。",
                      "V-rescale", "select", options=["V-rescale", "Nose-Hoover", "Berendsen"],
                      recommended="V-rescale（方案指定）"),
                Field("eq.tau_t", "控温时间常数",
                      "温度调节的“力度”，越小控得越紧。",
                      "控温器与热浴的耦合强度时间常数。",
                      "0.1 ps 是通用推荐值。太小（<0.01）会产生人为的高频振荡；\n"
                      "太大（>1）则温度回复很慢。",
                      0.1, "float", unit="ps", vmin=0.001, vmax=5.0, step=0.05, advanced=True),
                Field("eq.nvt_time", "NVT 时长",
                      "只控温不控压的阶段长度，方案要求 500 ps。",
                      "在恒定体积、恒定温度下让体系先热平衡的时间。",
                      "一般 100–500 ps。客户方案要求总预平衡 500 ps，这里默认取一半。",
                      500.0, "float", unit="ps", vmin=1.0, vmax=10000.0,
                      recommended="500（方案值）"),
            ]),
            Group("压强控制（NPT）", "同时控温控压", [
                Field("eq.pcoupl", "平衡控压器",
                      "控制盒子体积以维持目标压强，小体系建议先用 C-rescale。",
                      "控压器通过缩放盒子体积来调节体系压强。\n"
                      "Parrinello-Rahman(P-R)：严谨、能重现正确的系综涨落，但小体系里容易剧烈震荡；\n"
                      "C-rescale：稳定、收敛快，适合平衡阶段；\n"
                      "Berendsen：最快但系综不正确，仅用于粗略平衡。",
                      "⚠ 客户方案写的是 Parrinello-Rahman。但对约 2 万原子的小体系，\n"
                      "P-R 在平衡初期容易把盒子“甩飞”，导致模拟崩溃。\n"
                      "推荐平衡阶段用 C-rescale 稳住，进入生产模拟再切回 P-R（既稳又符合方案）。",
                      "C-rescale", "select", options=["C-rescale", "Parrinello-Rahman", "Berendsen"],
                      recommended="C-rescale（平衡阶段更稳）"),
                Field("eq.ref_p", "平衡压强",
                      "预平衡阶段的目标压强，通常取 1 bar。",
                      "1 bar ≈ 1 个标准大气压，即常压。",
                      "平衡阶段统一用 1 bar，把体系先稳到常压状态；\n"
                      "真正的“加压”实验放到生产模拟阶段去做。",
                      1.0, "float", unit="bar", vmin=0.001, vmax=100000.0, step=0.1,
                      recommended="1.0（常压）"),
                Field("eq.tau_p", "控压时间常数",
                      "盒子体积调节的“力度”。",
                      "控压器与压力浴的耦合时间常数。",
                      "常规 2–5 ps。太小会让盒子剧烈抖动。",
                      2.0, "float", unit="ps", vmin=0.1, vmax=20.0, step=0.5, advanced=True),
                Field("eq.compress", "压缩系数",
                      "描述体系可被压缩的程度，水的标准值是 4.5e-5。",
                      "控压器需要知道“要多用力才能压缩这个体系”，这个参数就是水的等温压缩系数。",
                      "对水溶液体系固定用 4.5e-5 /bar，不要改。",
                      4.5e-5, "float", unit="1/bar", advanced=True),
                Field("eq.npt_time", "NPT 时长",
                      "同时控温控压的阶段长度，方案要求 500 ps。",
                      "让体系在目标温度、目标压强下达到正确密度的时间。",
                      "一般 100–500 ps。判断标准：密度曲线走平即可。",
                      500.0, "float", unit="ps", vmin=1.0, vmax=10000.0,
                      recommended="500（方案值）"),
            ]),
            Group("公共积分参数", "所有阶段共用", [
                Field("common.dt", "积分步长 dt",
                      "每步模拟多长时间，2 fs 是配合“约束氢键”的标准值。",
                      "分子动力学把时间切成一小步一小步推进，每步的时长就是 dt。",
                      "⚠ 这是最“危险”的参数：调大能让模拟变快，但会算错（能量不守恒、体系爆炸）。\n"
                      "2 fs 是配合“约束含氢键”和普通氢原子的安全上限。\n"
                      "除非启用氢质量重分配(HMR)，否则不要改。已锁定以防误改。",
                      0.002, "float", unit="ps", locked=True,
                      recommended="0.002（方案值，不建议改）"),
                Field("common.constraints", "键长约束",
                      "把高频振动的键“锁死”，这样步长才能取到 2 fs。",
                      "含氢的化学键振动频率极高，必须用最短的步长才能描述；\n"
                      "用 LINCS 算法把这些键长固定住，就可以用 2 fs 的大步长。",
                      "选 h-bonds（只约束含氢键），与 2 fs 步长配套。\n"
                      "选 none 则必须把 dt 降到 0.5 fs，速度慢 4 倍。",
                      "h-bonds", "select", options=["h-bonds", "all-bonds", "none"],
                      recommended="h-bonds"),
                Field("common.coulombtype", "静电算法",
                      "处理长程静电的方法，方案指定 PME。",
                      "静电作用衰减很慢，不能简单截断，否则结果严重偏差。\n"
                      "PME（粒子网格 Ewald）把静电精确地分成短程+长程两部分计算。",
                      "保持 PME。这是分子模拟的行业标准，也是客户方案指定值。",
                      "PME", "select", options=["PME", "cutoff", "Ewald"], advanced=True),
                Field("common.rcoulomb", "静电截断",
                      "10 Å，方案指定值。",
                      "短程静电相互作用的计算半径。",
                      "与范德华截断保持一致取 1.0 nm。再大收益很小但明显变慢。",
                      1.0, "float", unit="nm", vmin=0.7, vmax=2.0, step=0.1, advanced=True),
                Field("common.rvdw", "范德华截断",
                      "10 Å，方案指定值。",
                      "范德华（色散）相互作用的计算半径。",
                      "常规取 1.0–1.2 nm。",
                      1.0, "float", unit="nm", vmin=0.7, vmax=2.0, step=0.1, advanced=True),
                Field("common.dispcorr", "色散校正",
                      "补偿截断造成的能量损失，方案指定 EnerPres。",
                      "因为范德华力被截断了，需要用理论公式补回被“切掉”的那部分能量和压强。",
                      "保持 EnerPres（同时校正能量和压强），是客户方案指定值。",
                      "EnerPres", "select", options=["EnerPres", "Ener", "no"], advanced=True),
                Field("common.nstlist", "邻接表更新间隔",
                      "每隔多少步重新搜索邻近原子。",
                      "为提高效率，程序会维护一个“附近有哪些原子”的列表。",
                      "20 步是通用值，无需修改。",
                      20, "int", unit="步", vmin=1, vmax=100, advanced=True),
                Field("common.pbc", "周期性边界",
                      "盒子在三个方向无限重复。",
                      "让盒子像“俄罗斯方块”一样在 x/y/z 三个方向无缝拼接，消除表面效应。",
                      "保持 xyz。溶剂化体系必须开启。",
                      "xyz", "select", options=["xyz", "xy", "no"], advanced=True),
            ]),
          ])

# =====================================================================
# 第 5 步  生产模拟
# =====================================================================
P5 = Page("p5", "生产模拟", "5",
          "正式采集数据。这里最关键的是——要跑几组压强、每组跑几条。",
          [
            Group("时长与采样", "", [
                Field("prod.time", "生产时长",
                      "已确认：100 ns。这是每组条件各自的时长，不是总和。",
                      "正式采集数据的模拟时长。分子模拟的“采样量”就是靠时长累积的。",
                      "⚠ 100 ns 是“每组条件各跑 100 ns”。本项目 2 条件 × 2 重复 = 4 条，\n"
                      "总模拟量 = 400 ns，按本机实测算力（约 58.8 ns/天）≈ 6.8 天。\n"
                      "时长越短结论越不稳；对无序肽段，100 ns 仍属偏短，\n"
                      "后续可用同一配置延长（本脚本支持续跑，不会从头重算）。",
                      100.0, "float", unit="ns", vmin=0.1, vmax=10000.0,
                      recommended="100（本项目已确认）"),
                Field("prod.nstxout", "轨迹保存间隔",
                      "每隔多久存一帧结构，方案值 5 ps。",
                      "轨迹文件(.xtc)的采样频率。模拟是每 2 fs 算一步，但不会每步都存。",
                      "5 ps 对应 100 ns 共 20,000 帧，约 1.5–2 GB。\n"
                      "存太密（如 0.1 ps）会产出几十 GB，硬盘吃不消；\n"
                      "存太疏（如 100 ps）会丢失快速运动的细节。",
                      5.0, "float", unit="ps", vmin=0.1, vmax=1000.0,
                      recommended="5（方案值）"),
                Field("prod.pcoupl", "生产控压器",
                      "生产阶段用的控压方式，方案指定 Parrinello-Rahman。",
                      "生产阶段维持目标压强的方法。",
                      "生产阶段建议用 Parrinello-Rahman——它给出正确的系综涨落，\n"
                      "是客户方案指定值，也是发表数据的标准选择。",
                      "Parrinello-Rahman", "select",
                      options=["Parrinello-Rahman", "C-rescale", "Berendsen"],
                      recommended="Parrinello-Rahman（方案指定）"),
                Field("prod.tau_p", "生产控压时间常数",
                      "生产阶段建议放大到 5 ps，避免压强剧烈震荡。",
                      "生产阶段控压器的时间常数。",
                      "比平衡阶段（2 ps）更大一些更稳，5 ps 是常规推荐。",
                      5.0, "float", unit="ps", vmin=0.5, vmax=20.0, step=0.5,
                      recommended="5.0"),
                Field("prod.nstenergy", "能量保存间隔",
                      "能量数据(.edr)的采样频率。",
                      "温度、压强、能量等标量数据的保存间隔。",
                      "与轨迹保存间隔保持一致即可（5 ps）。",
                      5.0, "float", unit="ps", vmin=0.1, vmax=1000.0, advanced=True),
                Field("prod.nstlog", "日志输出间隔",
                      "运行日志的刷新频率，影响你多快能在界面上看到新进度。",
                      "GROMACS 向 .log 文件写进度信息的频率。",
                      "默认 25000 步（=50 ps）。调小（如 2500 步 = 5 ps）能让界面进度刷新更快。",
                      25000, "int", unit="步", vmin=100, vmax=1000000, advanced=True),
            ]),
            Group("重复与并行", "影响结论可信度与总工期", [
                Field("run.label", "实验批次标签",
                      "给这一批实验起个名字，便于在结果页切换历史批次。",
                      "批次 = 一次完整的参数+轨迹+分析+报告。每批独立存到 runs/<编号>/，不覆盖旧数据。",
                      "留空则自动用“日期_时间”。例如：20261026_压力扫描。\n"
                      "同一批次内重复运行会续跑；要换参数重跑，请先点结果页「新建批次」。",
                      "", "text"),
                Field("run.replicas", "重复次数",
                      "同一条件用不同随机种子重复跑几条，建议 3。",
                      "分子模拟是随机的：原子初始速度随机分配，所以同样的体系跑两次结果也不会完全相同。\n"
                      "只跑 1 条时，“两组有差别”可能只是随机涨落，无法证明是压强导致的。",
                      "⚠ 本项目尤其重要：ITIM-2 是无序区（AlphaFold 置信度仅 36），\n"
                      "涨落本来就大。建议至少 3 条重复，报告“均值 ± 标准差”。\n"
                      "若时间紧张，可先跑 1 条拿交付物，再补重复。",
                      3, "int", unit="条", vmin=1, vmax=20, recommended="3（可发表标准）"),
                Field("run.seed_mode", "种子分配方式",
                      "决定各条重复的初始速度种子怎么取。",
                      "随机数种子决定“初始速度”这一随机过程的结果。",
                      "自动：第 N 条重复用 run.seed + (N-1)，保证各条彼此独立；\n"
                      "手动：所有重复都用 run.seed —— 只用于复现某一条特定轨迹，\n"
                      "此时重复之间会完全相同，没有统计意义（校验会给警告）。",
                      "自动（按重复编号递增）", "select",
                      options=["自动（按重复编号递增）", "手动指定"], advanced=True),
                Field("run.seed", "基准种子",
                      "随机数种子的基准值，改它等于换一套全新的随机初速度。",
                      "生成初始速度用的随机数种子基准。",
                      "固定住它，任何时候重跑都能得到同一条轨迹（可复现）。\n"
                      "想换一批独立样本时改这个数即可。",
                      42, "int", unit="", vmin=0, vmax=1000000, advanced=True,
                      recommended="保持 42；只有想复现时才改"),
                Field("run.nthreads", "每条轨迹线程数",
                      "本机共 8 核，给得越多单条越快，但同时能跑的就少。",
                      "GROMACS 用多少个 CPU 核心来算这一条轨迹。",
                      "单条 100 ns 在 4 核下约 2 天。经验上 2 条 × 4 核 的总产出\n"
                      "高于 1 条 × 8 核，因为并行效率随核数增加而下降（本机实测 58.8 ns/天）。",
                      4, "int", unit="核", vmin=1, vmax=8, recommended="4"),
                Field("run.parallel", "同时运行条数",
                      "并行跑几条，2 条 × 4 核 的总产出比 1 条 × 8 核 更高。",
                      "同时启动多少条轨迹。总数 = 条件数 × 重复次数。",
                      "建议设为“核心总数 ÷ 每条线程数”。本机 8 核、每条 4 线程 → 设为 2。\n"
                      "设为 1 会浪费一半算力。",
                      2, "int", unit="条", vmin=1, vmax=8, recommended="2"),
            ]),
            Group("运行环境（跨平台）",
                  "macOS 与 Windows/WSL2 共用同一套参数；下面几项 留空 / 0 = 按平台自动", [
                Field("runtime.device", "计算设备",
                      "自动＝有 GPU 就用；也可强制只用 CPU 或强制必须用 GPU。",
                      "决定 mdrun 要不要把非键相互作用、PME、键合项和积分都卸载到 GPU。\n"
                      "「自动」会先探测本机 gmx 是否编译了 CUDA、以及 nvidia-smi 能否看到显卡。",
                      "Mac（无 NVIDIA 卡）只能纯 CPU；Windows 那台 RTX A2000 会自动走 GPU。\n"
                      "选「强制 GPU」时会先做探测，探测不过就直接报错，不会静默退回 CPU——\n"
                      "免得你以为在用显卡、其实一直在用 CPU 慢慢磨。",
                      "自动（有 GPU 就用）", "select",
                      options=["自动（有 GPU 就用）", "强制 CPU（不用 GPU）", "强制 GPU（没有就报错）"],
                      recommended="自动（有 GPU 就用）"),
                Field("runtime.gpu_id", "GPU 编号",
                      "多卡机器上指定用第几块卡；单卡保持 0。",
                      "传给 mdrun 的 -gpu_id。",
                      "本项目是单卡（RTX A2000），保持 0。",
                      0, "int", unit="", vmin=0, vmax=15, advanced=True),
                Field("runtime.ntomp", "每条轨迹线程数（覆盖）",
                      "0＝自动；填了就覆盖第 5 页「每条轨迹线程数」。",
                      "传给 mdrun 的 -ntomp，即每条轨迹用多少个 CPU 核心。",
                      "一般不用填。GPU 模式下 CPU 只负责键合项与通信，给满物理核最稳；\n"
                      "把这里留 0 交给自动选择即可。",
                      0, "int", unit="核", vmin=0, vmax=128, advanced=True),
                Field("runtime.parallel", "同时运行条数（覆盖）",
                      "0＝自动；填了就覆盖第 5 页「同时运行条数」。",
                      "同时跑几条轨迹。一块 GPU 只能喂饱一条轨迹，所以有 GPU 时自动值是 1。",
                      "留着 0 让程序按平台决定：Mac 走 2 条 × 4 线程，Windows（单卡 GPU）走 1 条独占。",
                      0, "int", unit="条", vmin=0, vmax=32, advanced=True),
                Field("runtime.gmx_path", "gmx 路径（覆盖）",
                      "留空＝自动定位项目环境里的 gmx；自编译或装在别处时才填。",
                      "gmx 可执行文件的绝对路径。",
                      "默认留空：程序会在 01_setup/envs/md/bin.<SIMD>/gmx 里找架构正确的那一份。\n"
                      "只有你把 GROMACS 装到了别的位置，才需要在这里指定。",
                      "", "text", advanced=True),
                Field("runtime.mdrun_flags", "mdrun 额外参数",
                      "留空＝按上面「计算设备」自动生成；填了就完全用它。",
                      "直接追加到 mdrun 命令行的参数串（空格分隔）。",
                      "默认留空最省心。例如 GPU 全卸载会自动生成：\n"
                      "-nb gpu -pme gpu -pmefft gpu -bonded gpu -update gpu -gpu_id 0",
                      "", "text", advanced=True),
            ]),
          ])

# =====================================================================
# 第 6 步  分析与出图
# =====================================================================
P6 = Page("p6", "分析与出图", "6",
          "从轨迹里算出交付物要求的所有数值：结构稳定性、位点暴露度、原子间距离、二级结构占比。",
          [
            Group("CD 实验数据（可选）", "只登记实验口径，不把 CD% 与 DSSP% 相减", [
                Field("cd.enabled", "导入 CD 数据",
                      "有原始 CD 谱与拟合口径时开启；没有就保持关闭。",
                      "CD 是整个样品的光学信号，DSSP 是逐帧逐残基的氢键结构分类；两者不是同一把尺子。"
                      "系统会把 CD 的拟合方法、参考集、浓度、缓冲液、温度、光程和聚集状态写入报告，"
                      "但不会做“CD 百分比 − DSSP 百分比”的减法。",
                      "开启后请同时提供 CD 谱 CSV（两列：波长、信号）和元数据 JSON/CSV。"
                      "缺少的元数据会明确标成“未提供”，不会填猜测值。",
                      False, "check"),
                Field("cd.spectrum_path", "CD 原始谱",
                      "两列 CSV：波长(nm) / 信号(mdeg 或 Δε)。",
                      "原始谱用于核验峰位、波长范围和数据点数量，也用于报告做形状/区间对照。",
                      "支持带表头或无表头的两列 CSV；数据点少于 3 个会报错。",
                      "", "path", path_mode="file", advanced=True),
                Field("cd.metadata_path", "CD 元数据",
                      "JSON 或 key,value CSV；记录拟合方法、参考集、浓度、缓冲液、温度、光程、聚集状态。",
                      "这些信息决定 CD 的 β 百分比能否被合理解释。只保存用户给出的结果，系统不自行反卷积。",
                      "推荐用 `python tools/cd_experiment.py --root <项目> --write-template <文件>` 生成模板。",
                      "", "path", path_mode="file", advanced=True),
                Field("cd.notes", "CD 备注",
                      "记录样品批次、是否离心/过滤、是否观察到聚集等。",
                      "自由文本，会原样进入 CD 口径表。",
                      "例如：同一批样品在 215 nm 出现明显散射；或“未做浓度复核”。",
                      "", "text", advanced=True),
            ]),
            Group("分析设置", "", [
                Field("ana.discard_ns", "丢弃平衡段",
                      "轨迹开头一般还没稳定，把这部分排除在统计之外。",
                      "模拟刚开始时体系还在适应，前一段数据不代表平衡态，统计时应剔除。",
                      "常规丢弃 5–10 ns。判断标准：看 RMSD 曲线何时走平。",
                      5.0, "float", unit="ns", vmin=0.0, vmax=1000.0, recommended="5–10"),
                Field("ana.stride", "抽帧步长",
                      "每隔多少帧取一帧来算，越大越快。",
                      "分析时不必用全部帧（可能有上万帧），隔几帧取一帧即可。",
                      "取 10 意味着用 1/10 的帧，速度快 10 倍而统计精度几乎不变。",
                      10, "int", unit="帧", vmin=1, vmax=1000, recommended="10"),
                Field("ana.ss_method", "二级结构算法",
                      "判断每个残基属于哪种二级结构，务必用 DSSP 八类原始分类。",
                      "把每一帧里每个残基归类为 α-螺旋、β-折叠、转角、卷曲等。\n"
                      "DSSP 是基于主链氢键几何的经典算法，是文献公认标准。",
                      "⚠ 必须用八类原始分类（H G I E B T S C）。\n"
                      "原服务商报告把 DSSP 的 “Bend(弯曲)“ 当成了 ”β-折叠(E)”，\n"
                      "导致“β-折叠增加 10.7%”这个核心结论其实是错的。本工具不会犯这个错。",
                      "DSSP 八类（H G I E B T S C）", "select",
                      options=["DSSP 八类（H G I E B T S C）", "简化三类（螺旋/折叠/卷曲）"],
                      recommended="DSSP 八类"),
                Field("ana.items", "分析项目",
                      "要计算哪些指标，可多选。",
                      "每一类指标对应客户交付物的不同条目。",
                      "RMSD=整体结构是否稳定（交付物④）\n"
                      "RMSF=每个残基的柔性大小（交付物④）\n"
                      "SASA=酪氨酸暴露程度，核心指标（交付物②③）\n"
                      "原子距离=特定位点间距离（交付物③⑤）\n"
                      "二级结构=各结构类型占比（交付物⑥）",
                      ["RMSD", "RMSF", "SASA", "回转半径", "原子距离", "二级结构"],
                      "multi",
                      options=["RMSD", "RMSF", "SASA", "回转半径", "原子距离", "二级结构"]),
            ]),
            Group("结构解读（v1.1 新增）", "缺数据时报告显示“未计算”，不会崩溃", [
                Field("ana.hbond", "氢键分析",
                      "主链-主链、侧链-侧链、肽-水氢键。",
                      "按距离 ≤3.5 Å、角度 ≥120° 判定氢键；输出每帧数量、每残基占有率与关键氢键寿命。",
                      "肽-水氢键需要含水的原始轨迹，速度较慢；可在高级里关掉。", True, "check"),
                Field("ana.saltbridge", "盐桥分析",
                      "Arg/Lys 正电基团与 Asp/Glu 负电基团距离 ≤4.0 Å。",
                      "输出每帧数量、残基对占有率与 Top 盐桥表。",
                      "对 ITIM-2 这种带电多的肽段很有信息量。", True, "check"),
                Field("ana.cluster", "结构叠合与聚类",
                      "Cα RMSD 矩阵、每残基平均位移、GROMOS 聚类（cutoff 0.15 nm）。",
                      "聚类代表结构会导出 PDB，可直接用 PyMOL 打开。",
                      "聚类是贪心 GROMOS 近似实现，结果稳定可复算。", True, "check"),
                Field("ana.electrostatics", "表面静电（轻量近似）",
                      "形式电荷 + Debye-Hückel 屏蔽电势（0.15 M，κ≈1.26 nm⁻¹），映射到 SASA。",
                      "全体帧快速计算，输出每残基平均电势与 PyMOL 着色脚本。",
                      "这是近似值，用于看趋势；严格值请用 APBS 代表帧。", True, "check"),
                Field("ana.apbs_frames", "APBS 代表帧数",
                      "每个条件取首帧、末帧、最大簇 medoid 做严格静电计算。",
                      "需要 pdb2pqr + apbs；Mac 上不可用时自动降级并明确标注“APBS 未运行”。",
                      "默认 3 帧。设为 0 表示不做 APBS。", 3, "int", unit="帧", vmin=0, vmax=10),
            ]),
            Group("出图设置", "", [
                Field("fig.tool", "出图工具",
                      "生成“高亮 Y702 + 虚线标注距离”的对照图。",
                      "把分析结果画成结构示意图的工具。",
                      "PyMOL 与原报告图 2/图 3 的风格一致，推荐使用，"
                      "也是目前唯一接入了自动流程的选项。"
                      "选 VMD 只会提示未接入并跳过；选「不出图」则完全不跑这一步。",
                      "PyMOL", "select", options=["PyMOL", "VMD", "不出图"]),
                Field("fig.dpi", "图片分辨率",
                      "投稿一般要求 300 dpi 以上。",
                      "输出图片的像素密度。",
                      "屏幕展示 150 够用；论文插图建议 300；印刷 600。",
                      300, "int", unit="dpi", vmin=72, vmax=1200, recommended="300"),
            ]),
          ])

ALL_PAGES = [P1, P2, P3, P4, P5, P6]


# ---------------------------------------------------------------------
# 可增删表格：压强条件
# ---------------------------------------------------------------------
PRESSURE_PRESETS = [
    {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 100.0,
     "note": "对照组，所有比较的基准"},
    {"kind": "hydrostatic", "tag": "低压_复刻", "ref_p": 0.20265, "duration_ns": 100.0,
     "note": "严格按确认单字面值（0.2 atm）。预期与常压无差异，用于验证原报告"},
    {"kind": "hydrostatic", "tag": "低压_复刻2", "ref_p": 0.506625, "duration_ns": 100.0,
     "note": "严格按确认单字面值（0.5 atm）"},
    {"kind": "hydrostatic", "tag": "高压_有效", "ref_p": 1500.0, "duration_ns": 100.0,
     "note": "物理上真正能观察到构象响应的加压（≈1480 atm）"},
]
PRESSURE_COLUMNS = [
    ("kind", "类型", "choice", 138),
    ("tag", "标签", "text", 92),
    ("ref_p", "静水压(bar)", "float", 92),
    ("p_xy", "xy压强(bar)", "float", 88),
    ("p_z", "z压强(bar)", "float", 86),
    ("force_pN", "力(pN)", "float", 72),
    ("geometry", "几何", "choice", 96),
    ("axis", "轴向", "choice", 64),
    ("duration_ns", "时长(ns)", "float", 78),
    ("note", "说明", "text", 170),
]
CONDITION_CHOICES = {
    "kind": ["hydrostatic", "semiisotropic", "constant_force"],
    "geometry": ["axial", "lab-axis"],
    "axis": ["z", "x", "y"],
}
CONDITION_KIND_HELP = [
    {
        "kind": "hydrostatic",
        "name": "静水压",
        "analogy": "像把样品放进高压水舱：x / y / z 三个方向同时、均匀受压。",
        "fields": "静水压(bar)、时长(ns)",
        "use": "复刻常压基准，或检查明显加压后是否出现构象变化。",
        "caution": "1.0 与 1.16 bar 的差别远小于热噪声，通常只能当阴性对照，"
                   "不要强行解释 100 ns 内的微小差异。",
    },
    {
        "kind": "semiisotropic",
        "name": "单轴应力",
        "analogy": "像从上下压一块海绵，同时单独控制侧面压力；方向固定在实验室坐标轴。",
        "fields": "xy压强(bar)、z压强(bar)、时长(ns)",
        "use": "研究固定实验室方向上的压缩或方向性应力。",
        "caution": "结果可能受肽段相对实验室轴的取向影响，不能当成各向同性的“普通加压”。",
    },
    {
        "kind": "constant_force",
        "name": "恒力拉伸",
        "analogy": "像拉住肽段两端向外拽，是机械拉伸 / 解折叠实验，不是静水压。",
        "fields": "力(pN)、几何、轴向、时长(ns)",
        "use": "做力扫描，观察多大拉力会使肽段伸长或解折叠，并可进一步做 Bell / DHS 外推。",
        "caution": "200–1200 pN 是加速实验，不等于生理压力；同一力档应做多次独立重复。",
    },
]
DEFAULT_PRESSURE_ROWS = [dict(r) for r in PRESSURE_PRESETS]

# ---------------------------------------------------------------------
# 可增删表格：关注的原子对距离
# ---------------------------------------------------------------------
DIST_COLUMNS = [
    ("name", "名称", "text", 130),
    ("res1", "残基A", "int", 80),
    ("atom1", "原子A", "text", 80),
    ("res2", "残基B", "int", 80),
    ("atom2", "原子B", "text", 80),
]
DEFAULT_DIST_ROWS = [
    {"name": "Y702-K707", "res1": 702, "atom1": "OH",  "res2": 707, "atom2": "NZ"},
    {"name": "Y702-D709", "res1": 702, "atom1": "OH",  "res2": 709, "atom2": "CG"},
    {"name": "S703-K707", "res1": 703, "atom1": "OG",  "res2": 707, "atom2": "NZ"},
    {"name": "E704-K707", "res1": 704, "atom1": "CD",  "res2": 707, "atom2": "NZ"},
    {"name": "T700-R706", "res1": 700, "atom1": "OG1", "res2": 706, "atom2": "CZ"},
    {"name": "V701-R706", "res1": 701, "atom1": "CA",  "res2": 706, "atom2": "CA"},
]

# ---------------------------------------------------------------------
# 预设模板
# ---------------------------------------------------------------------
PRESETS = {
    "本项目（已确认）": {
        "desc": "按客户口径：常压 1.0 bar + 加压 1.16 bar，各 2 条重复，100 ns；0.15 mol/L NaCl",
        "overrides": {
            "ff.forcefield": "amber14sb", "ff.water": "TIP3P",
            "ff.termini": "带电端基 NH3+ / COO-", "ff.ignh": True,
            "box.type": "立方体 cubic", "box.distance": 1.0, "box.center": True,
            "ion.conc": 0.15, "ion.cation": "Na+", "ion.anion": "Cl-",
            "ion.neutralize": True,
            "eq.temperature": 298.15, "eq.tcoupl": "V-rescale",
            "eq.nvt_time": 500.0, "eq.pcoupl": "C-rescale", "eq.ref_p": 1.0,
            "eq.npt_time": 500.0,
            "prod.time": 100.0, "prod.nstxout": 5.0,
            "prod.pcoupl": "Parrinello-Rahman",
            "run.replicas": 2, "run.parallel": 2, "run.nthreads": 4,
            "run.seed_mode": "自动（按重复编号递增）", "run.seed": 42,
            "ana.discard_ns": 5.0, "ana.stride": 10,
            "ana.ss_method": "DSSP 八类（H G I E B T S C）",
            "fig.tool": "PyMOL", "fig.dpi": 300,
        },
        "pressure_rows": [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 100.0,
             "note": "对照组"},
            {"kind": "hydrostatic", "tag": "加压", "ref_p": 1.16, "duration_ns": 100.0,
             "note": "确认单的加压条件（阴性对照：合力仅 0.01–0.03 pN）"},
        ],
        "dist_rows": list(DEFAULT_DIST_ROWS),
    },
    "快速测试": {
        "desc": "1 ns 短跑 + 单条件单重复（NVT/NPT 各 50 ps）。用于开跑前确认"
                "整条链路（建模→EM→NVT→NPT→生产→分析）没有报错；"
                "实测约 40–75 分钟（机器越忙越久），不是 10 分钟",
        "overrides": {
            "prod.time": 1.0, "prod.nstxout": 1.0,
            "eq.nvt_time": 50.0, "eq.npt_time": 50.0,
            "run.replicas": 1, "run.parallel": 1, "run.nthreads": 8,
            "ana.discard_ns": 0.1, "ana.stride": 5,
        },
        "pressure_rows": [{"kind": "hydrostatic", "tag": "测试", "ref_p": 1.0,
                            "duration_ns": 1.0, "note": "仅验证流程"}],
    },
    "高压加固对照": {
        "desc": "在已确认参数上再加一条 3000 bar 真加压条件，用于观察构象是否响应",
        "overrides": {
            "prod.time": 100.0, "run.replicas": 3, "run.parallel": 2,
            "run.nthreads": 4, "ana.discard_ns": 5.0,
        },
        "pressure_rows": [
            {"kind": "hydrostatic", "tag": "常压", "ref_p": 1.0, "duration_ns": 100.0,
             "note": "对照组"},
            {"kind": "hydrostatic", "tag": "加压", "ref_p": 1.16, "duration_ns": 100.0,
             "note": "确认单的加压条件"},
            {"kind": "hydrostatic", "tag": "高压_真加压", "ref_p": 3000.0,
             "duration_ns": 100.0, "note": "物理上真正能压缩构象的量级"},
        ],
    },
    "力扫描试点（3 档）": {
        "desc": "0 pN 对照 + 200/600/1200 pN × 2 重复 × 50 ns（共 400 ns）。"
                "机械拉伸实验，不是垂直生理压力；先看 go/no-go 再决定是否扩到 6 档",
        "overrides": {
            "prod.time": 50.0, "prod.nstxout": 5.0,
            "run.replicas": 2, "run.parallel": 1, "run.nthreads": 6,
            "ana.discard_ns": 5.0, "ana.stride": 10,
        },
        "pressure_rows": [
            {"kind": "constant_force", "tag": "0pN对照", "force_pN": 0.0,
             "geometry": "axial", "duration_ns": 50.0, "note": "0 pN 对照"},
            {"kind": "constant_force", "tag": "200pN", "force_pN": 200.0,
             "geometry": "axial", "duration_ns": 50.0, "note": "机械拉伸试点"},
            {"kind": "constant_force", "tag": "600pN", "force_pN": 600.0,
             "geometry": "axial", "duration_ns": 50.0, "note": "机械拉伸试点"},
            {"kind": "constant_force", "tag": "1200pN", "force_pN": 1200.0,
             "geometry": "axial", "duration_ns": 50.0, "note": "机械拉伸试点"},
        ],
        "dist_rows": list(DEFAULT_DIST_ROWS),
    },
    "力扫描正式（3 档 × 10 重复）": {
        "desc": "0 pN 对照 + 200/600/1200 pN × 10 条独立重复 × 50 ns（共 2 µs）。"
                "只用于有足够事件后估计速率与不确定度；200–1200 pN 是机械加速实验，"
                "不是生理压力，也不能直接解释 CD 的真实 β 含量",
        "overrides": {
            "prod.time": 50.0, "prod.nstxout": 5.0,
            "run.replicas": 10, "run.parallel": 2, "run.nthreads": 6,
            "ana.discard_ns": 5.0, "ana.stride": 10,
        },
        "pressure_rows": [
            {"kind": "constant_force", "tag": "0pN对照", "force_pN": 0.0,
             "geometry": "axial", "duration_ns": 50.0, "note": "0 pN 对照"},
            {"kind": "constant_force", "tag": "200pN", "force_pN": 200.0,
             "geometry": "axial", "duration_ns": 50.0,
             "note": "机械拉伸正式重复；事件不足仍只报速率上限"},
            {"kind": "constant_force", "tag": "600pN", "force_pN": 600.0,
             "geometry": "axial", "duration_ns": 50.0,
             "note": "机械拉伸正式重复；事件不足仍只报速率上限"},
            {"kind": "constant_force", "tag": "1200pN", "force_pN": 1200.0,
             "geometry": "axial", "duration_ns": 50.0,
             "note": "机械拉伸正式重复；事件不足仍只报速率上限"},
        ],
        "dist_rows": list(DEFAULT_DIST_ROWS),
    },
}


def default_config() -> dict:
    cfg = {}
    for pg in ALL_PAGES:
        for g in pg.groups:
            for f in g.fields:
                cfg[f.key] = f.default
    cfg["pressure_conditions"] = DEFAULT_PRESSURE_ROWS
    cfg["dist_pairs"] = DEFAULT_DIST_ROWS
    return cfg


def all_fields():
    for pg in ALL_PAGES:
        for g in pg.groups:
            for f in g.fields:
                yield f
