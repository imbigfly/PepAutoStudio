# =====================================================================
# build_gromacs_win.ps1 —— 在 Windows 上编译带 CUDA 的原生 GROMACS（v2.0）
#
# 为什么需要这个脚本：conda-forge 的 GROMACS 没有 win-64 CUDA 构建，
# 官方 Windows 二进制也是 CPU-only。肽省心 v2.0 承诺 Windows 原生 GPU，
# 所以自建编译流水线（CI 或任何一台装了 VS2022 + CUDA Toolkit 的机器）。
#
# 用法（管理员不需要，普通用户即可）：
#   powershell -ExecutionPolicy Bypass -File build_gromacs_win.ps1 `#
#       -Version 2026.3 -Simd AVX2_256 -OutDir D:\build\gmx
#
# 产物：$OutDir\gromacs-<版本>-cuda-win64-<SIMD>\bin\
#       gmx.exe gromacs.dll + cudart/cufft 等 CUDA 运行时 DLL
#       （安装器把它放进 runtime/envs/md/bin.CUDA_<SIMD>/，gmx.py 会自动
#         优先选择——见 tools/mdplatform/gmx.py 的 simd_dir）
#
# 注意：GROMACS 是 LGPL-3.0，再分发需附许可与源码获取途径
#       （见 09_deploy/installer/THIRD_PARTY_NOTES.md）。
# =====================================================================
param(
    [string]$Version = "2026.3",
    [ValidateSet("AVX2_256", "AVX_512", "SSE2")]
    [string]$Simd = "AVX2_256",
    [string]$OutDir = "$PSScriptRoot\build_gmx",
    [string]$SourceUrl = "",          # 默认官方 ftp，可传镜像
    [string]$CudaPath = "",           # 默认自动探测 CUDA_PATH
    [int]$Jobs = 0                    # 0 = 自动（逻辑核数）
)

$ErrorActionPreference = "Stop"

function Fail($msg) { Write-Host "[失败] $msg" -ForegroundColor Red; exit 1 }
function Info($msg) { Write-Host "[信息] $msg" -ForegroundColor Cyan }

# ---- 1) 环境体检：VS（MSVC）与 CUDA Toolkit ----
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) { Fail "找不到 vswhere：请安装 Visual Studio 2022（含 C++ 桌面开发负载）。" }
$vsPath = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
          -property installationPath
if (-not $vsPath) { Fail "未检测到 MSVC C++ 工具链（VS2022 + C++ 桌面开发）。" }
Info "MSVC: $vsPath"

if (-not $CudaPath) { $CudaPath = $env:CUDA_PATH }
if (-not $CudaPath -or -not (Test-Path "$CudaPath\bin\nvcc.exe")) {
    $nvcc = Get-Command nvcc -ErrorAction SilentlyContinue
    if ($nvcc) { $CudaPath = Split-Path (Split-Path $nvcc.Source) }
}
if (-not $CudaPath -or -not (Test-Path "$CudaPath\bin\nvcc.exe")) {
    Fail "未检测到 CUDA Toolkit（nvcc）。请安装 CUDA 12.x：`n  https://developer.nvidia.com/cuda-downloads`n或指定 -CudaPath。"
}
Info "CUDA Toolkit: $CudaPath"

if ($Jobs -le 0) { $Jobs = [Environment]::ProcessorCount }

# ---- 2) 下载 GROMACS 源码 ----
$work = Join-Path $OutDir "work"
New-Item -ItemType Directory -Force -Path $work | Out-Null
$tgz = Join-Path $work "gromacs-$Version.tar.gz"
$urls = @()
if ($SourceUrl) { $urls += $SourceUrl }
$urls += @(
    "https://ftp.gromacs.org/gromacs/gromacs-$Version.tar.gz",
    "https://mirrors.tuna.tsinghua.edu.cn/gromacs/gromacs-$Version.tar.gz"
)
if (-not (Test-Path $tgz)) {
    $ok = $false
    foreach ($u in $urls) {
        Info "下载 $u"
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $u -OutFile $tgz -UseBasicParsing -TimeoutSec 600
            $ok = $true; break
        } catch { Write-Host "  下载失败：$($_.Exception.Message)" -ForegroundColor Yellow }
    }
    if (-not $ok) { Fail "源码下载失败（官方与镜像均不可达）。可手动下载后放到 $tgz" }
}

