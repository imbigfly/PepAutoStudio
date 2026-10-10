# 迁移到 Windows（WSL2 + CUDA）—— 完整操作手册

> 目标机器：HP Z4 G5 / Intel Xeon w3-2425（6 核 12 线程）/ 64 GB /
> **NVIDIA RTX A2000 12 GB（Ampere）** / 5.89 TB 盘 / Windows 11
>
> 目标：在这台机器上把 **400 ns（4 条 x 100 ns）** 正式算完，用 **GPU 加速**；
> Mac 保留为开发与验证机。界面、调度、分析、出图全部共用同一套代码。

---

## 0. 最快路径：一键部署（推荐）

整个迁移已经打包成**一个文件夹**，Windows 上**双击一个文件**就全自动完成。

### 第 1 步（在 Mac 上，一条命令）

```bash
cd ~/ITIM2_MD
bash 3_打包Windows部署包.sh
```

产物（默认在项目上一级目录，也就是 `/Users/dafei/`）：

```
ITIM2_Windows一键部署包_<日期>/        <—— 拷这个文件夹
ITIM2_Windows一键部署包_<日期>.zip     <—— 或者拷这个压缩包
```

里面共 6 个文件，约 34 MB：

| 文件 | 作用 |
|---|---|
| `一键部署.cmd` | **你要双击的就是它** |
| `deploy.ps1` | Windows 侧编排（检查环境 / 配 WSL / 调 WSL 脚本 / 建快捷方式） |
| `wsl_setup.sh` | WSL 侧安装（解包 / 装依赖 / 自检 / GPU 基准） |
| `ITIM2_MD_portable_<日期>.tar.gz` | 项目本体（约 27 MB） |
| `micromamba-linux-64.tar.bz2` | 离线包管理器（7 MB，省掉一次境外下载） |
| `说明.txt` | 给 Windows 上看的说明 |

### 第 2 步（在 Windows 上，双击）

把文件夹拷过去（U 盘 / 局域网 / 网盘都行），进入文件夹，**双击 `一键部署.cmd`**。

脚本会自动做完这 7 件事：

1. 检查 Windows 版本、WSL、NVIDIA 驱动
2. 写 `.wslconfig`（按本机内存/核数自动算上限）
3. 把项目解包到 WSL 里的 `~/ITIM2_MD`（**注意是 WSL 内部 ext4，不是 C 盘**）
4. 下载并安装运行环境（约 3 GB，5–40 分钟）
5. 跑一遍自检（必须全绿）
6. 跑一个 20 ps 的 GPU 基准，报出 ns/day 与总工期预估
7. 在桌面建两个快捷方式：`ITIM-2 分子模拟配置台`（开界面）、`ITIM-2 后台开跑`

中断了直接重新双击即可**续装**，已下好的包会复用。

### 唯一的前提：这台 Windows 已经装好 WSL2

如果之前用过 WSL 就不用管。如果从来没用过，先做一次（约 10 分钟）：

```powershell
# 管理员 PowerShell
wsl --install -d Ubuntu-22.04
# 重启电脑；Ubuntu 首次启动要你设用户名和密码（这一步必须你自己来，无法自动化）
```

做完再双击 `一键部署.cmd`。

