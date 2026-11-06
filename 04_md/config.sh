#!/usr/bin/env bash
# ============================================================
# 本文件由 tools/mdconfig.py 从 config.yaml 自动渲染，请勿手工修改。
# 界面里改完参数后点「开始运行」会重写本文件。
#
# ⚠ 本文件是【参数快照】，不是执行入口。真正被读取的是：
#     run_meta.json   -> 调度（tools/mdruns.py：重复数/并发/线程/种子/压强条件/运行环境）
#     mdp/*.mdp       -> GROMACS（能量最小化、平衡、生产；含全部模拟参数）
#     analysis.json   -> 分析出图（tools/mdanalysis.py / gui.engine）
#   本文件里只有下面标了【生效】的变量会被脚本读取；
#   其余变量仅供人工查看，**改了不会改变模拟结果**。要改参数请在界面里改。
# 生成时间: 2026-11-06 23:00:41
# ============================================================

# ---- 体系/EM 指纹（快照；判断重建用的是 run_meta.json 里的同名键）----
SYSTEM_SIG=b1f5a0c223674ecf
EM_SIG=2272a5f47bc42710

# ---- 【生效】源配置（build_system.sh / make_figures.sh 读它）----
CONFIG_YAML='/Users/dafei/ITIM2_MD/08_gui/config.yaml'

# ---- 项目 / 序列（快照）----
SEQ='TVYSEIRKVDP'
FIRST_RESID=700
RESUME=1

# ---- 力场 / 水模型（快照）----
FF='amber14sb'
WATER='tip3p'
TERMINI='charged'
IGNH=1

# ---- 盒子（快照）----
BOX_TYPE='cubic'
BOX_DIST=1.0
BOX_CENTER=1

# ---- 离子（快照）----
ION_CONC=0.15
ION_PNAME='NA'
ION_NNAME='CL'
ION_NEUTRALIZE=1

# ---- 多拷贝体系（真正生效的是 run_meta.json 的 system 段）----

# ---- 能量最小化（快照；EM 参数在 mdp/em.mdp 里）----
EM_INTEGRATOR='steep'
EM_TOL=1000.0

# ---- 预平衡 / 生产（快照；真正生效的是 mdp/*.mdp）----
EQ_TEMPERATURE=298.15   # 【生效】tools/qc_balance.py 读它
EQ_REF_P=1.0          # 【生效】tools/qc_balance.py 读它
NVT_PS=50.0
NPT_PS=50.0
DT_PS=0.002

# ---- 随机种子（快照；调度读 run_meta.json）----
SEED_BASE=42
MANUAL_SEED=0

# ---- 压强条件: "标签:ref_p(bar)"（快照；调度读 run_meta.json）----
CONDITIONS=(
  "p1:1.0#hydrostatic"
)

N_REPLICAS=1                 # 每个压强条件跑几条（不同随机种子）
PARALLEL=1                   # 同时跑几条
NTOMP=8                      # 每条占用几个线程

# ---- 生产模拟（快照；真正生效的是 mdp/prod_template.mdp）----
PROD_NS=1.4000000000000004

# ---- 分析与出图（ANA_* 是快照；FIG_*【生效】）----
ANA_DISCARD_NS=0.1
ANA_STRIDE=5
FIG_TOOL='PyMOL'          # 【生效】make_figures.sh 读它
FIG_DPI=300                # 【生效】make_figures.sh 读它

# ---- 运行环境（快照；真正生效的是 run_meta.json 的 runtime 段）----
# 真正的调度由 tools/mdruns.py 负责，它读 04_md/run_meta.json。
RUNTIME_DEVICE='自动（有 GPU 就用）'
RUNTIME_GPU_ID=0
RUNTIME_NTOMP=0
RUNTIME_PARALLEL=0
RUNTIME_GMX_PATH=''
