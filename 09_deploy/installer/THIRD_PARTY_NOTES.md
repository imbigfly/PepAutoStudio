# 第三方组件再分发声明（v2.0 离线安装器随包附本文件）

肽省心 (PepEase) 的离线安装器捆绑了下列第三方组件。按其许可要求，
本文件说明各组件的来源、许可与源码获取途径。**本产品代码自身的许可
由项目权利人决定；分发安装器前请确认与下列许可的兼容性。**

## 1. GROMACS（LGPL-3.0）—— Windows CUDA 构建

- **来源**：官方源码 https://ftp.gromacs.org/gromacs/ ，版本 2026.3
  （与 macOS / Linux 的 conda-forge 构建同版本，保证检查点互通）。
- **许可**：GNU LGPL v3.0（https://www.gnu.org/licenses/lgpl-3.0.html）。
- **修改**：未修改源码，仅以 `GMX_GPU=CUDA / GMX_SIMD=<SIMD> /
  GMX_FFT_LIBRARY=fftpack / GMX_MPI=OFF` 参数编译（构建脚本
  `09_deploy/build_gromacs_win.ps1` 随产品仓库公开）。
- **再分发义务**：随包附本说明；用户提供源码获取途径即视为满足 LGPL
  对"动态链接再分发"的要求。若未来修改了 GROMACS 源码，须同时公开
  修改后的源码。
- CUDA 运行时 DLL（cudart / cufft / cublas / nvml）随 NVIDIA 驱动
  分发条款打包，最终用户须安装 NVIDIA 驱动（≥550，RTX 50 系需 CUDA
  12.8 运行时）。

## 2. micromamba（BSD-3-Clause）

- 来源：https://github.com/mamba-org/micromamba ，随安装器分发的
  静态二进制按其许可允许再分发；附 BSD-3-Clause 许可文本。

## 3. conda 环境（各组件依其自身许可）

runtime 目录内的 Python 3.11、NumPy、SciPy、pandas、matplotlib、
MDAnalysis、mdtraj、PySide6（LGPL-3.0）、openpyxl、PyYAML、
PyMOL-Open-Source 等来自 conda-forge / PyPI，各自许可（BSD/MIT/Apache/
LGPL 等）随包内 `conda-meta/` 记录可查。PySide6 为 LGPL-3.0，
**动态链接**方式使用，符合 LGPL 要求。

## 4. 字体

- Noto Sans CJK SC（SIL Open Font License 1.1），随包分发于
  `08_gui/assets/fonts/`。OFL 允许再分发与随文档嵌入。

## 5. 数据与力场

- Amber 力场参数体系（amber14sb / amber99sb-ildn）遵循其学术许可
  惯例；项目自带的 amber99sb-ildn-idp 修改版随源码仓库分发
  （`tools/forcefields/`），仅在产品内使用。
