# =====================================================================
# build_gromacs_win.ps1 —— Windows CUDA 版 GROMACS 自动构建（v2.0）
#
# 全自动：缺编译器就静默装 VS Build Tools，缺 CUDA Toolkit 就静默装，
# 然后下载源码编译。调用方（upgrade_from_wsl.ps1）已处理管理员提权。
#
# 产物：$OutDir\gromacs-<版本>-cuda-win64-<SIMD>\bin\
#       （setup_native.ps1 自动检测该目录并装进运行环境）
# =====================================================================
param(
    [string]$Version = "2026.3",
    [ValidateSet("AVX2_256", "AVX_512", "SSE2")]
    [string]$Simd = "AVX2_256",
    [string]$OutDir = "$PSScriptRoot\build_gmx",
    [string]$SourceUrl = "",
    [string]$CudaVersion = "12.8",
    [string]$CudaPath = "",
    [int]$Jobs = 0,
    # REMD（副本交换）需要 -multidir，必须外部 MPI：Windows 用 MS-MPI。
    # 加上 -Mpi 会先自动装 MS-MPI（运行时+SDK），再编译 MPI 版 GROMACS。
    [switch]$Mpi
)

$ErrorActionPreference = "Stop"
function Info($m) { Write-Host "[GPU构建] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[GPU构建] [完成] $m" -ForegroundColor Green }
function Fail($m) { Write-Host "[GPU构建] [失败] $m" -ForegroundColor Red; throw $m }

function Download-File($url, $dest) {
    Info "下载 $url"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing -TimeoutSec 3600
}

# ---- 磁盘空间体检（系统盘 + 输出盘各需 ≥ 20GB）----
foreach ($d in @("C", $OutDir.Substring(0, 1))) {
    $free = (Get-PSDrive $d -ErrorAction SilentlyContinue).Free
    if ($free -and $free -lt 20GB) {
        Fail "${d}: 盘剩余空间不足 20GB（编译组件 + 源码需要约 25GB）。请清理后重跑。"
    }
}

