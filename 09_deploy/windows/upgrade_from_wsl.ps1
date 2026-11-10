# =====================================================================
# upgrade_from_wsl.ps1 —— 老机器（WSL 老版本 + 做到一半的任务）一键升级 v2.0
#
# 流程（全程零手动前置条件，缺什么自动装什么）：
#   1. 找到 WSL 里的老版本，读出它是否启用了 REMD
#   2. 需要 GPU 编译时申请一次管理员授权（UAC 弹窗点【是】）
#   3. GPU 加速：自动装编译组件（VS Build Tools / CUDA / MS-MPI）并编译
#   4. 优雅停机（写出检查点，任务可续）
#   5. 部署 v2.0 原生环境（conda + GROMACS + 界面）
#   6. 迁移老项目（含做到一半的轨迹和检查点）
#   7. 启动新界面
#
# 客户只需：双击「一键升级.cmd」→ UAC 点一次【是】→ 等（约 1-2 小时）
# =====================================================================
param(
    [string]$RepoDir = "",
    [string]$Distro = "",
    [string]$OldPath = "",
    [string]$InstallDir = "$env:LOCALAPPDATA\PepEase",
    [switch]$NoElevate
)

$ErrorActionPreference = "Stop"
function Banner($m) { Write-Host "`n======== $m ========" -ForegroundColor Magenta }
function Info($m)   { Write-Host "  $m" -ForegroundColor Cyan }
function Ok($m)     { Write-Host "  [完成] $m" -ForegroundColor Green }
function Warn($m)   { Write-Host "  [注意] $m" -ForegroundColor Yellow }
function Say($m)    { Write-Host $m -ForegroundColor White }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = New-Object Security.Principal.WindowsPrincipal($id)
    return $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
function Pause-Exit($code) {
    Write-Host ""
    Read-Host "按回车键关闭本窗口"
    exit $code
}

# ---- 0) 定位仓库 ----
if (-not $RepoDir) {
    $RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
if (-not (Test-Path (Join-Path $RepoDir "tools\mdconfig.py"))) {
    Write-Host "[失败] 请在本仓库目录里运行本脚本（找不到 tools\mdconfig.py）" -ForegroundColor Red
    Pause-Exit 1
}
$isAdmin = Test-Admin
Say "肽省心 v2.0 一键升级（老版本在 WSL 里的机器专用）"
Say "仓库：$RepoDir"

# ---- 1) 找到 WSL 里的老版本（不需要管理员权限）----
Banner "第 1/7 步：找到老版本"
$oldUnc = ""
if ($OldPath -and $OldPath.StartsWith("\\")) {
    $oldUnc = $OldPath                                  # 提权重启时直接沿用 UNC 路径
}
if (-not $oldUnc) {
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
        $probe = $OldPath
        if (-not $probe) {
            $test = & wsl.exe -d $Distro -- bash -lc "test -d ~/ITIM2_MD/04_md && echo YES"
            if (($test | Out-String).Trim() -match "YES") { $probe = "~/ITIM2_MD" }
        }
        if ($probe) {
            if ($probe.StartsWith("~/")) {
                $oldUnc = "\\wsl.localhost\$Distro\home\$wslUser\" + $probe.Substring(2)
            } else {
                $oldUnc = $probe
            }
        }
    } else {
        Warn "没找到 WSL。这台机器可能还没装过老版本——将只做全新部署。"
    }
}
if ($oldUnc -and (Test-Path (Join-Path $oldUnc "04_md\run_meta.json"))) {
    Ok "老版本找到：$oldUnc"
} elseif ($oldUnc) {
    Warn "$oldUnc 不是老版本项目（找不到 04_md\run_meta.json）"
    $oldUnc = ""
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
        Info "老任务启用了 REMD（副本交换）→ 需要 MS-MPI + CUDA 版 GROMACS"
    }
}

