# 结构来源、CD 实验与批次统计使用说明

这份说明对应本轮“用户反馈解读与系统优化”。核心原则只有一句：

> **实际跑的是哪一批、从什么结构出发、实验 CD 用了什么口径，必须能和报告里的每个数字对上。**

---

## 1. 先看懂用户反馈里的三件事

1. **初始结构不对齐**：把一条伸展直链放进水里摇 100 ns，不能期待它自动变成稳定的 β-折叠。直链只能作为诊断对照，不能当作 AlphaFold 或实验结构的替身。
2. **CD 与 DSSP 不是同一把尺子**：CD 是整个样品的光学信号拟合值；DSSP 是每条轨迹、每一帧、每个残基的氢键分类。不能做 `CD% − DSSP%`。
3. **重复次数不够**：2 条重复只能看均值和标准差，不能据此判断“加压使 SASA 升高/降低”。至少 3 条独立重复才给 95% 置信区间。

另外，`1.16 bar` 是静水压阴性对照，不是恒力拉伸；`200–1200 pN` 是机械加速实验，不是生理压力。

---

## 2. 选择初始结构

在界面第 1 页“初始结构来源”中设置：

| 字段 | 含义 |
|---|---|
| 结构来源 | AlphaFold 预测模型 / 上传 PDB-CIF / 伸展链（仅诊断对照） |
| 结构文件 | AlphaFold 或上传的 PDB/CIF；伸展链模式留空 |
| 结构链 | 多链文件必须指定；单链通常填 `A` |
| 结构角色 | `production` 正式生产；`diagnostic` 仅方法学对照 |

当前项目 `08_gui/config.yaml` 指向：

```text
02_structure/ITIM2_from_AF.pdb
```

首次使用该来源开始建立新体系时，会生成：

```text
02_structure/peptide.pdb
02_structure/structure_source.json
```

记录内容包括来源类型、源文件路径、SHA256、序列、链、pLDDT、缺失残基、坐标重编号、端基、质子化状态和初始 DSSP。

### 失败时的行为

- 文件不存在：构建停止，明确报错。
- 文件里的序列与 `seq.sequence` 不匹配：构建停止，并列出文件中的蛋白链。
- 不会静默回退到 `cmd.fab()` 直链。

### 使用“伸展链”时

- 只适合验证力场和采样能力；
- 日志、manifest 和报告都会标记它的来源；
- 不能把该结果当作与实验结构同等的正式结论。

---

## 3. 导入 CD 实验数据

界面第 6 页可启用“CD 实验数据”，填写原始谱 CSV、元数据 JSON/CSV 和备注。

### 3.1 先生成元数据模板

```bash
cd /Users/dafei/ITIM2_MD
01_setup/envs/md/bin/python tools/cd_experiment.py \
  --root /Users/dafei/ITIM2_MD \
  --write-template cd_meta.json
```

模板中的未知项保留 `null`，不要猜。至少应补齐：

- 浓度（mM）
- 缓冲液与 pH
- 温度（K）
- 光程（mm）
- 拟合方法、软件及版本
- 参考蛋白集
- 是否聚集
- CD 信号单位（mdeg / Δε）
- β 拟合值及误差

### 3.2 导入

```bash
01_setup/envs/md/bin/python tools/cd_experiment.py \
  --root /Users/dafei/ITIM2_MD \
  --spectrum 02_structure/cd_spectrum.csv \
  --metadata cd_meta.json \
  --notes "用户原始 CD 报告"
```

输出：

```text
05_analysis/data/cd_experiment.json
```

缺字段会写入 `missing_metadata` 和 `warnings`，不会自动补默认值。系统不自行反卷积，也不把 CD 百分比和 DSSP 百分比相减。

---

## 4. 批次一致性与 manifest

报告中的实际时长、条件数、重复数只从：

```text
04_md/run_meta.json
04_md/run_manifest.json        # 当前工作区
runs/<batch>/manifest.json     # 归档批次
```

读取。当前 `config.yaml` 只用于提示“当前界面参数 ≠ 已跑批次”。

> 当前工作区配置是 **1 ns × 1 条件 × 1 重复**。旧报告里的 `100 ns × 2 条件 × 2 重复` 不是当前批次，不能混用。

manifest schema 2 记录：

- git commit、分支、工作区是否脏；
- Python / GROMACS / 环境锁；
- 结构来源与 SHA256；
- 拓扑、TPR、XTC、EDR、结构文件的大小、时间、SHA256；
- config 与 run_meta 是否一致；
- 归档目录的产物校验结果。

手动生成当前工作区 manifest：

```bash
01_setup/envs/md/bin/python tools/runstore.py --root /Users/dafei/ITIM2_MD manifest
```

结果页“批次与数据溯源”卡片会直接显示实际批次、结构来源、CD 状态、产物校验和配置错位提醒。

---

## 5. 生产段 QC 与重复统计

`tools/qc_production.py` 会自动从生产段 `.edr` 读取：

- 温度；
- 压强；
- 密度；
- 势能；
- 漂移、自相关时间、有效样本量、block averaging。

缺 `.edr` 或 `gmx` 时逐项写 `error`，不伪造。

输出：

```text
05_analysis/data/qc_production.json
05_analysis/data/qc_production.csv
05_analysis/data/replicate_statistics.json
```

统计口径：

- 1 条重复：只展示，不作统计推断；
- 2 条重复：均值 ± 标准差，不给 95% CI；
- ≥3 条独立重复：t 分布 95% 置信区间。

---

## 6. 恒力扫描

界面第 5 页提供两个入口：

- **力扫描试点（4 档）**：0 / 200 / 600 / 1200 pN，用于确定合理力区间；
- **力扫描正式（×10）**：同一组力档，自动切换为 10 条独立重复。

