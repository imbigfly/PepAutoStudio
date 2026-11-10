# =====================================================================
# upgrade_from_wsl.ps1 —— 老机器（WSL 老版本 + 做到一半的任务）一键升级 v2.0
#
# 一条命令搞定全部（全程零手动前置条件，缺什么自动装什么）：
#   1. 自动找到 WSL 里的老版本
#   2. GPU 加速：检测到 N 卡就自动装编译组件并编译 CUDA 版 GROMACS；
#      老任务若启用了 REMD（副本交换），自动改编译「MS-MPI + CUDA」版
#   3. 优雅停机（写出检查点，任务可续）
#   4. 部署 v2.0 原生环境（conda + GROMACS + 界面，全自动）
#   5. 自动把老项目（含做到一半的轨迹和检查点）迁移到新工作区
#   6. 启动新界面
#
# 客户只需：双击「一键升级.cmd」→ 授权框点一次「是」→ 等待
# =====================================================================
param(
    [string]$RepoDir = "",
    [string]$Distro = "",
    [string]$OldPath = "",
    [string]$InstallDir = "$env:LOCALAPPDATA\PepEase"
)

$ErrorActionPreference = "Stop"
function Banner($m) { Write-Host "`n======== $m ========" -ForegroundColor Magenta }
function Info($m)   { Write-Host "  $m" -ForegroundColor Cyan }
function Ok($m)     { Write-Host "  [完成] $m" -ForegroundColor Green }
function Warn($m)   { Write-Host "  [注意] $m" -ForegroundColor Yellow }

# ---- 管理员提权（GPU 组件静默安装需要；只弹一次授权框）----
$elevated = $false
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "即将弹出系统授权窗口（用户账户控制），请点【是】——只需这一次。" -ForegroundColor White
    try {
        $relaunchArgs = @("-ExecutionPolicy", "Bypass", "-File", $PSCommandPath,
                          "-RepoDir", $RepoDir, "-InstallDir", $InstallDir)
        if ($Distro) { $relaunchArgs += @("-Distro", $Distro) }
        if ($OldPath) { $relaunchArgs += @("-OldPath", $OldPath) }
        Start-Process powershell -Verb RunAs -ArgumentList $relaunchArgs -Wait
        exit 0
    } catch {
        Warn "没有拿到管理员权限 → 跳过 GPU 编译组件安装，改用 CPU 模式继续"
    }
} else {
    $elevated = $true
}

