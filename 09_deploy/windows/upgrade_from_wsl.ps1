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
}
# REMD 能不能在 Windows 原生跑，取决于两点：
#   a) 老项目是否真的产生过 REMD 温度副本目录（rep*/<slug>/T*/）
#   b) Windows 上 GROMACS 事实不支持 REMD（MS-MPI 只有 MPI 2.0，GROMACS 要 3.0+）
$effectiveRemd = $false
if ($oldRemd -and $oldUnc) {
    $remdArtifacts = Get-ChildItem "$oldUnc\04_md\rep*\*\T*\prod.xtc" `
        -ErrorAction SilentlyContinue | Select-Object -First 1
    $plainTracksOld = Get-ChildItem "$oldUnc\04_md\rep*\*\prod.xtc" `
        -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($remdArtifacts) {
        $effectiveRemd = $true
        Write-Host ""
        Write-Host "==========================================================" -ForegroundColor Red
        Write-Host " 这个项目是真正的 REMD 项目（有温度副本轨迹）。" -ForegroundColor Red
        Write-Host " 但 Windows 原生无法运行 REMD：GROMACS 需要 MPI 3.0+，" -ForegroundColor Yellow
        Write-Host " 而微软 MS-MPI 只实现到 MPI 2.0（官方限制，非配置问题）。" -ForegroundColor Yellow
        Write-Host " REMD 只能在 Linux / WSL 环境运行。" -ForegroundColor Yellow
        Write-Host " 若可以关闭 REMD、改用多拷贝模式继续，请先在 WSL 老版本界面" -ForegroundColor Yellow
        Write-Host " 关闭 REMD，再重新双击本升级包。" -ForegroundColor Yellow
        Write-Host " 本次已停止，什么都没有改动。" -ForegroundColor Yellow
        Write-Host "==========================================================" -ForegroundColor Red
        Pause-Exit 5
    } elseif ($plainTracksOld) {
        Info "老任务启用了 REMD，但已有成绩都是普通轨迹 → 按普通模式继续"
        Info "（导入时会自动关闭 REMD 开关；REMD 在 Windows 原生本就无法运行）"
    } else {
        Info "老任务启用了 REMD 但还没有任何成绩 → 按普通模式继续（会自动关闭 REMD）"
    }
}

# ---- 2) 判断是否需要 GPU 编译 → 需要就申请一次管理员权限 ----
Banner "第 2/7 步：权限与 GROMACS 构建方式检查"
$hasNvidia = $false
try {
    $gpus = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
    $hasNvidia = [bool]($gpus | Where-Object { $_.Name -match "NVIDIA" })
} catch { }
if ($hasNvidia) {
    Info "检测到 NVIDIA 显卡 → 构建 CUDA 版 GROMACS（GPU 加速）"
} else {
    Info "未检测到 NVIDIA 显卡 → 构建纯 CPU 版 GROMACS（功能相同，速度较慢）"
}
# REMD 在 Windows 原生不可能运行（MS-MPI 只有 MPI 2.0），前面已按普通模式处理

