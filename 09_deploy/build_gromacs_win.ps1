# =====================================================================
# build_gromacs_win.ps1 —— Windows 原生 GROMACS 自动构建（v2.0）
#
# 全自动：缺编译器就静默装 VS Build Tools；需要 GPU 时缺 CUDA Toolkit 也静默装。
# 调用方（upgrade_from_wsl.ps1）已处理提权。
# 注意：Windows 原生不支持 REMD（MS-MPI 只有 MPI 2.0，GROMACS 要 3.0+），
#       -Mpi 会立刻报错退出，不会浪费时间编译。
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
    # 仅用于给出明确的"不支持"报错（Windows 上 MPI 3.0+ 不可得）。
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

# REMD（-multidir）需要外部 MPI 3.0+；Windows 上唯一可用的 MS-MPI 只有 MPI 2.0，
# GROMACS 配置阶段会直接拒绝（客户实测）。与其白等一小时编译，不如立刻说清楚。
if ($Mpi) {
    Fail ("Windows 原生不支持 REMD：GROMACS 要求 MPI 3.0+，而微软 MS-MPI 只实现到 2.0。" +
          "REMD 请在 Linux / WSL 环境运行；或关闭 REMD 改用多拷贝模式。")
}

# ---- 权限体检：只有「确实要静默安装编译器/CUDA」时才需要管理员 ----
# 机器上已经装好 VS Build Tools + CUDA 时，编译只是写 OutDir，普通用户即可；
# 无差别要求管理员会让已具备环境的机器白白卡在 UAC 上。
function Assert-Admin($why) {
    if (-not (Test-Admin)) {
        Fail "需要管理员权限：$why。请以管理员身份重新运行本脚本（或双击「一键升级.cmd」并在弹窗中点【是】）。"
    }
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
    Assert-Admin "安装 VS Build Tools"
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
    Assert-Admin "安装 CUDA Toolkit"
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
        # 注意必须带 *_dev（开发组件）：只装 cufft_/cublas_ 会得到运行时 DLL，
        # 但没有 cufft.h / cufft.lib，CMake 生成阶段会报
        # "links to CUDA::cufft but the target was not found"（实测）。
        @{ Label = "工具链组件（nvcc/cudart/cufft_dev/cublas_dev/profiler + VS 集成）"
           Args  = @("-s", "nvcc_$cv", "cudart_$cv", "cufft_$cv", "cufft_dev_$cv",
                     "cublas_$cv", "cublas_dev_$cv", "cuda_profiler_api_$cv",
                     "visual_studio_integration_$cv") },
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

# ---- 2.5) CUDA 开发组件体检（只装运行时的机器在这里就说清楚）----
# 常见情况：CUDA 是随驱动/其他软件装的「运行时」组件，bin 里有 cufft64_*.dll，
# 但没有 include\cufft.h 与 lib\x64\cufft.lib。配置能走到生成阶段才报
# CUDA::cufft 找不到，浪费十几分钟。这里提前判掉并给出补装方法。
if ($cuda -and -not $Cpu) {
    $missingDev = @()
    foreach ($h in @("include\cuda_runtime.h", "include\cuda_profiler_api.h",
                     "include\cufft.h", "lib\x64\cufft.lib")) {
        if (-not (Test-Path (Join-Path $cuda $h))) { $missingDev += $h }
    }
    if ($missingDev.Count -gt 0) {
        Warn ("CUDA Toolkit 缺少开发组件：" + ($missingDev -join "、"))
        Warn "  原因：只装了运行时（cufft_$CudaVersion），没装开发包（cufft_dev_$CudaVersion 等）。"
        Warn "  处理：重跑 CUDA 安装器，勾选 CUDA → Development（CUFFT / CUDA Runtime / Profiler API）；"
        Warn "        或用 -CudaPath 指向一份装全的 CUDA Toolkit。"
        Fail "CUDA 开发组件缺失，无法编译 GPU 版 GROMACS"
    }
}

# ---- 2.4) CUDA 与 Visual Studio 的集成文件（"No CUDA toolset found" 的根因）----
# CMake 用 VS 生成器时，CUDA 是作为 MSBuild 的"构建自定义"接入的；这套文件来自
# CUDA 的 visual_studio_integration 组件。BuildTools 上常缺（客户实测），
# 缺了 CMake 就报 No CUDA toolset found。这里主动补齐并校验。
function Install-CudaVsIntegration($cudaRoot, $vsRoot, $cudaVer) {
    $extras = Join-Path $cudaRoot "extras\visual_studio_integration\MSBuildExtensions"
    if (-not (Test-Path $extras)) {
        Warn "CUDA 安装里没有 MSBuildExtensions（未装 visual_studio_integration 组件）：$extras"
        return $false
    }
    $short = $cudaVer
    if ($short -match '^(\d+\.\d+)') { $short = $Matches[1] }
    $done = $false
    foreach ($vc in @("v170", "v160", "v150")) {
        $dst = Join-Path $vsRoot "MSBuild\Microsoft\VC\$vc\BuildCustomizations"
        $parent = Split-Path $dst -Parent
        if (-not (Test-Path $parent)) { continue }
        # 集成文件已存在且与 CUDA 安装里的一致：直接跳过。这既省一次复制，
        # 也让「CUDA 安装器已装好 VS 集成」的机器不必为复制 Program Files
        # 再申请管理员权限（实测客户机就是这种情况）。
        $propName = "CUDA " + $short + ".props"
        $propSrc = Join-Path $extras $propName
        $propDst = Join-Path $dst $propName
        if ((Test-Path $propDst) -and (Test-Path $propSrc)) {
            $hSrc = (Get-FileHash $propSrc -Algorithm SHA256).Hash
            $hDst = (Get-FileHash $propDst -Algorithm SHA256).Hash
            if ($hSrc -eq $hDst) {
                Ok "CUDA VS 集成已就位（内容一致，无需复制）：$dst"
                $done = $true
                continue
            }
        }
        try {
            New-Item -ItemType Directory -Force -Path $dst | Out-Null
            Copy-Item (Join-Path $extras "*") $dst -Force -Recurse
        } catch {
            Warn "复制 CUDA VS 集成失败（可能需要管理员权限）：$($_.Exception.Message)"
            continue
        }
        if (Test-Path $propDst) {
            Ok "CUDA VS 集成已就位：$dst"
            $done = $true
        }
    }
    if (-not $done) {
        Warn "没能在 $vsRoot 下找到 MSVC 的 BuildCustomizations 目录（VC 版本未识别）"
    }
    return $done
}

if ($cuda -and -not $Cpu) {
    $vsRoot = Find-Msvc
    # CUDA 已经在机器上（客户机就是这种情况）：但当初可能没装 VS 集成组件，
    # 此时用已下载的安装包"补装"这一个组件，然后自己把文件复制到位。
    $extrasProbe = Join-Path $cuda "extras\visual_studio_integration\MSBuildExtensions"
    if (-not (Test-Path $extrasProbe)) {
        $cudaExe = "$env:TEMP\cuda_setup.exe"
        if (Test-Path $cudaExe) {
            Info "补装 CUDA 的 Visual Studio 集成组件（约 1-2 分钟）…"
            $code = Start-AndWait $cudaExe @("-s", "visual_studio_integration_$CudaVersion") "CUDA VS 集成组件"
            if (-not (Test-Path $extrasProbe)) {
                Warn "补装后仍没有 MSBuildExtensions（退出码 $code）"
            }
        } else {
            Warn "CUDA 安装包已不在临时目录，无法补装 VS 集成组件"
        }
    }
    if ($vsRoot) {
        if (-not (Install-CudaVsIntegration $cuda $vsRoot $CudaVersion)) {
            Fail ("CUDA 与 Visual Studio 的集成文件缺失，CMake 无法使用 CUDA 生成器。" +
                  "请重跑本脚本（会尝试补装 visual_studio_integration），或安装完整版 " +
                  "Visual Studio 2022 后重跑。")
        }
    } else {
        Warn "没找到 VS 安装路径，跳过 CUDA 集成检查"
    }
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

# ---- 3.5) CUDA 构建的 CMake 版本约束 ----
# CMake >= 3.31 在 GMX_OPENMP=ON 时会额外 find_package(OpenMP COMPONENTS CXX CUDA)，
# 而 Windows 的 nvcc + MSVC 组合下 FindOpenMP 拿不到 OpenMP_CUDA_FLAGS，
# 配置直接失败：Could NOT find OpenMP_CUDA。GROMACS 只在 CMake>=3.31 才走这条路，
# 且要求 >=3.28 —— 所以 CUDA 构建固定用 3.30.x，保留 OpenMP、不牺牲 CPU 线程性能。
function Get-CmakeVersion($exe) {
    try {
        $line = (& $exe --version 2>$null | Select-Object -First 1)
        if ($line -match '(\d+\.\d+\.\d+)') { return [version]$Matches[1] }
    } catch { }
    return $null
}
function Get-CompatCmake($ver) {
    $toolsDir = Join-Path $OutDir "tools"
    $toolDir = Join-Path $toolsDir "cmake-$ver-windows-x86_64"
    $exe = Join-Path $toolDir "bin\cmake.exe"
    if (Test-Path $exe) { return $exe }
    $zip = Join-Path $toolsDir "cmake-$ver.zip"
    New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null
    $urls = @(
        "https://ghfast.top/https://github.com/Kitware/CMake/releases/download/v$ver/cmake-$ver-windows-x86_64.zip",
        "https://gh-proxy.com/https://github.com/Kitware/CMake/releases/download/v$ver/cmake-$ver-windows-x86_64.zip",
        "https://github.com/Kitware/CMake/releases/download/v$ver/cmake-$ver-windows-x86_64.zip"
    )
    Download-Any $urls $zip "CMake $ver" | Out-Null
    Info "解压 CMake $ver…"
    if (Test-Path $toolDir) { Remove-Item $toolDir -Recurse -Force }
    # tar.exe（Win10+ 自带 bsdtar）解 zip 比 Expand-Archive 快很多
    & tar -xf $zip -C $toolsDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $exe)) {
        Expand-Archive -Path $zip -DestinationPath $toolsDir -Force
    }
    if (-not (Test-Path $exe)) { throw "解压后找不到 cmake.exe：$exe" }
    return $exe
}
if (-not $Cpu) {
    $cmakeVer = Get-CmakeVersion $cmake
    if ($cmakeVer -and $cmakeVer -ge [version]"3.31") {
        Info "CMake $cmakeVer 在 Windows+CUDA 下无法检测 OpenMP_CUDA（上游已知限制），改用 CMake 3.30.9"
        try {
            $compat = Get-CompatCmake "3.30.9"
            $cmake = $compat
            Ok "使用 CMake 3.30.9：$cmake"
        } catch {
            Warn "CMake 3.30.9 获取失败，继续用 $cmakeVer（配置可能因 OpenMP_CUDA 失败）：$($_.Exception.Message)"
        }
    }
}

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
$mpiLabel = "OFF"   # Windows 构建恒为 OFF（REMD 不支持）
$gpuTag = "cuda"
$gpuLabel = "CUDA"
if ($Cpu) { $gpuTag = "cpu"; $gpuLabel = "OFF(CPU)" }
$buildDir = Join-Path $work ("build-" + $gpuTag + "-" + $mpiTag + $Simd)
# 每次配置用全新目录：上一次失败（如 No CUDA toolset found）的缓存会让
# 修复后的检测结果不生效，白白再失败一次。
if (Test-Path $buildDir) { Remove-Item $buildDir -Recurse -Force -ErrorAction SilentlyContinue }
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
    "-DGMX_MPI=OFF",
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
# 配置阶段：输出同时写日志文件，失败时把真正的错误行抓出来打印
# （客户反馈只看到 "Configuring incomplete" 看不到原因，无法定位）
$logDir = Join-Path $OutDir "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Invoke-Configure($argsList, $logPath) {
    if (Test-Path $logPath) { Remove-Item $logPath -Force -ErrorAction SilentlyContinue }
    # Windows PowerShell 5.1：原生命令的 stderr 一旦重定向（2>&1），就会被包成
    # ErrorRecord；脚本级 $ErrorActionPreference="Stop" 会把 CMake 的**警告**
    # 也当成致命错误中止（实测：CMakeDetermineCUDACompiler 的 warning 直接杀掉构建）。
    # 只在这次调用期间降级，退出码仍按 $LASTEXITCODE 判定。
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $cmake @argsList 2>&1 | Tee-Object -FilePath $logPath | Out-Host
        $rc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    if ($rc -ne 0) {
        Write-Host ""
        Write-Host "[GPU构建] ---- 真正的错误（自动摘录）----" -ForegroundColor Red
        $errs = Select-String -Path $logPath `
            -Pattern "CMake Error|error:|fatal error|Could NOT find|Unsupported|not supported" `
            -ErrorAction SilentlyContinue | Select-Object -First 12
        if ($errs) {
            foreach ($e in $errs) { Write-Host ("  " + $e.Line.Trim()) -ForegroundColor Red }
        } else {
            Get-Content $logPath -Tail 25 | ForEach-Object { Write-Host ("  " + $_) -ForegroundColor Red }
        }
        Write-Host "[GPU构建] 完整配置日志：$logPath" -ForegroundColor Yellow
        Write-Host "          （再失败请把这个文件发给维护者）" -ForegroundColor Yellow
        Write-Host "[GPU构建] ---------------------------------" -ForegroundColor Red
    }
    return $rc
}

