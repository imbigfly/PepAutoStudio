# =====================================================================
# build_gromacs_win.ps1 —— Windows 原生 GROMACS 自动构建（v2.0）
#
# 全自动：缺编译器就静默装 VS Build Tools；需要 GPU 时缺 CUDA Toolkit 也静默装；
# 需要 REMD 时缺 MS-MPI 也静默装。调用方（upgrade_from_wsl.ps1）已处理提权。
#
# 四种产物（setup_native.ps1 按目录名自动装进运行环境）：
#   gromacs-<v>-cuda-win64-<SIMD>      → bin.CUDA_<SIMD>       GPU 普通
#   gromacs-<v>-cuda-mpi-win64-<SIMD>  → bin.MPI_CUDA_<SIMD>   GPU + REMD
#   gromacs-<v>-cpu-win64-<SIMD>       → bin.<SIMD>            纯 CPU
#   gromacs-<v>-cpu-mpi-win64-<SIMD>   → bin.MPI_<SIMD>        纯 CPU + REMD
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
    [switch]$Mpi,
    # 纯 CPU 构建（不装 CUDA、GMX_GPU=OFF）。无 NVIDIA 显卡的机器走这条。
    [switch]$Cpu
)

$ErrorActionPreference = "Stop"
function Info($m) { Write-Host "[GPU构建] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[GPU构建] [完成] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[GPU构建] [注意] $m" -ForegroundColor Yellow }
function Fail($m) { Write-Host "[GPU构建] [失败] $m" -ForegroundColor Red; throw $m }

# ---------------------------------------------------------------- 工具函数
function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = New-Object Security.Principal.WindowsPrincipal($id)
    return $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Download-File($url, $dest) {
    # 已下载过就跳过：重跑脚本时不重复下 2-4GB（客户网络往往不快）
    if (Test-Path $dest) {
        Ok "已下载过，跳过：$(Split-Path $dest -Leaf)"
        return
    }
    Info "下载 $url"
    $tmp = "$dest.part"
    if (Test-Path $tmp) { Remove-Item $tmp -Force }
    # curl.exe（Win10 1803+ 自带）有进度条，避免大文件下载时窗口像死机
    $curl = Join-Path $env:SystemRoot "System32\curl.exe"
    if (Test-Path $curl) {
        & $curl -L --fail --retry 3 --progress-bar --connect-timeout 30 -o $tmp $url
        if ($LASTEXITCODE -ne 0) { throw "下载失败（curl 退出码 $LASTEXITCODE）：$url" }
    } else {
        # 兜底：老系统没有 curl 时用 Invoke-WebRequest
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = "Continue"
        Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing -TimeoutSec 3600
    }
    Move-Item $tmp $dest -Force
}

function Download-Any($urls, $dest, $label) {
    # 多地址依次回退（官方 → 镜像）。返回成功下载的 url；全失败抛错。
    foreach ($u in $urls) {
        try {
            Download-File $u $dest
            return $u
        } catch {
            Warn "$label 源不可用：$u"
            Warn "  原因：$($_.Exception.Message)"
        }
    }
    throw "$label 所有下载源均失败（已试 $($urls.Count) 个地址）"
}

function Start-AndWait($exe, $argList, $label) {
    # 启动静默安装并定时报时：这些安装器本身不输出，窗口不动会让人以为卡死。
    Info "$label 开始（安装器静默运行、不输出内容属正常，下面会定时报时）…"
    $p = Start-Process $exe -ArgumentList $argList -PassThru
    $t0 = Get-Date
    while (-not $p.HasExited) {
        Start-Sleep -Seconds 15
        $p.Refresh()
        if (-not $p.HasExited) {
            $span = (Get-Date) - $t0
            Write-Host ("      … 已运行 {0} 分 {1} 秒（仍在安装，请勿关闭窗口）" -f
                [int]$span.TotalMinutes, [int]($span.TotalSeconds % 60)) -ForegroundColor DarkGray
        }
    }
    return $p.ExitCode
}

