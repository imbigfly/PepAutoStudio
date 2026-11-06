# amber99sb-ildn-idp.ff —— amber99sb-ildn + TIP4P-D

本目录是项目自带的 GROMACS 力场目录，用于“IDP 对照”这一路：

- 蛋白：`amber99sb-ildn`
- 水：`TIP4P-D`（4 点水，增强肽-水色散作用）
- 该目录由标准 `amber99sb-ildn.ff` 复制而来，额外加入 `tip4p-d.itp` 和 `OW_tip4pd` 原子类型。

## 参数

| 项 | 值 |
|---|---|
| q(HW) | +0.58 e |
| q(MW) | -1.16 e |
| O–H 键长 | 0.09572 nm |
| H–O–H 角 | 104.52° |
| O–M 距离 | 0.01546 nm（由 virtual_sites3 系数体现） |
| σ(O) | 0.31589 nm（TIP4P/2005 参数） |
| ε(O) | 0.7749 kJ/mol（0.1852 kcal/mol） |

## 重要说明

1. GROMACS 的 `pdb2gmx -water` 只接受编译时内置的名字，**不认 `tip4p-d`**。
   本项目在 `tools/build_system.py` 里的做法是：
   - 先用 `-water tip4p` 生成拓扑；
   - 再把 `topol.top` 里的 `tip4p.itp` include 替换为 `tip4p-d.itp`；
   - `solvate -cs tip4p.gro` 使用 4 点水盒子。
2. “AMBER99SB-ILDN-IDP”不是 GROMACS 或文献里的一个独立力场名；
   它是本项目对 **amber99sb-ildn + TIP4P-D** 这一 IDP 对照组合的命名。
   如果客户指的是另一个特定 IDP 力场（如 AMBER99SB-DISP），需要单独提供参数与引用。
3. TIP4P-D 的引用：Piana, Donchev, Robustelli, Shaw,
   *J. Phys. Chem. B* 2015, 119, 5113–5123。
   amber99sb-ildn 的引用：Lindorff-Larsen et al., *Proteins* 2010, 78, 1950–1958。

## 安装

```bash
cd /Users/dafei/ITIM2_MD
./01_setup/install_forcefields.sh
```

脚本会把本目录复制到：

```text
01_setup/envs/md/share/gromacs/top/amber99sb-ildn-idp.ff
```

这样 `pdb2gmx -ff amber99sb-ildn-idp` 才能找到它。