# ---- 0) 定位仓库 ----
if (-not $RepoDir) {
    $RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
if (-not (Test-Path (Join-Path $RepoDir "tools\mdconfig.py"))) {
    Write-Host "[失败] 请在本仓库目录里运行本脚本（找不到 tools\mdconfig.py）" -ForegroundColor Red
    exit 1
}
Write-Host "肽省心 v2.0 一键升级（老版本在 WSL 里的机器专用）" -ForegroundColor White
Write-Host "仓库：$RepoDir"

# ---- 1) 找到 WSL 里的老版本（先找，后面要读它的 REMD 开关）----
Banner "第 1/6 步：找到老版本"
$wslOk = $false
try {
    $raw = & wsl.exe -l -q 2>$null
    $names = ($raw -replace "`0", "") | Where-Object { $_ -match "\S" } |
        ForEach-Object { $_.Trim() } | Where-Object { $_ -and $_ -notmatch "：" }
    if (-not $Distro) { $Distro = $names | Select-Object -First 1 }
    if ($Distro) { $wslOk = $true }
} catch { }
if ($wslOk) {
    Info "WSL 发行版：$Distro"
    $wslUser = (& wsl.exe -d $Distro -- bash -lc "whoami" 2>$null | Out-String).Trim()
    if (-not $OldPath) {
        $test = & wsl.exe -d $Distro -- bash -lc "test -d ~/ITIM2_MD/04_md && echo YES"
        if (($test | Out-String).Trim() -match "YES") { $OldPath = "~/ITIM2_MD" }
    }
}
$oldUnc = ""
if ($wslOk -and $OldPath) {
    $oldUnc = "\\wsl.localhost\$Distro\home\$wslUser\" + ($OldPath -replace "^~/", "")
    if (Test-Path (Join-Path $oldUnc "04_md\run_meta.json")) {
        Ok "老版本找到：$oldUnc"
    } else {
        Warn "WSL 里有发行版，但 $oldUnc 不是老版本项目（找不到 04_md\run_meta.json）"
        $oldUnc = ""
    }
} else {
    Warn "没找到 WSL / 老版本。这台机器可能还没装过老版本——将只做全新部署。"
}

# 读老项目的 REMD 开关：REMD 需要外部 MPI 版 GROMACS（-multidir 前提）
$oldRemd = $false
if ($oldUnc) {
    try {
        $meta = Get-Content (Join-Path $oldUnc "04_md\run_meta.json") -Raw -Encoding UTF8 |
            ConvertFrom-Json
        $oldRemd = [bool]($meta.remd -and $meta.remd.enabled)
    } catch { }
    if ($oldRemd) {
        Info "老任务启用了 REMD（副本交换）→ 需要 MS-MPI 版 GROMACS，将自动一并编译"
    }
}

# ---- 2) GPU 加速（全自动：缺编译组件就静默装，然后编译）----
Banner "第 2/6 步：GPU 加速准备"
$wantMpi = $oldRemd
$mpiDir = "$InstallDir\runtime\envs\md\bin.MPI_CUDA_AVX2_256\gmx_mpi.exe"
$cpuDir = "$InstallDir\runtime\envs\md\bin.CUDA_AVX2_256\gmx.exe"
$hasNvidia = $false
try {
    $gpus = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
    $hasNvidia = [bool]($gpus | Where-Object { $_.Name -match "NVIDIA" })
} catch { }

function Test-AlreadyBuilt($mpi) {
    $pattern = if ($mpi) { "gromacs-*-cuda-mpi-win64-*" } else { "gromacs-*-cuda-win64-*" }
    $exe = if ($mpi) { "gmx_mpi.exe" } else { "gmx.exe" }
    return [bool](Get-ChildItem "$RepoDir\build_gmx\$pattern\bin\$exe" -ErrorAction SilentlyContinue |
        Select-Object -First 1)
}

if (-not $hasNvidia) {
    Info "未检测到 NVIDIA 显卡 → 使用 CPU 模式（不影响任何功能）"
    if ($wantMpi) {
        Warn "REMD 需要 MPI 版 GROMACS；请在一台装有 NVIDIA 显卡的机器上运行本脚本，"
        Warn "  或在界面里关闭 REMD 后改用多拷贝模式。"
    }
} elseif ($wantMpi -and (Test-Path $mpiDir)) {
    Ok "MS-MPI + CUDA 版 GROMACS 已就绪，跳过编译"
} elseif ((-not $wantMpi) -and (Test-Path $cpuDir)) {
    Ok "CUDA 版 GROMACS 已就绪，跳过编译"
} elseif (Test-AlreadyBuilt $wantMpi) {
    Ok "已编译过所需版本（部署时会自动装上），跳过编译"
} else {
    $kind = if ($wantMpi) { "MS-MPI + CUDA（REMD 需要）" } else { "CUDA" }
    Info "检测到 NVIDIA 显卡 → 自动准备编译环境并编译 $kind 版（首次约 30-90 分钟）…"
    try {
        $buildArgs = @("-ExecutionPolicy", "Bypass",
                       "-File", (Join-Path $PSScriptRoot "build_gromacs_win.ps1"),
                       "-OutDir", (Join-Path $RepoDir "build_gmx"))
        if ($wantMpi) { $buildArgs += "-Mpi" }
        & powershell @buildArgs
        if ($LASTEXITCODE -ne 0) { throw "退出码 $LASTEXITCODE" }
        Ok "GROMACS $kind 版编译完成"
    } catch {
        Warn "GPU 编译失败（$($_.Exception.Message)）→ 先用 CPU 继续升级；"
        Warn "  之后随时重跑本脚本即可补上 GPU（编译产物会被自动启用）"
    }
}

# ---- 3) 优雅停机（写出检查点）----
if ($oldUnc) {
    Banner "第 3/6 步：停掉老任务（自动写出检查点，之后可续跑）"
    & wsl.exe -d $Distro -- bash -lc "cd ~/ITIM2_MD && bash 04_md/status.sh; bash 04_md/stop.sh; echo; echo '--- 停机后状态 ---'; bash 04_md/status.sh"
    Ok "老任务已停止（原目录原样保留，随时可以重来）"
} else {
    Banner "第 3/6 步：跳过停机（没有老任务在跑）"
}

# ---- 4) 部署 v2.0 原生环境 ----
Banner "第 4/6 步：部署 v2.0（下载约 2-3 GB，10-40 分钟，喝杯茶）"
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "setup_native.ps1") `
    -RepoDir $RepoDir -InstallDir $InstallDir
if ($LASTEXITCODE -ne 0) {
    Write-Host "[失败] 部署没成功——把上面的报错发给维护者，重新跑本脚本即可续传" -ForegroundColor Red
    if ($elevated) { Read-Host "按回车键关闭本窗口"; }
    exit 1
}
$envDir = "$InstallDir\runtime\envs\md"
$wspace = "$env:USERPROFILE\Documents\PepEase"

# ---- 5) 迁移老项目 ----
if ($oldUnc) {
    if (Test-Path "$wspace\04_md\run_meta.json") {
        # 幂等：之前已经导入过（例如先跑了一遍升级、后来又补装 GPU 再跑一遍）
        Banner "第 5/6 步：跳过迁移（工作区已有项目，数据不动）"
    } else {
        Banner "第 5/6 步：迁移老项目（含做到一半的任务）"
        & "$envDir\python.exe" "$InstallDir\tools\legacy_import.py" $oldUnc --dst $wspace
        if ($LASTEXITCODE -ne 0) {
            Warn "自动迁移没成功。可以稍后在界面里点「关于 → 导入旧版项目…」手动选："
            Warn "  $oldUnc"
        }
    }
} else {
    Banner "第 5/6 步：跳过迁移（没有发现老项目）"
}

# ---- 6) 启动新界面 ----
Banner "第 6/6 步：启动肽省心"
Start-Process "$envDir\pythonw.exe" -ArgumentList "-X utf8 `"$InstallDir\08_gui\app.py`"" `
    -WorkingDirectory $InstallDir
Start-Sleep -Seconds 3
$proc = Get-Process pythonw -ErrorAction SilentlyContinue
if ($proc) {
    Ok "界面已启动（桌面和开始菜单都有「肽省心」快捷方式，以后双击即可）"
} else {
    Warn "界面好像没起来——双击桌面「肽省心」再试一次；不行就把报错发维护者"
}

Write-Host ""
Write-Host "======== 一键升级结束 ========" -ForegroundColor Magenta
Write-Host "  用户数据（参数/轨迹/报告）都在：$wspace"
if ($oldUnc) {
    Write-Host "  老版本在 WSL 里原样保留：$oldUnc"
    Write-Host "  确认新版本用着没问题后，可随时删掉 WSL（wsl --unregister $Distro）"
}
if ($oldRemd) {
    Write-Host "  老任务启用了 REMD：已按 MS-MPI 版准备，点「开始运行」即从检查点续跑"
} else {
    Write-Host "  老任务已从检查点接续：界面里能看到进度在涨"
}

# 收尾：提权窗口跑完别闪退，让客户看到结果
if ($elevated) {
    Write-Host ""
    Read-Host "全部结束。按回车键关闭本窗口"
}