# ---- 权限体检：静默安装编译器/CUDA/MS-MPI 必须有管理员权限 ----
if (-not (Test-Admin)) {
    Fail "安装 GPU 编译组件需要管理员权限。请重新双击「一键升级.cmd」，并在弹窗中点【是】。"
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
    Info "未检测到 C++ 编译器 → 自动安装 VS Build Tools（先下引导器，再下组件，共约 3-4GB）…"
    $bt = "$env:TEMP\vs_BuildTools.exe"
    Download-File "https://aka.ms/vs/17/release/vs_BuildTools.exe" $bt
    $code = Start-AndWait $bt @("--quiet", "--wait", "--norestart",
        "--add", "Microsoft.VisualStudio.Workload.VCTools", "--includeRecommended") `
        "VS Build Tools 安装"
    # 0=成功，3010=成功但需重启（这里不重启也能继续编译）
    if ($code -ne 0 -and $code -ne 3010) {
        Fail "VS Build Tools 安装失败（退出码 $code）。重跑本脚本可重试。"
    }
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
$cuda = $null
if (-not $Cpu) { $cuda = Find-CudaRoot }
if ($Cpu) {
    Info "纯 CPU 构建：跳过 CUDA Toolkit"
} elseif ($cuda) {
    Ok "CUDA Toolkit 已就绪：$cuda"
} else {
    Info "未检测到 CUDA Toolkit → 自动下载并静默安装（下载约 3.3GB，安装 10-20 分钟）…"
    # 官方地址规则：/cuda/<主.次.补丁>/local_installers/cuda_<主.次.补丁>_<驱动版本>_windows.exe
    # 文件名带 NVIDIA 驱动版本号，没有稳定规律 → 内置已验证的候选，逐个试。
    $cudaExe = "$env:TEMP\cuda_setup.exe"
    $cudaUrls = @()
    if ($CudaVersion -eq "12.8") {
        $cudaUrls = @(
            "https://developer.download.nvidia.com/compute/cuda/12.8.0/local_installers/cuda_12.8.0_571.96_windows.exe",
            "https://developer.download.nvidia.com/compute/cuda/12.8.1/local_installers/cuda_12.8.1_572.61_windows.exe"
        )
    } else {
        # 其他版本：按官方常见命名尝试（客户机默认走 12.8，这里是兜底）
        $cudaUrls = @(
            "https://developer.download.nvidia.com/compute/cuda/${CudaVersion}.0/local_installers/cuda_${CudaVersion}.0_windows.exe"
        )
    }
    Download-Any $cudaUrls $cudaExe "CUDA Toolkit 安装包" | Out-Null

    # 静默安装的组件名是「组件_主.次」（官方文档：nvcc_12.8 cudart_12.8 …），
    # 不是 cuda_12.8 —— 传错组件名安装器会以退出码 1 失败（客户实测）。
    # 我们只需要编译/运行 GROMACS 的最小集合：nvcc + 运行时 + cuFFT + cuBLAS。
    $cv = $CudaVersion
    $sizeGB = [math]::Round((Get-Item $cudaExe).Length / 1GB, 1)
    Info "安装包已就绪（$sizeGB GB）"
    $attempts = @(
        @{ Label = "工具链组件（nvcc/cudart/cufft/cublas）"
           Args  = @("-s", "nvcc_$cv", "cudart_$cv", "cufft_$cv", "cublas_$cv") },
        @{ Label = "默认组件集（兜底）"
           Args  = @("-s") }
    )
    $installed = $false
    foreach ($a in $attempts) {
        if ($a.Args.Count -eq 1) {
            Warn "兜底方式会安装全部组件（含显卡驱动，通常安全但更耗时）"
        }
        $code = Start-AndWait $cudaExe $a.Args ("CUDA Toolkit 安装 · " + $a.Label)
        # 退出码仅供参考：NVIDIA 安装器个别版本成功也返回非 0，以 nvcc 是否落地为准
        $cuda = Find-CudaRoot
        if ($cuda) {
            Ok "CUDA Toolkit 安装完成（退出码 $code）：$cuda"
            $installed = $true
            break
        }
        Warn "$($a.Label) 未成功（退出码 $code），尝试下一种方式…"
    }
    if (-not $installed) {
        Fail "CUDA Toolkit 安装失败（已试 $($attempts.Count) 种方式）。重跑本脚本可重试。"
    }
}
if ($cuda) { $env:CUDA_PATH = $cuda }

# ---- 2.5) MS-MPI（仅 -Mpi：REMD 的 -multidir 需要外部 MPI）----
if ($Mpi) {
    $mpiBin = "C:\Program Files\Microsoft MPI\Bin"
    $mpiInc = "C:\Program Files (x86)\Microsoft SDKs\MPI\Include"
    $mpiLib = "C:\Program Files (x86)\Microsoft SDKs\MPI\Lib\x64"
    if ((Test-Path "$mpiBin\mpiexec.exe") -and (Test-Path "$mpiInc\mpi.h")) {
        Ok "MS-MPI 已就绪：$mpiBin"
    } else {
        Info "未检测到 MS-MPI → 自动下载并静默安装（运行时 + SDK，约 30MB）…"
        # 官方渠道：github.com/microsoft/Microsoft-MPI/releases（已核对 v10.1.1）
        # 国内直连 GitHub release 常 302/超时，优先走加速镜像，GitHub 作回退。
        $msmpiVer = "v10.1.1"
        $setup = "$env:TEMP\msmpisetup.exe"
        $sdk = "$env:TEMP\msmpisdk.msi"
        $gh = "github.com/microsoft/Microsoft-MPI/releases/download/$msmpiVer"
        Download-Any @(
            "https://ghfast.top/https://$gh/msmpisetup.exe",
            "https://gh-proxy.com/https://$gh/msmpisetup.exe",
            "https://$gh/msmpisetup.exe"
        ) $setup "MS-MPI 运行时" | Out-Null
        Download-Any @(
            "https://ghfast.top/https://$gh/msmpisdk.msi",
            "https://gh-proxy.com/https://$gh/msmpisdk.msi",
            "https://$gh/msmpisdk.msi"
        ) $sdk "MS-MPI SDK" | Out-Null
        $code = Start-AndWait $setup @("/unattend") "MS-MPI 运行时安装"
        if ($code -ne 0) { Fail "MS-MPI 运行时安装失败（退出码 $code）" }
        $code = Start-AndWait "msiexec.exe" @("/i", "`"$sdk`"", "/qn", "/norestart") "MS-MPI SDK 安装"
        if ($code -ne 0) { Fail "MS-MPI SDK 安装失败（退出码 $code）" }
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
    "https://github.com/gromacs/gromacs/archive/refs/tags/v$Version.tar.gz",
    "https://ghfast.top/https://github.com/gromacs/gromacs/archive/refs/tags/v$Version.tar.gz"
)
if (-not (Test-Path $tgz)) {
    Download-Any $urls $tgz "GROMACS 源码" | Out-Null
}
$src = Join-Path $work "gromacs-$Version"
if (-not (Test-Path $src)) {
    Info "解压源码…"
    tar -xzf $tgz -C $work
    if (-not (Test-Path $src)) {
        # 不同来源（ftp vs GitHub archive）解压出的顶层目录名可能略有差异
        $cand = Get-ChildItem $work -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like "gromacs-*" -and $_.Name -notlike "build-*" } |
            Select-Object -First 1
        if ($cand) { $src = $cand.FullName }
        else { Fail "解压后找不到 GROMACS 源码目录（$work）" }
    }
}

