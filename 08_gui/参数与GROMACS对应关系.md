# 界面参数 ≠ 全部都是 GROMACS 参数

> 结论：54 个参数里，**只有 28 个直接对应 GROMACS**（21 个写进 `.mdp`，7 个作为 `gmx` 命令参数）。
> 其余 26 个是本工具的流程编排、第三方分析工具的参数，或由其它量派生出来的只读值。
> 核查日期：2026-10-10。
> 项目里有**两条独立的执行路径**，第 3 节把两条路径的核对结果分开列出。

---

## 1. 五个类别

| 类别 | 数量 | 含义 | 改动后生效位置 |
|---|---:|---|---|
| **A. GROMACS mdp 参数** | 21 | 直接写进 `em/nvt/npt/prod.mdp` | 下次 `grompp` 生成的 `.tpr` |
| **B. GROMACS 命令行输入** | 7 | 作为 `gmx` 子命令的选项传入 | 对应那一步 `gmx` 调用 |
| **C. 流程编排参数** | 6 | 本工具自己的，GROMACS 不认识 | 引擎的调度逻辑 |
| **D. 分析/出图工具的参数** | 8 | 传给 DSSP / PyMOL / MDAnalysis | 分析、出图环节 |
| **E. 派生值** | 2 | 由其它参数算出来，不可编辑 | 界面显示 |

---

## 2. 逐条对照

### A. 直接写进 mdp 的 GROMACS 参数（21 个）

| 界面名称 | 参数键 | mdp 关键字 |
|---|---|---|
| 最小化算法 | `em.integrator` | `integrator` |
| 收敛判据 | `em.emtol` | `emtol` |
| 初始步长 | `em.emstep` | `emstep` |
| 最大步数 | `em.nsteps` | `nsteps`（EM） |
| 温度 | `eq.temperature` | `ref_t`、`gen_temp` |
| 控温器 | `eq.tcoupl` | `tcoupl` |
| 控温时间常数 | `eq.tau_t` | `tau_t` |
| NVT 时长 | `eq.nvt_time` | `nsteps`（NVT） |
| 平衡控压器 | `eq.pcoupl` | `pcoupl`（NPT） |
| 平衡压强 | `eq.ref_p` | `ref_p`（NPT） |
| 控压时间常数 | `eq.tau_p` | `tau_p` |
| 压缩系数 | `eq.compress` | `compressibility` |
| NPT 时长 | `eq.npt_time` | `nsteps`（NPT） |
| 积分步长 | `common.dt` | `dt` |
| 键长约束 | `common.constraints` | `constraints` |
| 静电算法 | `common.coulombtype` | `coulombtype` |
| 静电截断 | `common.rcoulomb` | `rcoulomb` |
| 范德华截断 | `common.rvdw` | `rvdw` |
| 色散校正 | `common.dispcorr` | `DispCorr` |
| 邻接表更新间隔 | `common.nstlist` | `nstlist` |
| 周期性边界 | `common.pbc` | `pbc` |

另外这几个也是 mdp，但归在「生产模拟」页：`prod.time` → `nsteps`、`prod.pcoupl` → `pcoupl`、
`prod.tau_p` → `tau_p`、`prod.nstxout` → `nstxout-compressed`、`prod.nstenergy` → `nstenergy`、
`prod.nstlog` → `nstlog`，以及 `run.seed`/`run.seed_mode` → `gen_seed`。

### B. 作为 gmx 命令参数传入（7 个）

| 界面名称 | 参数键 | 命令行 | 所在步骤 |
|---|---|---|---|
| 蛋白力场 | `ff.forcefield` | `gmx pdb2gmx -ff` | 拓扑生成 |
| 水模型 | `ff.water` | `gmx pdb2gmx -water` | 拓扑生成 |
| 自动补氢 | `ff.ignh` | `gmx pdb2gmx -ignh` | 拓扑生成 |
| 盒子形状 | `box.type` | `gmx editconf -bt` | 加盒子 |
| 边界距离 | `box.distance` | `gmx editconf -d` | 加盒子 |
| 溶质居中 | `box.center` | `gmx editconf -c` / `-noc` | 加盒子 |
| 盐浓度 | `ion.conc` | `gmx genion -conc` | 加离子 |

同类的还有 `ion.cation` → `genion -pname`、`ion.anion` → `genion -nname`、
`ion.neutralize` → `genion -neutral`、`run.nthreads` → `mdrun -ntomp`。

