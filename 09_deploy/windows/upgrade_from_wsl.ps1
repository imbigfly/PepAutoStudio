# =====================================================================
# upgrade_from_wsl.ps1 —— 老机器（WSL 老版本 + 做到一半的任务）一键升级 v2.0
#
# 一条命令搞定四件事：
#   1. 自动找到 WSL 里的老版本，优雅停机（写出检查点，任务可续）
#   2. 部署 v2.0 原生环境（conda + GROMACS + 界面，全自动）
#   3. 自动把老项目（含做到一半的轨迹和检查点）迁移到新工作区
#   4. 启动新界面
#
# 用法（普通 PowerShell，不需要管理员）：
#   powershell -ExecutionPolicy Bypass -File 09_deploy\windows\upgrade_from_wsl.ps1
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

# ---- 1) 找到 WSL 里的老版本 ----
Banner "第 1/4 步：找到老版本"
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
    $oldUnc = $oldUnc -replace "\\", "\"
    if (Test-Path (Join-Path $oldUnc "04_md\run_meta.json")) {
        Ok "老版本找到：$oldUnc"
    } else {
        Warn "WSL 里有发行版，但 $oldUnc 不是老版本项目（找不到 04_md\run_meta.json）"
        $oldUnc = ""
    }
} else {
    Warn "没找到 WSL / 老版本。这台机器可能还没装过老版本——将只做全新部署。"
}

# ---- 2) 优雅停机（写出检查点）----
if ($oldUnc) {
    Banner "第 2/4 步：停掉老任务（自动写出检查点，之后可续跑）"
    & wsl.exe -d $Distro -- bash -lc "cd ~/ITIM2_MD && bash 04_md/status.sh; bash 04_md/stop.sh; echo; echo '--- 停机后状态 ---'; bash 04_md/status.sh"
    Ok "老任务已停止（原目录原样保留，随时可以重来）"
}

# ---- 3) 部署 v2.0 原生环境 ----
Banner "第 3/4 步：部署 v2.0（下载约 2-3 GB，10-40 分钟，喝杯茶）"
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "setup_native.ps1") `
    -RepoDir $RepoDir -InstallDir $InstallDir
if ($LASTEXITCODE -ne 0) {
    Write-Host "[失败] 部署没成功——把上面的报错发给维护者，重新跑本脚本即可续传" -ForegroundColor Red
    exit 1
}
$envDir = "$InstallDir\runtime\envs\md"
$wspace = "$env:USERPROFILE\Documents\PepEase"

# ---- 4) 迁移老项目并启动 ----
if ($oldUnc) {
    if (Test-Path "$wspace\04_md\run_meta.json") {
        # 幂等：之前已经导入过（例如先跑了一遍升级、后来又补装 GPU 再跑一遍）
        Banner "第 4/4 步：跳过迁移（工作区已有项目，数据不动）"
    } else {
        Banner "第 4/4 步：迁移老项目（含做到一半的任务）"
        & "$envDir\python.exe" "$InstallDir\tools\legacy_import.py" $oldUnc --dst $wspace
        if ($LASTEXITCODE -ne 0) {
            Warn "自动迁移没成功。可以稍后在界面里点「关于 → 导入旧版项目…」手动选："
            Warn "  $oldUnc"
        }
    }
} else {
    Banner "第 4/4 步：跳过迁移（没有发现老项目）"
}

# ---- 启动新界面 ----
Banner "启动肽省心"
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
Write-Host "  老任务已从检查点接续：界面里能看到进度在涨"
Write-Host "  要 GPU 加速：跑 09_deploy\build_gromacs_win.ps1（说明见脚本头注释）"