# ---- 5) 编译 + 安装 ----
# 先算好名字/开关再做拼接：PowerShell 5.1 对原生命令参数里的 $(if …)
# 子表达式解析不稳，宁可多两行变量。
$mpiTag = ""
$mpiFlag = "OFF"
$mpiLabel = "OFF"
if ($Mpi) { $mpiTag = "mpi-"; $mpiFlag = "ON"; $mpiLabel = "MS-MPI" }
$gpuTag = "cuda"
$gpuLabel = "CUDA"
if ($Cpu) { $gpuTag = "cpu"; $gpuLabel = "OFF(CPU)" }
$buildDir = Join-Path $work ("build-" + $gpuTag + "-" + $mpiTag + $Simd)
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
# 目录命名约定（gmx.py 据此挑选）：
#   gromacs-<v>-cuda-win64-<SIMD>      → bin.CUDA_<SIMD>      （GPU 普通）
#   gromacs-<v>-cuda-mpi-win64-<SIMD>  → bin.MPI_CUDA_<SIMD>  （GPU + REMD）
#   gromacs-<v>-cpu-win64-<SIMD>       → bin.<SIMD>           （纯 CPU）
#   gromacs-<v>-cpu-mpi-win64-<SIMD>   → bin.MPI_<SIMD>       （纯 CPU + REMD）
$prefix = Join-Path $OutDir ("gromacs-$Version-" + $gpuTag + "-" + $mpiTag + "win64-$Simd")
Info "CMake 配置（GPU=$gpuLabel, SIMD=$Simd, MPI=$mpiLabel）…"
# 关键：PowerShell 对「-参数=$变量」形式不做变量展开（实测），
# 必须先用双引号构造数组再 splat，否则 cmake 收到字面量 "$Simd"。
$cmakeArgs = @(
    "-S", $src, "-B", $buildDir,
    "-G", "Visual Studio 17 2022", "-A", "x64",
    "-DCMAKE_INSTALL_PREFIX=$prefix",
    "-DGMX_SIMD=$Simd",
    "-DGMX_FFT_LIBRARY=fftpack",
    "-DGMX_MPI=$mpiFlag",
    "-DGMX_DOUBLE=OFF",
    "-DGMX_BUILD_HELP=OFF",
    "-DGMX_BUILD_MANUAL=OFF",
    "-DGMX_X11=OFF",
    "-DREGRESSIONTEST_DOWNLOAD=OFF"
)
if ($Cpu) {
    $cmakeArgs += "-DGMX_GPU=OFF"
} else {
    $cmakeArgs += @("-DGMX_GPU=CUDA", "-DCUDAToolkit_ROOT=$cuda")
}
& $cmake @cmakeArgs
if ($LASTEXITCODE -ne 0) { Fail "CMake 配置失败" }
Info "编译（$Jobs 并行，20-60 分钟，别关窗口）…"
& $cmake --build $buildDir --config Release --parallel $Jobs
if ($LASTEXITCODE -ne 0) { Fail "编译失败" }
Info "安装…"
& $cmake --install $buildDir --config Release
if ($LASTEXITCODE -ne 0) { Fail "安装失败" }