### C. 本工具的流程编排参数（GROMACS 不认识，6 个以上）

| 界面名称 | 参数键 | 作用 |
|---|---|---|
| 项目名称 | `project.name` | 日志 / 结果 / 报告命名 |
| 工作目录 | `project.workdir` | 所有输入输出的根目录 |
| 断点续跑 | `project.resume` | 已完成的步骤是否跳过 |
| 重复次数 | `run.replicas` | 跑几条独立轨迹 |
| 同时运行条数 | `run.parallel` | 几条轨迹并发 |
| 每条轨迹线程数 | `run.nthreads` | 传给 `mdrun -ntomp`（半个 GROMACS 参数） |

`seq.sequence` / `seq.first_resid` 严格说也不属于 GROMACS——它们是用 PyMOL 建模时的输入，
建出来的 PDB 才交给 `pdb2gmx`。

### D. 第三方分析 / 出图工具的参数（8 个）

| 界面名称 | 参数键 | 归属工具 |
|---|---|---|
| 丢弃平衡段 | `ana.discard_ns` | MDAnalysis/mdtraj 抽帧 |
| 抽帧步长 | `ana.stride` | 同上 |
| 二级结构算法 | `ana.ss_method` | DSSP（`mdtraj.compute_dssp`） |
| 分析项目 | `ana.items` | mdtraj 的 RMSD/RMSF/SASA/Rg/距离/DSSP |
| 原子对距离表 | 固定表格 | mdtraj `compute_distances` |
| 出图工具 | `fig.tool` | PyMOL |
| 图片分辨率 | `fig.dpi` | PyMOL `cmd.png(dpi=…)` |

### E. 派生 / 只读（2 个）

| 界面名称 | 参数键 | 怎么来的 |
|---|---|---|
| 净电荷 | `seq.net_charge` | 由序列 + 端基设置算出，只用于判断要不要补反离子 |
| 起始残基编号 | `seq.first_resid` | 建模时给残基重新编号，不进 GROMACS |

### F. 运行环境（跨平台：macOS / WSL2）（6 个）

界面第 5 页最下方「运行环境（跨平台）」。**留空 / 0 = 按平台自动**，
这些参数不改变物理设定，只决定"用哪块硬件、几条并发、多少个线程"。

| 界面名称 | 参数键 | 落地位置 |
|---|---|---|
| 计算设备 | `runtime.device` | `tools/mdplatform/gmx.py` 的 `has_gpu()` / `mdrun_flags()`；写进 `run_meta.json` 的 `runtime` |
| GPU 编号 | `runtime.gpu_id` | `mdrun -gpu_id` |
| 每条轨迹线程数（覆盖） | `runtime.ntomp` | `mdrun -ntomp`（覆盖 `run.nthreads`） |
| 同时运行条数（覆盖） | `runtime.parallel` | `tools/mdruns.py` 的并发信号量（覆盖 `run.parallel`） |
| gmx 路径（覆盖） | `runtime.gmx_path` | `tools/mdplatform/gmx.py` 的 `gmx_bin()` |
| mdrun 额外参数 | `runtime.mdrun_flags` | 直接追加到 `mdrun` 命令行 |

有 GPU 时会自动加：`-nb gpu -pme gpu -pmefft gpu -bonded gpu -update gpu -gpu_id N`
（`nstlist` 必须 ≥ 20，本项目 mdp 里就是 20）。

---

## 3. 核查结果：参数有没有真的生效

项目里有**两条执行路径**，参数在这两条路径上的表现不一样，必须分开看：

| 路径 | 入口 | 谁在用 |
|---|---|---|
| **A. 界面路径** | `08_gui` → `tools/mdconfig.py` / `tools/mdanalysis.py` → `04_md/*.sh` + launchd | 图形界面点「开始运行」 |
| **B. 命令行路径** | `08_gui/run_engine.sh` → `gui/engine.py`（生产阶段转发给 `tools/mdruns.py`，与 A 路径同一套调度） | 不装界面、在终端或集群上直接跑 |

### 3.1 界面路径（A）：核对通过

逐项确认过这些参数在 A 路径上**确实生效**：