### 如果只想体检、不动任何东西

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File deploy.ps1 -Check
```

---

## 0.1 结论先说：为什么走 WSL2，而不是"原生 Windows"

| 方案 | 结论 | 原因 |
|---|---|---|
| 原生 Windows 用 conda 装 GROMACS | 不可行 | conda-forge **没有 win-64 版 GROMACS**（515 个包里 win-64 为 0，只有 linux-64 / linux-aarch64 / linux-ppc64le / osx-64 / osx-arm64）。GROMACS 官网也只发源码，没有 Windows 安装包 |
| WSL2（Ubuntu）+ conda CUDA 版 | **采用** | conda-forge 有 `linux-64/gromacs-2026.3-nompi_cuda_h39c90b0_0`，**与 Mac 上同为 2026.3 + mixed 精度**，力场/mdp 完全一致 |
| Windows 原生自编译 GROMACS | 不划算 | 要装 MSVC + CMake + CUDA Toolkit，编出来的吞吐还不如 conda 版 |

**关键事实（已用真实求解验证过）**：

- Linux 环境可以装：**344 个包 / 约 3 GB**，CUDA 运行时（`cuda-version 12.9`、
  `libcublas 12.9.2.10`、`libcufft 11.4.1.4`）**全部来自 conda**，
  **不需要**在系统里装 CUDA Toolkit。
- CUDA 构建依赖 `__cuda` 这个"虚拟包"，它由 **显卡驱动** 提供。
  所以 **WSL 里 `nvidia-smi` 必须能看到 RTX A2000**，否则装不上 / 跑不起来。
- 同一份 `config.yaml` 在 Mac 和 WSL 上渲染出的 `config.sh` / `mdp` /
  `analysis.json` 完全一致，差异只在 mdrun 是否加 GPU 参数。

---

## 0.2 WSL2 是"虚拟机"，会不会拖慢计算？

**结论：会慢，但只慢几个百分点；而且这套方案的瓶颈从来不在虚拟化。**

### （1）它确实是虚拟机

WSL2 跑在 Hyper-V 之上，是一个"轻量级工具虚拟机"（utility VM），里面是微软调优过的
Linux 内核。所以"在 Windows 里装了个 Linux 虚拟机"这个理解是对的。

**但它和 VMware / VirtualBox 那种不是一回事**：

| 资源 | WSL2 怎么给 | 有没有模拟层 | 典型损耗 |
|---|---|---|---|
| CPU | 直接用物理核（Hyper-V 硬件虚拟化） | **无**指令翻译 | 1–5% |
| 内存 | Hyper-V 直接映射 | 无 | 基本为 0 |
| GPU | **GPU-PV**（GPU 半虚拟化），Windows 驱动通过 `/dev/dxg` 暴露给 Linux | 有，CUDA 走 D3D12 翻译层 | 见下 |
| 磁盘（`~/`，ext4） | VHDX 虚拟磁盘，落在 NTFS 上 | 有，但很薄 | 顺序读写 <10% |
| 磁盘（`/mnt/c`） | 9p 协议跨 VM 传文件 | 有，而且很厚 | 随机 IO 慢 **10 倍以上** |

> 最后一行就是一直强调"项目必须放 `~/ITIM2_MD`、不能放 `/mnt/c`"的原因。

### （2）为什么 MD 受影响很小

GROMACS 一旦开了 GPU 卸载（`-nb gpu -pme gpu -pmefft gpu -bonded gpu -update gpu`），
耗时几乎全在**大 kernel、显存带宽受限**的负载上。这类负载正是 WSL2 CUDA 表现最好的场景，
社区与 NVIDIA 的实测通常能到原生 Linux 的 **95% 上下**（掉到 80% 的是小 kernel、
高频同步那一类，GROMACS 不属于）。

换个说法对比一下量级：

- Mac（M3，纯 CPU）实测单条约 **21 ns/day**
- RTX A2000 12 GB 跑这个 11 肽 + TIP3P 体系，预期 **120–250 ns/day**

GPU 相对 CPU 是 **6–12 倍**的差距；WSL2 那几个百分点（≈ 2–5%）在这个倍数面前可以忽略。
**换句话说：用 WSL2 + GPU，比纠结"要用原生 Windows"重要得多。**

### （3）为什么不走"原生"，分两种

**(a) 原生 Windows —— 不是不想用，是用不了**

- conda-forge **没有 win-64 版 GROMACS**（515 个包里 0 个），GROMACS 官网也只发源码，
  没有 Windows 安装包。
- 自己编要凑齐 MSVC + CMake + CUDA Toolkit + FFTW，而且 **CUDA ↔ MSVC ↔ GROMACS
  三个版本必须严格匹配**，装完还要处理线程亲和性、DLL 路径。
- 就算编出来，Windows 原生 GROMACS 通常**不比 Linux 快**——Windows 的线程调度和
  内存管理对 HPC 负载本来就不占优。
- 再叠一层：整条分析链（MDAnalysis / mkdssp / PyMOL / 本项目的 Python 脚本）
  都得在 Windows 上再做一套适配。

**(b) 原生 Linux（双系统 / 单机 / 云）—— 唯一真正"零损耗"的方案**

它确实比 WSL2 快几个百分点，但代价是分区装双系统（有风险）、或另配一台机器、
或买云 GPU。对 **400 ns ≈ 1.5–3.5 天**这种量级，几个百分点（几小时）不值当。

### （4）如果以后真的想要零损耗

这次改造把工具链做成了 **macOS / Linux 双平台**，所以：

- 想要极致性能，装个 Ubuntu 双系统，把 `~/ITIM2_MD` 挪过去就行，**一行代码都不用改**
  （`install.sh` 会自动识别平台、装 CUDA 版；`mdruns.py` / `procsig.py` 在 Linux 上
  走 `setsid` + `SIGSTOP/SIGCONT`，和 WSL 里完全一样）。
- WSL 发行版本身也能整体搬：`wsl --export` / `wsl --import`。

### （5）别猜，先测

一键部署脚本里已经内置了 **20 ps 的 GPU 基准测试**，装完会直接打印：

- 实测 `ns/day`
- 按这个速度，400 ns 大约要跑多少小时

拿到真实数字再决定要不要折腾双系统。基准跑不起来的（比如驱动没就绪）也不会影响后续使用。

---

## 1. 一次性准备（在 Windows 侧做）

### 1.1 确认 Windows 版本与 WSL

以 **管理员身份** 打开 PowerShell：

```powershell
winver                        # 确认是 Windows 11
wsl --version                 # 没有输出就先装/更新
wsl --update
wsl --status
```

若还没装发行版：

```powershell
wsl --install -d Ubuntu-22.04
```

> 用 **22.04 或 24.04** 都行（glibc >= 2.35 即可）。首次启动会要求建 Linux 用户名/密码。

### 1.2 装/更新 NVIDIA 驱动

在 Windows 上从 NVIDIA 官网装 **RTX A2000 / Quadro 驱动**：

- 版本要求 **>= 525**，建议 **>= 550**（越新越稳）。
- **不要在 WSL 里装显卡驱动**，WSL 用的是 Windows 驱动透传。

装完后，在 **WSL 终端** 里验证：

```bash
nvidia-smi
```

必须能看到 `NVIDIA RTX A2000 12GB`。看不到的话先解决这一步，再往下走
（重启 Windows、重开 WSL、确认 BIOS 里显卡是启用状态）。

### 1.3 限制 WSL 占用（建议）

在 `C:\Users\<你的用户名>\.wslconfig` 写：

```ini
[wsl2]
memory=48GB
processors=12
swap=8GB
```

然后 `wsl --shutdown` 再进 WSL 生效。

> 为什么给 48 GB 而不是 64：留一部分给 Windows 自身；
> 本项目 21,000 原子体系每条约占几百 MB，48 GB 绰绰有余。

### 1.4 确认 WSLg（图形界面）

Windows 11 自带 WSLg，能在 WSL 里直接显示 Linux 图形界面。

```bash
# 在 WSL 里
echo $DISPLAY        # 通常会输出 :0 或类似值
```

能输出的就是 WSLg 可用，后面 `./run_gui.sh` 可直接弹界面。
（若确实是 Windows 10，需要另装 VcXsrv 并把 `DISPLAY` 指过去。）

---

## 2. 把项目搬到 WSL 里（手工版 —— 一键部署跑不通时再看）

> ⚠️ **项目必须放在 WSL 的 ext4 文件系统里（如 `~/ITIM2_MD`），
> 千万不要放 `/mnt/c/...`。** 跨文件系统读写会慢 10 倍以上，
> GROMACS 的轨迹写盘会直接卡成瓶颈。

### 2.1 在 Mac 上打包

```bash
cd ~/ITIM2_MD
bash 09_deploy/make_bundle.sh          # 约 60 MB 的 portable 包（不含环境）
```

产物形如 `ITIM2_MD_portable_<日期>.tar.gz`。

> **不要**用 `--with-env`：Mac 是 arm64、Windows/WSL 是 x86_64 + CUDA，
> 环境二进制不通用的，必须在新机器重建。
> 3.6 GB 的 `01_setup/`（envs + mamba + mac 版 micromamba）**一律不搬**。

### 2.2 挪到 Windows 并解包到 WSL

把 tar.gz 拷到 Windows（U 盘 / 局域网 / 网盘都行），然后在 **WSL 终端** 里：

```bash
# 假设文件在 Windows 的下载目录
cd ~
tar -xzf /mnt/c/Users/<你的用户名>/Downloads/ITIM2_MD_portable_*.tar.gz
ls ~/ITIM2_MD
```

搬过来的内容（约 200 MB 量级）：

```
00_docs 02_structure 03_system 04_md 05_analysis 06_figures 07_report 08_gui tools
01_setup/install.sh
09_deploy
```

---

## 3. 在 WSL 里装环境（一次）

```bash
cd ~/ITIM2_MD
bash 01_setup/install.sh          # 或： bash 09_deploy/bootstrap.sh
```

脚本会自动判断平台：

- Linux/WSL -> 下载 **linux-64 版 micromamba**，装
  `gromacs=2026.3=nompi_cuda_*` + `mdanalysis mdtraj dssp pymol-open-source`
  + `matplotlib numpy scipy pandas seaborn pyqt=5 pyyaml`。
- 下载约 **3 GB**，视网速 **5–40 分钟**。

装完会自动打印版本快照到 `01_setup/environment.txt`，重点看两行：

```
GROMACS version:     2026.3-conda_forge
GPU support:         CUDA
```

> 如果打印的是 `GPU support: disabled`，说明装到 CPU 版了 —— 检查是不是漏了
> `nompi_cuda_*` 这个 build 约束；如果 `nvidia-smi` 当时不可用，也可能导致求解失败。

---

## 4. 自检（必须全绿再开跑）

```bash
bash 09_deploy/verify.sh
```

它会检查：Python 依赖、gmx 版本、**GPU 能力（GPU support: CUDA + nvidia-smi）**、
mkdssp、力场数据、项目文件完整性，并离屏构建一次界面。

---

## 5. GPU 冒烟测试（强烈建议，5 分钟）

先确认 GPU 参数真的会生效，再花 1–3 天跑正式的：

```bash
cd ~/ITIM2_MD
./01_setup/envs/md/bin/gmx mdrun -version | grep -i "GPU support"   # 应显示 CUDA
./01_setup/bin/micromamba run -p ./01_setup/envs/md python tools/mdruns.py status
# 状态页顶部应显示：设备: GPU 可用（NVIDIA RTX A2000 ...）
```

然后跑一条 1 ns 的全链路（用「快速测试」预设）验证"调度 -> NVT -> NPT -> 生产
-> 分析 -> 出图 -> 报告"没有报错，并从日志里的 `Performance:` 读 ns/day：

```bash
grep -m1 -A4 "Performance:" 04_md/rep1/p1/prod.log
```

> 经验值：RTX A2000 12 GB 跑 21,000 原子体系，GPU 全卸载约
> **120–250 ns/day**。这意味着 **400 ns 约 1.5–3.5 天**（以实测为准）。
> Mac 上单条约 21 ns/day，所以这次迁移大概能快 **6–10 倍**。

---

## 6. 正式开跑（400 ns）

### 6.1 确认参数

界面第 5 页应显示（这是本项目锁定的口径）：

| 项 | 值 |
|---|---|
| 重复次数 | 2（自动递增种子，起始 42） |
| 压强条件 | 常压 `p1` = 1.0 bar、加压 `p1p16` = 1.16 bar |
| 生产时长 | 100 ns |
| 预平衡 | NVT 500 ps + NPT 500 ps |
| 盐浓度 | 0.15 mol/L NaCl |
| 合计 | 4 条轨迹，共 400 ns |
| 运行环境 -> 计算设备 | 自动（有 GPU 就用） |

> WSL 上会自动变成 **1 条独占 GPU、每条用满物理核**（一块卡喂饱一条轨迹最快，
> 两条并发只会互相抢显存带宽）。这个不用你手动设，`runtime.parallel` 留 `0` 就是自动。

### 6.2 开跑 / 看进度 / 日常操作

```bash
cd ~/ITIM2_MD