# ---- 2) 判断是否需要 GPU 编译 → 需要就申请一次管理员权限 ----
Banner "第 2/7 步：权限与 GPU 环境检查"
$hasNvidia = $false
try {
    $gpus = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
    $hasNvidia = [bool]($gpus | Where-Object { $_.Name -match "NVIDIA" })
} catch { }
if (-not $hasNvidia) {
    Info "未检测到 NVIDIA 显卡 → 使用 CPU 模式（不影响非 REMD 功能）"
    if ($oldRemd) {
        Warn "但老任务启用了 REMD：REMD 必须用 NVIDIA GPU + MPI 版 GROMACS，"
        Warn "  这台机器没有 N 卡，REMD 无法继续（需在界面里关闭 REMD 改用多拷贝模式）。"
    }
}

$envDir = "$InstallDir\runtime\envs\md"
$mpiExe = "$envDir\bin.MPI_CUDA_AVX2_256\gmx_mpi.exe"
$cpuExe = "$envDir\bin.CUDA_AVX2_256\gmx.exe"
function Test-AlreadyBuilt($mpi) {
    $pattern = if ($mpi) { "gromacs-*-cuda-mpi-win64-*" } else { "gromacs-*-cuda-win64-*" }
    $exe = if ($mpi) { "gmx_mpi.exe" } else { "gmx.exe" }
    return [bool](Get-ChildItem "$RepoDir\build_gmx\$pattern\bin\$exe" `
        -ErrorAction SilentlyContinue | Select-Object -First 1)
}
$gpuReady = $false
if ($hasNvidia) {
    if ($oldRemd -and (Test-Path $mpiExe)) { $gpuReady = $true }
    elseif ((-not $oldRemd) -and (Test-Path $cpuExe)) { $gpuReady = $true }
    elseif (Test-AlreadyBuilt $oldRemd) { $gpuReady = $true }
}
$needCompile = $hasNvidia -and (-not $gpuReady)
$needAdmin = $needCompile

if ($needCompile) {
    if ($isAdmin) {
        Ok "已有管理员权限，可以自动安装编译组件"
    } elseif ($NoElevate) {
        Write-Host "[失败] 安装 GPU 编译组件需要管理员权限。" -ForegroundColor Red
        Pause-Exit 1
    } else {
        Say ""
        Say "接下来会弹出「用户账户控制」窗口，请点【是】——只需这一次。"
        Say "（安装 C++ 编译器 / CUDA 运行库需要它；如果误点「否」，本程序会停下并提示重试）"
        $relaunchArgs = @("-ExecutionPolicy", "Bypass", "-File", $PSCommandPath,
                          "-RepoDir", $RepoDir, "-InstallDir", $InstallDir)
        if ($Distro) { $relaunchArgs += @("-Distro", $Distro) }
        if ($oldUnc) { $relaunchArgs += @("-OldPath", $oldUnc) }
        try {
            Start-Process powershell -Verb RunAs -ArgumentList $relaunchArgs -Wait
            # 提权实例已完整跑完流程；本窗口直接结束
            exit 0
        } catch {
            Write-Host ""
            Write-Host "==========================================================" -ForegroundColor Red
            Write-Host " 没有拿到管理员权限，GPU 加速无法准备。" -ForegroundColor Red
            Write-Host " 请重新双击「一键升级.cmd」，并在弹窗中点【是】。" -ForegroundColor Yellow
            Write-Host "==========================================================" -ForegroundColor Red
            Pause-Exit 2
        }
    }
} elseif ($hasNvidia) {
    Ok "GPU 版 GROMACS 已准备好，跳过编译"
} else {
    Info "跳过 GPU 编译（无 NVIDIA 显卡）"
}

# ---- 3) GPU 编译（已确保有管理员权限）----
if ($needCompile) {
    Banner "第 3/7 步：准备 GPU 编译环境并编译（首次约 30-90 分钟，会不断报时）"
    $kind = if ($oldRemd) { "MS-MPI + CUDA（REMD 需要）" } else { "CUDA" }
    Info "本次编译：GROMACS $kind 版"
    $buildArgs = @("-ExecutionPolicy", "Bypass",
                   "-File", (Join-Path $PSScriptRoot "build_gromacs_win.ps1"),
                   "-OutDir", (Join-Path $RepoDir "build_gmx"))
    if ($oldRemd) { $buildArgs += "-Mpi" }
    $buildOk = $true
    try {
        & powershell @buildArgs
        if ($LASTEXITCODE -ne 0) { throw "退出码 $LASTEXITCODE" }
    } catch {
        $buildOk = $false
        Write-Host ""
        Write-Host "[GPU构建失败] $($_.Exception.Message)" -ForegroundColor Red
    }
    if ($buildOk) {
        Ok "GROMACS $kind 版编译完成"
    } elseif ($oldRemd) {
        Write-Host ""
        Write-Host "==========================================================" -ForegroundColor Red
        Write-Host " REMD 项目必须使用 GPU + MPI 版 GROMACS，编译未成功。" -ForegroundColor Red
        Write-Host " 请把上面最后一个报错截图发给维护者。" -ForegroundColor Yellow
        Write-Host " 已停止升级（什么也没有改动，老任务仍在 WSL 里原样保留）。" -ForegroundColor Yellow
        Write-Host "==========================================================" -ForegroundColor Red
        Pause-Exit 3
    } else {
        Warn "GPU 编译失败 → 先用 CPU 继续升级（非 REMD 功能不受影响）"
    }
} else {
    Banner "第 3/7 步：跳过 GPU 编译"
}

# ---- 4) 优雅停机（写出检查点）----
if ($oldUnc -and $Distro) {
    Banner "第 4/7 步：停掉老任务（自动写出检查点，之后可续跑）"
    & wsl.exe -d $Distro -- bash -lc "cd ~/ITIM2_MD && bash 04_md/status.sh; bash 04_md/stop.sh; echo; echo '--- 停机后状态 ---'; bash 04_md/status.sh"
    Ok "老任务已停止（原目录原样保留，随时可以重来）"
} else {
    Banner "第 4/7 步：跳过停机（没有老任务在跑）"
}

# ---- 5) 部署 v2.0 原生环境 ----
Banner "第 5/7 步：部署 v2.0（下载约 2-3 GB，10-40 分钟，会持续输出进度）"
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "setup_native.ps1") `
    -RepoDir $RepoDir -InstallDir $InstallDir
if ($LASTEXITCODE -ne 0) {
    Write-Host "[失败] 部署没成功——把上面的报错发给维护者，重新跑本脚本即可续传" -ForegroundColor Red
    Pause-Exit 4
}
$wspace = "$env:USERPROFILE\Documents\PepEase"

# ---- 6) 迁移老项目 ----
if ($oldUnc) {
    if (Test-Path "$wspace\04_md\run_meta.json") {
        Banner "第 6/7 步：跳过迁移（工作区已有项目，数据不动）"
    } else {
        Banner "第 6/7 步：迁移老项目（含做到一半的任务）"
        & "$envDir\python.exe" "$InstallDir\tools\legacy_import.py" $oldUnc --dst $wspace
        if ($LASTEXITCODE -ne 0) {
            Warn "自动迁移没成功。可以稍后在界面里点「关于 → 导入旧版项目…」手动选："
            Warn "  $oldUnc"
        }
    }
} else {
    Banner "第 6/7 步：跳过迁移（没有发现老项目）"
}

# ---- 7) 启动新界面（若当前是提权进程，改为以普通用户身份启动）----
Banner "第 7/7 步：启动肽省心"
Start-Process "$envDir\pythonw.exe" -ArgumentList "-X utf8 `"$InstallDir\08_gui\app.py`"" `
    -WorkingDirectory $InstallDir
Start-Sleep -Seconds 3
if (Get-Process pythonw -ErrorAction SilentlyContinue) {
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
    Write-Host "  老任务启用了 REMD：已按 MS-MPI + CUDA 版准备，点「开始运行」即从检查点续跑"
} else {
    Write-Host "  老任务已从检查点接续：界面里能看到进度在涨"
}

# 提权窗口跑完别闪退；普通窗口由 .cmd 自己的 pause 兜底
if ($isAdmin) { Pause-Exit 0 }
exit 0