| 参数 | 落地位置 | 证据 |
|---|---|---|
| `em.integrator` | `tools/mdconfig.py` 的 `render_mdp()` | `04_md/mdp/em.mdp` 里 `integrator = <你的选择>` |
| `run.seed` / `run.seed_mode` | `tools/mdruns.py` 的 `ensure_equilibration()` | 按重复编号递增替换 `gen_seed`（写进 `04_md/rep<N>/nvt.mdp`） |
| `ana.ss_method` | `tools/mdanalysis.py` → `analyze.py --ss-method` | 八类/三类可切换 |
| `ana.items` | 同上 → `--items` | 多选生效 |
| 原子对距离表 | 同上 → `--pairs-json` | 6 对全部传入 |
| `run.parallel` | `04_md/launch.sh` | `while [ ${#pids[@]} -ge $PARALLEL ]`，真并发 |

### 3.2 命令行路径（B）：本次修复 8 处缺陷

`gui/engine.py` 是一条**独立实现**，之前有 8 个「界面能改、这条路径没接」的问题，本次全部修复并实测：

| # | 参数 | 原来的问题 | 修复与实测 |
|---|---|---|---|
| 1 | `em.integrator` | 硬编码 `integrator = steep` | 实测 `steep` / `cg` 均生效 |
| 2 | `run.seed_mode` / `run.seed` | 硬编码 `seed = 重复号×17+3` | 实测三条重复为 42 / 59 / 76 |
| 3 | `ana.ss_method` | 没传给 `analyze.py` | 已传 |
| 4 | `ana.items` | 没传给 `analyze.py` | 已传，多选生效 |
| 5 | 原子对距离表 | 没传 `--pairs-json` | 已传，6 对全部正确解析 |
| 6 | `fig.tool` / `fig.dpi` | 完全不产图 | 新增出图环节，dpi 300→600 实测生效 |
| 7 | `run.parallel` | 串行循环，只用于工期估算 | 实测 3 条重复 / 同时 2 条，CPU 占用符合预期 |
| 8 | **分析脚本路径** | 少一级 `..`，`analyze.py` 从来没被找到，分析被静默跳过 | 修正路径 |

另外修掉一个竞态：多条重复并行时会互相覆盖同一个 `nvt.mdp`（种子会串），
改为每条重复写自己目录下的 mdp。

### 3.3 出图环节（A 路径本次新接通）

核对发现 `FIG_TOOL` / `FIG_DPI` 虽然被渲染进 `04_md/config.sh`，
但**没有任何脚本使用它们**——也就是说界面上的「出图工具 / 图片分辨率」在 A 路径上也不生效。

已新增 `04_md/make_figures.sh`，并在 `launch.sh` 所有轨迹跑完后自动调用：
- 有生产轨迹 → 每条轨迹末帧出一张图
- 没有生产轨迹 → 用平衡末帧出一张
- 工具选 VMD → 明确提示未接入并跳过；选「不出图」→ 跳过

实测已从真实生产轨迹 `04_md/rep1/prod_p1.xtc` 生成 `06_figures/rep1_p1.png`。

### 3.4 两条路径共同的限制

**`ff.termini`（端基处理）**：核查确认这套 GROMACS 里**没有任何力场定义 `[ termini ]`**，
amber14sb 的端基由力场固定为带电端基（NH3⁺ / COO⁻），`pdb2gmx` 根本不会询问。
进一步核到：**17 个力场目录（amber 系、charmm27、oplsaa、gromos 系）一个都没有**，
所以「中性端基 / 封端」在当前环境下**任何力场都跑不通**。

处理方式：参数校验改为**运行时动态探测**力场目录里有没有 `[ termini ]`；探测不到就直接
报错拦下并说明真实原因（不再等到建体系阶段才崩，也不再给出"这是 AMBER 系力场"这种错判）。
ⓘ 说明同步改写。

> 逐项生效性核查（每个参数落到哪个变量、谁读它）见 **`08_gui/参数生效性核查报告.md`**，
> 可复跑脚本：`python tools/audit_params.py`。

## 4. 怎么自己核对

```bash
# 看某个参数最终变成了什么命令
cd 08_gui && ./run_engine.sh config.yaml --dry-run

# 看实际生成的 mdp
cat 04_md/rep1/mdp/nvt.mdp

# 看实际执行过的 gmx 命令（日志里带 $ 的行）
grep '^\$ ' logs/*.log
```

生成 mdp 的代码：
- **A 路径**（界面在用）：`tools/mdconfig.py` 的 `render_mdp()`，渲染进 `04_md/mdp/`
- **B 路径**（命令行）：`gui/engine.py` 的 `Pipeline.mdp()`