bash 04_md/daemon.sh start      # 后台开跑（WSL 里用 setsid 脱离终端，关掉终端也不停）
bash 04_md/status.sh            # 看进度（表格）
bash 04_md/pause.sh             # 暂停（SIGSTOP，释放 CPU，内存保留）
bash 04_md/resume.sh            # 继续
bash 04_md/stop.sh              # 停止（先把检查点写完整，之后可续跑）
```

或者双击桌面快捷方式打开图形界面（见第 8 节），在界面上点「开始运行 / 暂停 / 停止」。

### 6.3 跑完之后

```bash
ls 05_analysis/data      # 9 类分析产物 x 4 条轨迹
ls 06_figures            # 每条轨迹末帧的 Y702 高亮图
ls 07_report             # Markdown 分析报告
```

全跑完后调度器会**自动出图**；分析在界面上点「运行分析」，报告在「结果与报告」页生成。

---

## 7. Mac 与 Windows 的分工约定

- **正式 400 ns 只在 Windows/WSL 上跑**，Mac 只做开发、参数验证、小样本试跑。
  两边同时跑会产生两套结果，统计口径会乱。
- 检查点（`.cpt`）是跨平台可读的，万一半途想搬，也可以把 `04_md/rep*/`
  连同 `.cpt` 拷过去续跑（Windows -> Mac 同理）。
- 两边同一份 `config.yaml` 渲染出的执行层文件逐字节一致，所以"在 Mac 上验证过的参数"
  可以直接信。

---

## 8. Windows 桌面快捷方式（双击就开界面）

在 Windows 上新建一个文本文件，改名为 `ITIM-2 分子模拟配置台.cmd`，内容：

```bat
wsl.exe -d Ubuntu-22.04 -- bash -lc "cd ~/ITIM2_MD/08_gui && ./run_gui.sh"
```

- `-d` 后面换成你实际安装的发行版名（`wsl -l -v` 可查看）。
- 双击后界面会通过 **WSLg** 弹出。
- 想开机自动续跑，可再建一个快捷方式，把 `./run_gui.sh` 换成
  `bash 04_md/daemon.sh start`。

---

## 9. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| WSL 里 `nvidia-smi` 找不到 | Windows 侧没装 / 版本太老；装 >=550 驱动后 `wsl --shutdown` 重进 |
| 装环境时报 `__cuda ... missing` | 同上，驱动不可见。脚本已用 `CONDA_OVERRIDE_CUDA` 兜底，但**运行时**仍需要真驱动 |
| `GPU support: disabled` | 装到 CPU 版了；重装时确认写了 `"gromacs=2026.3=nompi_cuda_*"` |
| 轨迹写盘极慢 / 界面卡 | 项目放在 `/mnt/c` 了；挪到 `~/ITIM2_MD` |
| 跑一晚上没进展 | 主机休眠；关掉 Windows 睡眠（`powercfg /change standby-timeout-ac 0`），WSL 里也在跑之前用 `bash 04_md/daemon.sh start`（会自动加 systemd-inhibit） |
| 界面打不开 | 确认是 Windows 11（WSLg）；在 WSL 里 `echo $DISPLAY` 是否为空 |
| 想中途换机器 | 拷 `04_md/`（含 `.cpt`）+ `03_system/` + `08_gui/config.yaml`，在目标机器 `bash 04_md/daemon.sh start` 续跑 |

---

## 10. 与 Mac 上操作的对应关系（同一套命令）

所有命令在两个平台上**完全一样**，不需要记两套：

```bash
bash 01_setup/install.sh        # 装环境（自动选 CPU / CUDA 版）
bash 04_md/build_system.sh      # 构建体系（幂等，参数没变就跳过）
bash 04_md/daemon.sh start      # 开跑（macOS=launchd，Linux/WSL=setsid）
bash 04_md/status.sh            # 看进度
bash 04_md/pause.sh; bash 04_md/resume.sh; bash 04_md/stop.sh
cd 08_gui && ./run_gui.sh       # 界面
```

平台的差异被收在 `tools/mdplatform/` 三个适配器里（gmx 定位 / 后台托管 / 暂停恢复），
上层代码不感知。详见 `00_docs/可行性与执行计划.md` 的 §7.15。