$src = Join-Path $work "gromacs-$Version"
if (-not (Test-Path $src)) {
    Info "解压源码…"
    tar -xzf $tgz -C $work
    if (-not (Test-Path $src)) { Fail "解压后找不到 $src" }
}

# ---- 3) CMake 配置 + 编译 + 安装 ----
$buildDir = Join-Path $work "build-$Simd"
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
$prefix = Join-Path $OutDir "gromacs-$Version-cuda-win64-$Simd"

Info "CMake 配置（GPU=CUDA, SIMD=$Simd, FFT=内置 fftpack）…"
$cmakeArgs = @(
    "-S", $src, "-B", $buildDir,
    "-G", "Visual Studio 17 2022", "-A", "x64",
    "-DCMAKE_INSTALL_PREFIX=$prefix",
    "-DCMAKE_BUILD_TYPE=Release",
    "-DGMX_GPU=CUDA",
    "-DCUDAToolkit_ROOT=$CudaPath",
    "-DGMX_SIMD=$Simd",
    "-DGMX_FFT_LIBRARY=fftpack",
    "-DGMX_MPI=OFF", "-DGMX_DOUBLE=OFF",
    "-DGMX_BUILD_HELP=OFF", "-DGMX_BUILD_MANUAL=OFF",
    "-DGMX_X11=OFF", "-DREGRESSIONTEST_DOWNLOAD=OFF"
)
# VS 生成器下 CMAKE_BUILD_TYPE 无效，安装时用 --config Release
& cmake @cmakeArgs
if ($LASTEXITCODE -ne 0) { Fail "CMake 配置失败（检查 CUDA/MSVC 版本兼容性）" }

Info "编译（$Jobs 并行，约 10-30 分钟）…"
& cmake --build $buildDir --config Release --parallel $Jobs
if ($LASTEXITCODE -ne 0) { Fail "编译失败" }

Info "安装到 $prefix …"
& cmake --install $buildDir --config Release
if ($LASTEXITCODE -ne 0) { Fail "安装失败" }

# ---- 4) 收拢 CUDA 运行时 DLL（目标机只需要这些，不需要整套 Toolkit）----
$binDir = Join-Path $prefix "bin"
$cudaBin = Join-Path $CudaPath "bin"
$dllPatterns = @("cudart64_*.dll", "cufft64_*.dll", "cublas64_*.dll", "nvml.dll")
foreach ($pat in $dllPatterns) {
    Get-ChildItem -Path $cudaBin -Filter $pat -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item $_.FullName $binDir -Force
        Info "随包 DLL: $($_.Name)"
    }
}

# ---- 5) LGPL 合规：随包附许可与源码获取说明 ----
$notice = Join-Path $OutDir "THIRD_PARTY_NOTICE.txt"
@(
    "GROMACS $Version (CUDA build, $Simd) 由肽省心 (PepEase) 随产品分发。"
    "许可：GNU Lesser General Public License v3.0 (LGPL-3.0)。"
    "源码：https://ftp.gromacs.org/gromacs/gromacs-$Version.tar.gz"
    "本构建的编译配置：GMX_GPU=CUDA / GMX_SIMD=$Simd / GMX_FFT_LIBRARY=fftpack / MPI=OFF。"
    "修改：未修改 GROMACS 源码（仅按上述参数编译）。"
    "LGPL 全文：https://www.gnu.org/licenses/lgpl-3.0.html"
) | Set-Content -Path $notice -Encoding UTF8

Write-Host ""
Write-Host "==== 完成 ====" -ForegroundColor Green
Write-Host "产物目录：$prefix\bin"
Write-Host "下一步：把 bin\ 内容放进安装器 runtime/envs/md/bin.CUDA_$Simd/"
Write-Host "（mdplatform/gmx.py 在有 NVIDIA 驱动的机器上会自动优先选择该目录；"
Write-Host "  无 GPU 机器自动回退 CPU 构建。请在一台真 N 卡机器上验证 GPU 卸载。）"
Write-Host "验证命令：gmx.exe -version  →  应显示 GPU support: CUDA"