# ---- 1) C++ 编译器：缺就静默装 VS Build Tools ----
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
function Find-Msvc {
    if (-not (Test-Path $vswhere)) { return $null }
    return & $vswhere -latest -products * `
        -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
        -property installationPath
}
$msvc = Find-Msvc
if ($msvc) {
    Ok "C++ 编译器已就绪：$msvc"
} else {
    Info "未检测到 C++ 编译器 → 自动安装 VS Build Tools（静默，下载约 2.5GB，10-20 分钟）…"
    $bt = "$env:TEMP\vs_BuildTools.exe"
    Download-File "https://aka.ms/vs/17/release/vs_BuildTools.exe" $bt
    $p = Start-Process $bt -Wait -PassThru -ArgumentList `
        "--quiet", "--wait", "--norestart", "--nocache", `
        "--add", "Microsoft.VisualStudio.Workload.VCTools", "--includeRecommended"
    if ($p.ExitCode -ne 0) { Fail "VS Build Tools 安装失败（退出码 $($p.ExitCode)）。重跑本脚本可重试。" }
    $msvc = Find-Msvc
    if (-not $msvc) { Fail "VS Build Tools 装完仍找不到 MSVC。重跑本脚本可重试。" }
    Ok "VS Build Tools 安装完成：$msvc"
}

# ---- 2) CUDA Toolkit：缺就静默装（只装工具链，不动显卡驱动）----
function Find-CudaRoot {
    if ($CudaPath -and (Test-Path "$CudaPath\bin\nvcc.exe")) { return $CudaPath }
    $root = "C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"
    $dirs = Get-ChildItem $root -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending
    foreach ($d in $dirs) {
        if (Test-Path (Join-Path $d.FullName "bin\nvcc.exe")) { return $d.FullName }
    }
    return $null
}
$cuda = Find-CudaRoot
if ($cuda) {
    Ok "CUDA Toolkit 已就绪：$cuda"
} else {
    Info "未检测到 CUDA Toolkit → 自动下载并静默安装（约 4GB，10-15 分钟）…"
    $exe = "$env:TEMP\cuda_${CudaVersion}_setup.exe"
    $url = "https://developer.download.nvidia.com/compute/cuda/$CudaVersion/local_installers/cuda_${CudaVersion}_571.96_windows.exe"
    Download-File $url $exe
    # -s cuda_<版本> 只装工具链；显卡驱动客户机上已有（老版本就在用）
    $p = Start-Process $exe -Wait -PassThru -ArgumentList "-s", "cuda_$CudaVersion"
    if ($p.ExitCode -ne 0) { Fail "CUDA Toolkit 安装失败（退出码 $($p.ExitCode)）。重跑本脚本可重试。" }
    $cuda = Find-CudaRoot
    if (-not $cuda) { Fail "CUDA 装完仍找不到 nvcc。重跑本脚本可重试。" }
    Ok "CUDA Toolkit 安装完成：$cuda"
}
$env:CUDA_PATH = $cuda

# ---- 2.5) MS-MPI（仅 -Mpi：REMD 的 -multidir 需要外部 MPI）----
if ($Mpi) {
    $mpiBin = "C:\Program Files\Microsoft MPI\Bin"
    $mpiInc = "C:\Program Files (x86)\Microsoft SDKs\MPI\Include"
    $mpiLib = "C:\Program Files (x86)\Microsoft SDKs\MPI\Lib\x64"
    if ((Test-Path "$mpiBin\mpiexec.exe") -and (Test-Path "$mpiInc\mpi.h")) {
        Ok "MS-MPI 已就绪：$mpiBin"
    } else {
        Info "未检测到 MS-MPI → 自动下载并静默安装（运行时 + SDK，约 300MB）…"
        # 官方发布页：github.com/microsoft/Microsoft-MPI/releases
        $msmpiVer = "v10.1.12498.18"
        $setup = "$env:TEMP\msmpisetup.exe"
        $sdk = "$env:TEMP\msmpisdk.msi"
        Download-File "https://github.com/microsoft/Microsoft-MPI/releases/download/$msmpiVer/msmpisetup.exe" $setup
        Download-File "https://github.com/microsoft/Microsoft-MPI/releases/download/$msmpiVer/msmpisdk.msi" $sdk
        $p = Start-Process $setup -Wait -PassThru -ArgumentList "/unattend"
        if ($p.ExitCode -ne 0) { Fail "MS-MPI 运行时安装失败（退出码 $($p.ExitCode)）" }
        $p = Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/i", "`"$sdk`"", "/qn", "/norestart"
        if ($p.ExitCode -ne 0) { Fail "MS-MPI SDK 安装失败（退出码 $($p.ExitCode)）" }
        if (-not (Test-Path "$mpiBin\mpiexec.exe")) { Fail "MS-MPI 装完仍找不到 mpiexec" }
        Ok "MS-MPI 安装完成：$mpiBin"
    }
    # CMake 的 FindMPI 认这两个环境变量来定位 MS-MPI
    $env:MSMPI_INC = $mpiInc
    $env:MSMPI_LIB64 = $mpiLib
    $env:PATH = "$mpiBin;$env:PATH"
}

# ---- 3) cmake（VS Build Tools 自带；也在常见位置找）----
function Find-Cmake {
    $c = Get-Command cmake -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $globs = @(
        "C:\Program Files\CMake\bin\cmake.exe",
        "${env:ProgramFiles(x86)}\Microsoft Visual Studio\*\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe",
        "${env:ProgramFiles}\Microsoft Visual Studio\*\*\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe",
        "${env:ProgramFiles(x86)}\Microsoft Visual Studio\*\*\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
    )
    foreach ($g in $globs) {
        $hit = Get-Item $g -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}
$cmake = Find-Cmake
if (-not $cmake) { Fail "找不到 cmake（VS Build Tools 应自带；重跑本脚本或手动装 CMake）" }
Ok "cmake：$cmake"

if ($Jobs -le 0) { $Jobs = [Environment]::ProcessorCount }

# ---- 4) 下载 GROMACS 源码 ----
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
        Info "下载源码 $u"
        try { Download-File $u $tgz; $ok = $true; break }
        catch { Write-Host "  下载失败：$($_.Exception.Message)" -ForegroundColor Yellow }
    }
    if (-not $ok) { Fail "源码下载失败。重跑本脚本可重试。" }
}
$src = Join-Path $work "gromacs-$Version"
if (-not (Test-Path $src)) {
    Info "解压源码…"
    tar -xzf $tgz -C $work
    if (-not (Test-Path $src)) { Fail "解压后找不到 $src" }
}

