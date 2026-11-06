# ITIM2 结构诊断计划

> 生成时间：2026-11-06 12:19:06；序列：`TVYSEIRKVDP`；残基：700–710。

## 1. 目的

这套诊断批次不追求把模拟 β 调到 CD 的 16.7%/28%，而是判断当前 0% β 更可能来自初始结构、力场、100 ns 采样不足，还是单肽/聚集体系不一致。

## 2. 统一实验口径

- 每个结构 **3 条独立重复 × 100 ns**。
- 四个结构合计 **1200 ns（约 1.2 µs）**。
- 全部只做 **1 bar 静水压**；相同力场、水模型、温度、离子强度与端基。
- 不用 `1.16 bar` 解释 β；该条件仍是阴性对照。
- 每个结构都必须记录来源、SHA256、pLDDT、缺失残基、初始 DSSP。

## 3. 四种起始结构

| 结构 | 状态 | 初始 DSSP | 来源/目标路径 | 目的 |
|---|---|---|---|---|
| 伸展链 | **ready** | — | `程序生成伸展链` | 方法学基线：没有初始 β，检验当前力场与 100 ns 采样能否自行形成稳定 β。 |
| AlphaFold 预测结构 | **ready** | — | `/Users/dafei/ITIM2_MD/02_structure/ITIM2_from_AF.pdb` | 检验真实预测构象是否保持无序，以及是否与 pLDDT 约 36 的判断一致。 |
| 同序列 α-螺旋对照 | **ready** | H 72.7%；G 0.0%；I 0.0%；E 0.0%；B 0.0%；T 0.0%；S 0.0%；C 27.3% | `/Users/dafei/ITIM2_MD/02_structure/TVYSEIRKVDP_alpha_helix.pdb` | 检验一种非天然但有序的起始构象能否维持；用于区分“采样不足”与“β 本身不稳定”。 |
| 同序列 β-发夹对照 | **ready** | H 0.0%；G 0.0%；I 0.0%；E 36.4%；B 0.0%；T 18.2%；S 0.0%；C 45.5% | `/Users/dafei/ITIM2_MD/02_structure/TVYSEIRKVDP_beta_hairpin.pdb` | 只检验 β 起始构象是否更容易保持；不能把结果解释成实验样品含 16.7%/28% β。 |

AlphaFold 目标区 CA pLDDT：**36.65**（32.72–40.44，11 个 CA）。

## 4. 可直接导入的配置骨架

以下只是覆盖项；运行前仍要通过结构来源模块校验序列。`needs_input` 的条目不能开跑。

### 伸展链（ready）

```yaml
prod.time: 100.0
run.replicas: 3
run.parallel: 2
ana.discard_ns: 10.0
ana.stride: 10
structure.source: 伸展链（仅诊断对照）
structure.path: ''
structure.chain: A
structure.role: diagnostic
pressure_conditions:
- kind: hydrostatic
  tag: 常压诊断对照
  ref_p: 1.0
  duration_ns: 100.0
  note: 四种结构必须同力场、水模型、温度、离子强度；不用 1.16 bar 解释 β
```

### AlphaFold 预测结构（ready）

```yaml
prod.time: 100.0
run.replicas: 3
run.parallel: 2
ana.discard_ns: 10.0
ana.stride: 10
structure.source: AlphaFold 预测模型
structure.path: /Users/dafei/ITIM2_MD/02_structure/ITIM2_from_AF.pdb
structure.chain: A
structure.role: diagnostic
pressure_conditions:
- kind: hydrostatic
  tag: 常压诊断对照
  ref_p: 1.0
  duration_ns: 100.0
  note: 四种结构必须同力场、水模型、温度、离子强度；不用 1.16 bar 解释 β
```

### 同序列 α-螺旋对照（ready）

```yaml
prod.time: 100.0
run.replicas: 3
run.parallel: 2
ana.discard_ns: 10.0
ana.stride: 10
structure.source: 上传 PDB/CIF
structure.path: /Users/dafei/ITIM2_MD/02_structure/TVYSEIRKVDP_alpha_helix.pdb
structure.chain: A
structure.role: diagnostic
pressure_conditions:
- kind: hydrostatic
  tag: 常压诊断对照
  ref_p: 1.0
  duration_ns: 100.0
  note: 四种结构必须同力场、水模型、温度、离子强度；不用 1.16 bar 解释 β
```

### 同序列 β-发夹对照（ready）

```yaml
prod.time: 100.0
run.replicas: 3
run.parallel: 2
ana.discard_ns: 10.0
ana.stride: 10
structure.source: 上传 PDB/CIF
structure.path: /Users/dafei/ITIM2_MD/02_structure/TVYSEIRKVDP_beta_hairpin.pdb
structure.chain: A
structure.role: diagnostic
pressure_conditions:
- kind: hydrostatic
  tag: 常压诊断对照
  ref_p: 1.0
  duration_ns: 100.0
  note: 四种结构必须同力场、水模型、温度、离子强度；不用 1.16 bar 解释 β
```

## 5. 判读规则

- 所有起始结构都保持卷曲/无序：优先考虑力场、采样时间或内在无序，而不是 CD 与 DSSP 的数值差。
- β-发夹能维持 β，直链/AlphaFold 不能：初始构象是关键因素。
- 只有多肽或高浓度体系出现 β：CD 的 β 可能来自分子间聚集，单肽模拟不是同一物理对象。
- AlphaFold 也保持无序：支持 pLDDT 约 36 的内在无序区判断。

## 6. 明确禁止

- 不得构造一个恰好 16.7% 或 28% β 的初始结构来反推实验值。
- 不得把 β-发夹诊断对照并入正式生产结论。
- 不得用 1.0 vs 1.16 bar 的微小差异解释 CD 中的 β 信号。

## 7. 本期未实现

- replica exchange / metadynamics / umbrella sampling 增强采样
- 多肽聚集体体系
- HPC / GPU 队列与远程执行
- 从 CD 原始谱自动反卷积或把 CD 作为模拟约束

这些能力在代码中没有隐藏开关或假结果；需要单独立项实现与验证。