$rc = Invoke-Configure $cmakeArgs (Join-Path $logDir "cmake-configure.log")
if ($rc -ne 0) {
    # 兼容重试：MSVC 比 CUDA 官方支持的版本新时，nvcc 会拒绝编译；
    # -allow-unsupported-compiler 是官方提供的开关。
    Warn "首次配置失败，尝试兼容模式（允许较新的 MSVC 版本）…"
    if (Test-Path $buildDir) { Remove-Item $buildDir -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
    $cmakeArgs2 = $cmakeArgs + @(
        "-DCMAKE_CUDA_FLAGS=-allow-unsupported-compiler",
        "-DCMAKE_CUDA_HOST_FLAGS=-allow-unsupported-compiler")
    $rc = Invoke-Configure $cmakeArgs2 (Join-Path $logDir "cmake-configure-retry.log")
    if ($rc -ne 0) {
        # 再兜底一次：显式指定 GPU 架构（auto 探测在某些新卡/新驱动组合下会失败）
        Warn "仍在失败，尝试指定 GPU 架构（native）…"
        if (Test-Path $buildDir) { Remove-Item $buildDir -Recurse -Force -ErrorAction SilentlyContinue }
        New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
        $cmakeArgs3 = $cmakeArgs2 + @("-DGMX_CUDA_ARCHITECTURES=native")
        $rc = Invoke-Configure $cmakeArgs3 (Join-Path $logDir "cmake-configure-retry2.log")
        if ($rc -ne 0) {
            Fail ("CMake 配置失败。请把下面目录里的日志文件发给维护者：" +
                  "$logDir（cmake-configure*.log）")
        }
        Ok "指定架构后配置成功"
    } else {
        Ok "兼容模式下配置成功"
    }
}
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
    # 同 Invoke-Configure：gmx 往 stderr 写的版本提示不应被当成致命错误
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($Mpi) {
            # MPI 版自检：mpiexec 起 1 个 rank 也应能跑通，并报告 MPI library 不是 thread_mpi
            $vout = & mpiexec -n 1 $gmx -version 2>&1 | Out-String
        } else {
            $vout = & $gmx -version 2>&1 | Out-String
        }
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    if ($Mpi) {
        if ($vout -match "MPI library" -and $vout -notmatch "thread_mpi") {
            Ok "自检通过：$gmx（外部 MPI 就绪，REMD 可用）"
        } else {
            Warn "MPI 自检输出未见外部 MPI 字样，请人工复核：`n$vout"
        }
    } else {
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