正式扫描仍不能保证有足够事件；事件不足时只报告速率上限，不强行拟合外推。

事件类型包括：

- 端到端距离；
- 回转半径；
- 螺旋破坏；
- β 生成 / 消失；
- 天然 Cα 接触丢失。

事件必须持续 ≥1 ns；没有事件的轨迹按总观察时间删失。Bell 拟合输出斜率、截距、k0、Δx‡、R² 和参数置信区间；DHS 在有效力档和累计事件不足时明确 `skipped`。

---

## 7. 结构诊断计划

生成：

```bash
cd /Users/dafei/ITIM2_MD
01_setup/envs/md/bin/python tools/diagnostic_plan.py \
  --root /Users/dafei/ITIM2_MD
```

输出：

```text
07_report/ITIM2_MD_结构诊断计划.md
07_report/diagnostic_plan.json
```

计划包含四种结构，每种 3 条独立重复 × 100 ns，全部 1 bar，总量约 1.2 µs：

| 结构 | 当前状态 |
|---|---|
| 伸展直链 | ready |
| AlphaFold 预测结构 | ready |
| 同序列 α-螺旋 | 通常 needs_input |
| 同序列 β-发夹 | 通常 needs_input |

`needs_input` 表示必须提供合法结构文件，系统不会自动伪造。β-发夹只是诊断对照，不能为了匹配 CD 的 16.7%/28% 反向构造初始结构。

---

## 8. 当前明确未实现

以下能力没有隐藏按钮或假结果，需要单独立项：

- metadynamics、umbrella sampling；
- HPC / GPU 队列与远程执行；
- CD 谱自动反卷积或作为模拟约束；
- 不同序列的多链复合物（本期只支持同一肽段的 N 拷贝）；
- WHAM/MBAR 自由能重加权（REMD 章节只做逐温度系综统计）。

> v1.6/v1.7 已实现同序列多拷贝（2–16 条）与 REMD 副本交换；REMD 需要带外部 MPI 的 GROMACS，
> 当前 nompi 构建会被明确拒绝。详见第 10 节。

---

## 9. 验收前检查清单

- [ ] 报告中的时长、条件数、重复数与 `run_meta` 完全一致；
- [ ] `02_structure/structure_source.json` 存在，并记录 pLDDT 与初始 DSSP；
- [ ] CD 原始谱、拟合方法、参考集、浓度、缓冲液、温度、光程、聚集状态齐全；
- [ ] 每个正式平衡条件至少 3 条独立重复；
- [ ] `qc_production.json` 自动生成，不再依赖手工 `gmx energy`；
- [ ] manifest 产物校验通过；
- [ ] 力扫描报告区分事件类型，并包含删失、生存曲线和置信区间；
- [ ] 结论能追溯到具体结构、实验数据和批次。

---

## 10. 多拷贝与 REMD（v1.6 / v1.7）

### 10.1 多拷贝体系（P2「多拷贝体系（寡聚体）」）

- `肽链拷贝数 N`：1 = 单体；常用 2/4/8/16。**N≥2 是同一序列的 N 条链**，不是不同序列的复合物。
- `装配方式`：
  - `随机分散（推荐）`：每条链随机取向、随机位置，初始不预设聚集；用于检验“寡聚体能否自发形成”。
  - `平行/反平行 β 片层`：预先把链摆成片层，是“已聚集”阳性对照；会人为抬高初始 β，不能用来证明 β 自发形成。
- `目标浓度`：0 = 按盒子算等效浓度；>0 = 按浓度反推盒子。软件会在构建后显示实际等效浓度：
  `c(mM) = 1660.539 × N / V(nm³)`。
- **浓度硬约束**：16 条链在 8 nm 盒中约 52 mM；4 条约 14 mM。若严格按 CD 的 83 µM 配 16 条链，盒子约 68 nm、三千二百万原子，单机不可行。报告会把结论限定为“高浓度寡聚体模型”，不冒充 µM 实验条件。
- 构建产物：`02_structure/complex.json`（种子、质心、四元数、最小链间距）、`03_system/system_meta.json`（盒子、等效浓度、每链原子/残基数）、`03_system/protein_ref.pdb`（分析用多链拓扑）。
- 分析：逐链 RMSD/Rg/SASA/DSSP、`Y702_mean`、链间 Cα 接触（<0.8 nm）、最大连通簇。
- **β 口径**：`ana.beta_mode` 可选 `仅 E` 或 `B+E`（CDNN 口径，β-桥 + 扩展β）。报告并列两种口径；`Bend(S)` 永远不算 β。

### 10.2 REMD 副本交换（P5「副本交换 REMD」）

- 需要带**外部 MPI** 的 GROMACS。启动前会检查 `gmx --version` 的 `MPI library`；`thread_mpi`/nompi 会明确拒绝，不会假装跑起来。
- 温度阶梯：默认 16 副本、298–380 K、几何分布、2 ps 交换。**本机实测 8 副本（11–13 K 间隔）接受率为 0；16 副本（约 5.5 K）才有效。**
- 运行：逐温度 NVT → NPT 平衡，再一次 `gmx_mpi mdrun -multidir T... -replex <步数>`。`-nex` 是“随机交换次数”，不是交换间隔，默认不使用。
- 统计：解析日志末尾的 `Empirical Transition Matrix`；`Accepted Exchanges:` 行不是接受次数。接受率 <20% 时报告建议增加副本或降低 Tmax。
- 分析：主报告只认最低温副本；第 13 章列出全部温度的 E/B/B+E 和交换接受率。**温度副本不是独立重复**，不能跨温度算 95% CI。