# ---- 6) 收拢 CUDA 运行时 DLL + LGPL 声明 ----
$binDir = Join-Path $prefix "bin"
if (-not $Cpu) {
    foreach ($pat in @("cudart64_*.dll", "cufft64_*.dll", "cublas64_*.dll", "nvml.dll")) {
        Get-ChildItem "$cuda\bin" -Filter $pat -ErrorAction SilentlyContinue | ForEach-Object {
            Copy-Item $_.FullName $binDir -Force
        }
    }
}
@(
    "GROMACS $Version (GPU=$gpuLabel, SIMD=$Simd, MPI=$mpiLabel) 由肽省心 (PepEase) 随产品分发。"
    "许可：GNU LGPL v3.0。源码：https://ftp.gromacs.org/gromacs/gromacs-$Version.tar.gz"
    "编译配置：GMX_GPU=$gpuLabel / GMX_SIMD=$Simd / GMX_FFT_LIBRARY=fftpack / GMX_MPI=$mpiLabel。未修改源码。"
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
        if ($Cpu) {
            if ($vout -match "GPU support:\s*disabled|GPU support:\s*no") {
                Ok "自检通过：$gmx（纯 CPU 构建）"
            } else {
                Ok "产物就绪：$gmx（请核对 -version 的 GPU support 行）"
            }
        } elseif ($vout -match "CUDA") {
            Ok "自检通过：$gmx（含 CUDA 支持）"
        } else {
            Ok "产物就绪：$gmx（-version 未见 CUDA 字样，请人工复核）"
        }
    }
} else { Fail "编译完成但未找到 $gmxName：$binDir" }