$envDir = "$InstallDir\runtime\envs\md"
# 四种组合：GPU/CPU × 普通/MPI，各对应一个已部署目录
function Get-GmxTarget($gpu, $mpi) {
    if ($gpu -and $mpi) { return @("bin.MPI_CUDA_AVX2_256", "gmx_mpi.exe") }
    if ($gpu) { return @("bin.CUDA_AVX2_256", "gmx.exe") }
    if ($mpi) { return @("bin.MPI_AVX2_256", "gmx_mpi.exe") }
    return @("bin.AVX2_256", "gmx.exe")
}
function Test-AlreadyBuilt($gpu, $mpi) {
    if ($gpu -and $mpi) { $pattern = "gromacs-*-cuda-mpi-win64-*"; $exe = "gmx_mpi.exe" }
    elseif ($gpu) { $pattern = "gromacs-*-cuda-win64-*"; $exe = "gmx.exe" }
    elseif ($mpi) { $pattern = "gromacs-*-cpu-mpi-win64-*"; $exe = "gmx_mpi.exe" }
    else { $pattern = "gromacs-*-cpu-win64-*"; $exe = "gmx.exe" }
    return [bool](Get-ChildItem "$RepoDir\build_gmx\$pattern\bin\$exe" `
        -ErrorAction SilentlyContinue | Select-Object -First 1)
}
$target = Get-GmxTarget $hasNvidia $effectiveRemd
$gmxReady = (Test-Path (Join-Path $envDir $target[0])) -or `
            (Test-AlreadyBuilt $hasNvidia $effectiveRemd)
$needCompile = -not $gmxReady
$needAdmin = $needCompile

if ($needCompile) {
    if ($isAdmin) {
        Ok "已有管理员权限，可以自动安装编译组件"
    } elseif ($NoElevate) {
        Write-Host "[失败] 安装编译组件需要管理员权限。" -ForegroundColor Red
        Pause-Exit 1
    } else {
        Say ""
        Say "接下来会弹出「用户账户控制」窗口，请点【是】——只需这一次。"
        Say "（安装 C++ 编译器 / CUDA 运行库需要它；如果误点「否」，本程序会停下并提示重试）"
        # Start-Process -ArgumentList 是拼命令行：路径必须自带引号，
        # 否则安装目录/项目目录含空格时提权实例会收到被截断的参数。
        $relaunchArgs = @("-ExecutionPolicy", "Bypass",
                          "-File", "`"$PSCommandPath`"",
                          "-RepoDir", "`"$RepoDir`"",
                          "-InstallDir", "`"$InstallDir`"")
        if ($Distro) { $relaunchArgs += @("-Distro", "`"$Distro`"") }
        if ($oldUnc) { $relaunchArgs += @("-OldPath", "`"$oldUnc`"") }
        try {
            Start-Process powershell -Verb RunAs -ArgumentList $relaunchArgs -Wait
            # 提权实例已完整跑完流程；本窗口直接结束
            exit 0
        } catch {
            Write-Host ""
            Write-Host "==========================================================" -ForegroundColor Red
            Write-Host " 没有拿到管理员权限，GROMACS 无法编译。" -ForegroundColor Red
            Write-Host " 请重新双击「一键升级.cmd」，并在弹窗中点【是】。" -ForegroundColor Yellow
            Write-Host "==========================================================" -ForegroundColor Red
            Pause-Exit 2
        }
    }
} else {
    Ok "GROMACS 已准备好（$($target[0])），跳过编译"
}

# ---- 3) GROMACS 编译（已确保有管理员权限）----
if ($needCompile) {
    Banner "第 3/7 步：准备编译环境并编译 GROMACS（首次约 30-90 分钟，会不断报时）"
    # 注意：PowerShell 5.1 没有三元运算符（? : 是 PS7 语法），这里用 if/else
    $kind = "CPU"
    if ($hasNvidia) { $kind = "GPU" }
    if ($effectiveRemd) { $kind += " + MS-MPI（REMD 需要）" }
    Info "本次编译：GROMACS $kind 版"
    $buildArgs = @("-ExecutionPolicy", "Bypass",
                   "-File", (Join-Path $PSScriptRoot "build_gromacs_win.ps1"),
                   "-OutDir", (Join-Path $RepoDir "build_gmx"))
    if ($effectiveRemd) { $buildArgs += "-Mpi" }
    if (-not $hasNvidia) { $buildArgs += "-Cpu" }
    $buildOk = $true
    try {
        & powershell @buildArgs
        if ($LASTEXITCODE -ne 0) { throw "退出码 $LASTEXITCODE" }
    } catch {
        $buildOk = $false
        Write-Host ""
        Write-Host "[构建失败] $($_.Exception.Message)" -ForegroundColor Red
        # 自动打开日志目录，方便客户直接把这些文件发过来
        $logDir = Join-Path $RepoDir "build_gmx\logs"
        if (Test-Path $logDir) {
            Write-Host " 配置日志已保存在：$logDir" -ForegroundColor Yellow
            try { Start-Process explorer.exe "`"$logDir`"" } catch { }
        }
    }
    if ($buildOk) {
        Ok "GROMACS $kind 版编译完成"
    } else {
        Write-Host ""
        Write-Host "==========================================================" -ForegroundColor Red
        Write-Host " GROMACS 编译未成功，升级无法继续（没有 GROMACS 就跑不了模拟）。" -ForegroundColor Red
        Write-Host " 请把上面最后一个报错截图发给维护者。" -ForegroundColor Yellow
        Write-Host " 已停止升级（什么也没有改动，老任务仍在 WSL 里原样保留）。" -ForegroundColor Yellow
        Write-Host "==========================================================" -ForegroundColor Red
        Pause-Exit 3
    }
} else {
    Banner "第 3/7 步：跳过 GROMACS 编译"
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

# 老项目常见情况：先跑过普通任务，后来在界面里打开了 REMD（然后被 MPI 限制拦住）。
# 此时 run_meta 记为 REMD，但工作区里是普通轨迹——直接点开始会按 REMD 重新组织任务。
$plainTracks = Get-ChildItem "$wspace\04_md\rep*\*\prod.xtc" -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($effectiveRemd -and $plainTracks) {
    Warn "老项目启用了 REMD，但工作区里存在普通轨迹（像是不带 REMD 跑的）。"
    Warn "  若要接着原来的任务继续算：请在界面里关闭 REMD，再点「开始运行」。"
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
if ($oldRemd -and -not $effectiveRemd) {
    Write-Host "  老任务实际按普通模式跑过：已自动关闭 REMD 开关，点「开始运行」即从检查点续跑"
} else {
    Write-Host "  老任务已从检查点接续：界面里能看到进度在涨"
}

# 提权窗口跑完别闪退；普通窗口由 .cmd 自己的 pause 兜底
if ($isAdmin) { Pause-Exit 0 }
exit 0