# ---- 5) 编译 + 安装 ----
# 先算好名字/开关再做拼接：PowerShell 5.1 对原生命令参数里的 $(if …)
# 子表达式解析不稳，宁可多两行变量。
$mpiTag = ""
$mpiFlag = "OFF"
$mpiLabel = "OFF"
if ($Mpi) { $mpiTag = "mpi-"; $mpiFlag = "ON"; $mpiLabel = "MS-MPI" }
$buildDir = Join-Path $work ("build-" + $mpiTag + $Simd)
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
# 目录命名约定（gmx.py 据此挑选）：
#   普通构建 → gromacs-<v>-cuda-win64-<SIMD>      （部署为 bin.CUDA_<SIMD>）
#   MPI 构建 → gromacs-<v>-cuda-mpi-win64-<SIMD>  （部署为 bin.MPI_CUDA_<SIMD>）
$prefix = Join-Path $OutDir ("gromacs-$Version-cuda-" + $mpiTag + "win64-$Simd")
Info "CMake 配置（GPU=CUDA, SIMD=$Simd, MPI=$mpiLabel）…"
& $cmake -S $src -B $buildDir -G "Visual Studio 17 2022" -A x64 `
    -DCMAKE_INSTALL_PREFIX=$prefix -DGMX_GPU=CUDA -DCUDAToolkit_ROOT=$cuda `
    -DGMX_SIMD=$Simd -DGMX_FFT_LIBRARY=fftpack `
    -DGMX_MPI=$mpiFlag -DGMX_DOUBLE=OFF `
    -DGMX_BUILD_HELP=OFF -DGMX_BUILD_MANUAL=OFF -DGMX_X11=OFF `
    -DREGRESSIONTEST_DOWNLOAD=OFF
if ($LASTEXITCODE -ne 0) { Fail "CMake 配置失败" }
Info "编译（$Jobs 并行，20-60 分钟，别关窗口）…"
& $cmake --build $buildDir --config Release --parallel $Jobs
if ($LASTEXITCODE -ne 0) { Fail "编译失败" }
Info "安装…"
& $cmake --install $buildDir --config Release
if ($LASTEXITCODE -ne 0) { Fail "安装失败" }

# ---- 6) 收拢 CUDA 运行时 DLL + LGPL 声明 ----
$binDir = Join-Path $prefix "bin"
foreach ($pat in @("cudart64_*.dll", "cufft64_*.dll", "cublas64_*.dll", "nvml.dll")) {
    Get-ChildItem "$cuda\bin" -Filter $pat -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item $_.FullName $binDir -Force
    }
}
@(
    "GROMACS $Version (CUDA build, $Simd, MPI=$mpiLabel) 由肽省心 (PepEase) 随产品分发。"
    "许可：GNU LGPL v3.0。源码：https://ftp.gromacs.org/gromacs/gromacs-$Version.tar.gz"
    "编译配置：GMX_GPU=CUDA / GMX_SIMD=$Simd / GMX_FFT_LIBRARY=fftpack / GMX_MPI=$mpiLabel。未修改源码。"
) | Set-Content -Path (Join-Path $OutDir "THIRD_PARTY_NOTICE.txt") -Encoding UTF8

$gmxName = if ($Mpi) { "gmx_mpi.exe" } else { "gmx.exe" }
$gmx = Join-Path $binDir $gmxName
if (Test-Path $gmx) {
    if ($Mpi) {
        # MPI 版自检：mpiexec 起 1 个 rank 也应能跑通，并报告 MPI library 不是 thread_mpi
        $vout = & mpiexec -n 1 $gmx -version 2>&1 | Out-String
        if ($vout -match "MPI library" -and $vout -notmatch "thread_mpi") {
            Ok "自检通过：$gmx（外部 MPI 就绪，REMD 可用）"
        } else {
            Warn "MPI 自检输出未见外部 MPI 字样，请人工复核：`n$vout"
        }
    } else {
        $vout = & $gmx -version 2>&1 | Out-String
        if ($vout -match "CUDA") { Ok "自检通过：$gmx（含 CUDA 支持）" }
        else { Ok "产物就绪：$gmx（-version 未见 CUDA 字样，请人工复核）" }
    }
} else { Fail "编译完成但未找到 $gmxName：$binDir" }
