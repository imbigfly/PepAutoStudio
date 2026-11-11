# REMD 与本机 / WSL2 虚拟环境联动

> 适用版本：肽省心 2.0（Windows 原生 GUI）
> 相关代码：`tools/mdplatform/execenv.py`、`tools/envcheck.py`、`08_gui/gui/md_bridge.py`

## 1. 为什么需要联动

Windows 原生 GROMACS 是 `thread_mpi` 构建，无法执行 REMD 的
`gmx mdrun -multidir`；Windows 可用的 MS-MPI 只实现到 MPI 2.0，而 GROMACS
要求 MPI 3.0+。项目里唯一可用的 REMD 环境是 WSL2 里的 **MPI + CUDA 版
GROMACS**（通常叫 `md_mpi`）。

v2.0 之前界面在 Windows 上直接拒绝 REMD，用户只能手动双击
`REMD在WSL里运行.cmd`，再进 WSL 执行 `bash 04_md/daemon.sh start`，界面与
计算完全脱节。v2.0 起由执行环境适配层自动完成切换。

## 2. 执行环境模型

| 模式 | 行为 |
|---|---|
| `自动（按任务选择）`（默认） | 关闭 REMD：本机原生；启用 REMD：整批切到 WSL2 |
| `本机（Windows 原生）` | 固定本机；此时启用 REMD 会被参数校验明确拒绝 |
| `WSL2（REMD 虚拟环境）` | 固定 WSL2；关闭 REMD 也整批在 WSL 执行 |

“整批”包括：参数同步、后台调度、状态轮询、暂停/继续/停止、收尾的
出图/分析/报告。这样不会出现“本机调度器写一半、WSL 调度器写一半”的混跑。

## 3. 工作区与路径

- 工作区仍在 Windows 目录（如 `D:\DNA-TEST-LOCAL` 或
  `C:\Users\<用户>\Documents\PepEase`）。
- WSL 通过 `/mnt/<盘符>/...` 访问；适配层负责 `D:\a\b` ↔ `/mnt/d/a/b` 的互换。
- 网络盘/UNC 路径（`\\server\share`）无法从 WSL 访问，WSL 模式会直接拒绝。
- 体系指纹会把结构路径按本机 / WSL 两种写法归一：只是 `D:\...` 与
  `/mnt/d/...` 的写法差异，不会触发重建/归档；只有体系参数或结构文件内容
  真的变了才会重建。
- 不需要 WSLg：界面始终是 Windows 原生窗口。

## 4. 环境位置与复用

适配层按以下顺序找环境：

1. 配置里的 `runtime.wsl_env_prefix` / `runtime.wsl_gmx_path`；
2. `~/.pepease/runtime/remd_env.json`（安装器写的清单）；
3. 旧项目 `~/ITIM2_MD/01_setup` 的 `envs/md` + `envs/md_mpi`；
4. 工作区 `<workspace>/01_setup`；
5. 默认安装目标 `~/.pepease/runtime`。

新安装器会在 WSL 的 ext4 下创建：

```
~/.pepease/runtime/
  bin/micromamba
  mamba/                 # 包缓存
  envs/md/               # Python 3.11 + psutil/pyyaml/numpy/scipy/
                         # pandas/matplotlib/mdanalysis/mdtraj/dssp/PyMOL
  envs/md_mpi/           # gromacs=2026.3 mpi_openmpi_cuda + openmpi
  remd_env.json          # 清单
```

如果 `~/ITIM2_MD/01_setup` 已有可用环境，脚本只复用、不修改，也不会停止
旧项目正在跑的 REMD。

## 5. 界面操作

1. 第 5 页「运行环境」→ 执行环境保持「自动（按任务选择）」。
2. 勾选「启用 REMD」→ 参数校验不再报 Windows 原生错误，并提示将切到 WSL2。
3. 点「REMD 运行环境 → 检测环境」：
   - 通过：显示发行版、GROMACS 版本、MPI、CUDA、工作区状态；
   - 未通过：列出缺失项。
4. 若环境缺失，点「安装/修复 REMD 环境」并确认（约 3–5 GB、10–30 分钟）。
5. 安装完成后再次检测，通过后点「开始运行」。
6. 运行监控页标题会显示「执行环境：WSL2」；暂停/继续/停止按钮行为不变。

## 6. 命令行工具

```bash
python tools/cli.py --root <工作区> env list          # 发行版 + 解析到的环境
python tools/cli.py --root <工作区> env check --json  # 完整自检
python tools/cli.py --root <工作区> env install --yes # 安装/修复
```

`tools/envcheck.py` 也可以单独运行（本机或 WSL 内）：

```bash
python tools/envcheck.py --root <工作区> --json
python tools/envcheck.py --root <工作区> --json --require-mpi \
  --gmx /home/u/.pepease/runtime/envs/md_mpi/bin/gmx_mpi
```

## 7. 故障排查

| 现象 | 处理 |
|---|---|
| 没有 WSL 发行版 | 在 Windows 终端执行 `wsl --install -d Ubuntu-22.04`，重启后重试 |
| `nvidia-smi` 在 WSL 里不存在 | 更新 Windows NVIDIA 驱动（≥550），执行 `wsl --update`，重开终端 |
| `gmx_mpi` 报 thread_mpi | 环境不是外部 MPI 构建；点「安装/修复」重建 `md_mpi` |
| 检测通过但启动失败 | 看监控页 `[调度]`/`[环境]` 日志；`logs/launch.out` 在 WSL 内也有同一份 |
| 工作区不可写 | WSL 里执行 `test -w /mnt/d/...`；检查 Windows 权限/只读属性 |
| 同时有旧项目 REMD 在跑 | 本系统按工作区 `cwd` 识别进程，不会误暂停/停止旧项目；同一工作区仍禁止双调度器 |

## 8. 兼容性

- 旧 `REMD在WSL里运行.cmd` / `~/ITIM2_MD` 保留为兼容路径。
- 原生 Windows MS-MPI 路线不重新开启。
- 本机非 REMD 流程与 v2.0 之前完全一致。