```bash
# A 路径：看界面参数渲染成了什么
cat 04_md/config.sh          # 所有参数
cat 04_md/mdp/em.mdp         # 渲染出的 mdp

# B 路径：看会执行哪些命令
cd 08_gui && ./run_engine.sh config.yaml --dry-run
```

---

*文档日期：2026-10-10*

---

## 6. v1.6 多拷贝（2026-11 补记）

| 界面名称 | 参数键 | 真实落点 |
|---|---|---|
| 肽链拷贝数 N | `system.copies` | `03_system/topol.top` 的 `[molecules] Protein_chain_A N` + `03_system/complex.gro`（原子顺序 = 单体 × N） |
| 装配方式 | `system.arrangement` | `tools/assemble_copies.py`：随机旋转/平移，或平行/反平行片层 |
| 目标浓度 | `system.target_conc_mM` | 0 = 按边界距离定盒；>0 = `V = 1660.539·N/c` 反推盒子 |
| 装配随机种子 | `system.assembly_seed` | 随机旋转/位置的 RNG 种子；写入 `02_structure/complex.json` |
| 链间最小间距 | `system.min_sep_nm` | 装配的重原子最小间距检查（周期性最小镜像） |
| 片层间距 | `system.sheet_spacing_nm` | 片层模式相邻链间距；实际间距写入 `complex.json` |
| β 含量口径 | `ana.beta_mode` | `analyze.py --beta-mode E|B+E`；`B+E` 把 DSSP 的 B(β-桥) 并入 β |

> 多拷贝没有新增 GROMACS 关键字：拓扑仍是单体 `pdb2gmx` 的产物，只是 `[molecules]` 计数改成 N；
> `genion -neutral` 中和的是 N 倍总电荷，`Protein` 组仍包含全部链。

## 7. v1.7 REMD（2026-11 补记）

| 界面名称 | 参数键 | 真实落点 |
|---|---|---|
| 启用 REMD | `remd.enabled` | `mdruns.dispatch` 进入 REMD 分支；nompi 构建直接拒绝 |
| 温度副本数 | `remd.replicas` | `mpirun -np N` 的 rank 数；每个 rank 一个 `-multidir` 目录 |
| 最低/最高温度 | `remd.tmin` / `remd.tmax` | 逐温度 `ref_t = T T`、`gen_temp = T` |
| 温度分布 | `remd.ladder` | `tools/remd.temperature_ladder()` 生成几何/线性阶梯 |
| 交换间隔 | `remd.exchange_ps` | `-replex = exchange_ps / dt`（必须能被 `nstcalcenergy=100` 整除） |
| 系综 | `remd.ensemble` | NVT → `pcoupl = no`；NPT → 所有副本同压 |
| 逐温度 NVT/NPT | `remd.equil_nvt_ps` / `remd.equil_npt_ps` | 每个 `T*/nvt.mdp`、`T*/npt.mdp` 的 `nsteps` |
| 每副本线程 | `remd.ntomp` | `mdrun -ntomp`（每个 MPI rank） |
| 同时运行组数 | `remd.concurrent` | 调度器信号量；组内副本已并行 |

> 关键坑：`-nex` 是“随机交换次数”，不是交换间隔；本实现只用 `-replex`，默认邻居交换。
> 交换接受率从日志末尾的 `Empirical Transition Matrix` 计算：`1 − 平均对角`。

---

## 8. IDP 力场与 TIP4P-D（2026-11-06 补记）

| 界面名称 | 参数键 | 真实落点 |
|---|---|---|
| 蛋白力场 | `ff.forcefield = AMBER99SB-ILDN-IDP` | `amber99sb-ildn-idp.ff`（amber99sb-ildn 副本 + `tip4p-d.itp` + `OW_tip4pd` 原子类型） |
| 水模型 | `ff.water = TIP4P-D` | `pdb2gmx -water tip4p` 先生成拓扑，再把 include 替换成 `tip4p-d.itp`；`solvate -cs tip4p.gro` |
| 力场安装 | — | `01_setup/install_forcefields.sh` 复制到 `01_setup/envs/md/share/gromacs/top/amber99sb-ildn-idp.ff` |

> GROMACS 的 `-water` 允许值是编译时写死的，不认 `tip4p-d`；所以不能用 `-water tip4p-d`，
> 必须走“tip4p 生成 + include 替换”。TIP4P-D 参数：q(H)=+0.58、q(M)=-1.16、σ=0.31589 nm、ε=0.7749 kJ/mol。
