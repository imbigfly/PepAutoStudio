#Requires -Version 5.1
<#
  肽省心（PepEase）独立升级包 · Windows(WSL2) 侧入口

  用法（双击 一键升级.cmd 即可）：
      powershell -NoProfile -ExecutionPolicy Bypass -File upgrade.ps1

  可选参数：
      -Distro Ubuntu-22.04
      -InstallDir /home/me/ITIM2_MD
      -NoPause
#>
[CmdletBinding()]
param(
    [string]$Distro = "",
    [string]$InstallDir = "",
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
try { & chcp.com 65001 > $null } catch {}
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
    $OutputEncoding           = New-Object System.Text.UTF8Encoding $false
} catch {}

function Write-Banner {
    Write-Host ""
    Write-Host "==============================================" -ForegroundColor Cyan
    Write-Host " 肽省心 PepEase . 独立升级" -ForegroundColor Cyan
    Write-Host "==============================================" -ForegroundColor Cyan
}
function Ok($m)   { Write-Host "   [OK] " -ForegroundColor Green  -NoNewline; Write-Host $m }
function Warn($m) { Write-Host "   [!] "  -ForegroundColor Yellow -NoNewline; Write-Host $m }
function Info($m) { Write-Host "   [-] $m" }
function Bad($m)  { Write-Host "   [X] "  -ForegroundColor Red    -NoNewline; Write-Host $m }
function Pause-IfNeeded {
    if (-not $NoPause) {
        Write-Host ""
        Read-Host "按回车键关闭窗口" | Out-Null
    }
}
function Die($m) {
    Write-Host ""
    Write-Host $m -ForegroundColor Red
    Pause-IfNeeded
    exit 1
}
function New-MdShortcut {
    param([string]$Name, [string]$BashCommand, [string]$Desc)
    $desktop = [Environment]::GetFolderPath("Desktop")
    $path    = Join-Path $desktop "$Name.lnk"
    try {
        $ws  = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut($path)
        $lnk.TargetPath       = "$env:SystemRoot\System32\wsl.exe"
        $lnk.Arguments        = "-d $script:Distro -- bash -lc `"$BashCommand`""
        $lnk.WorkingDirectory = $env:USERPROFILE
        $lnk.Description      = $Desc
        $lnk.Save()
        Ok "桌面快捷方式：$path"
    } catch {
        Warn "更新快捷方式失败（不影响使用）：$($_.Exception.Message)"
    }
}

function Get-Distros {
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & wsl.exe -l -q 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    if ($code -ne 0) { return ,@() }
    $list = @()
    foreach ($line in @($raw)) {
        if ($null -eq $line) { continue }
        $s = -join ($line.ToString().ToCharArray() | Where-Object { [int]$_ -ge 32 })
        $s = $s.Trim()
        if ($s) { $list += $s }
    }
    return ,$list
}

function ConvertTo-WslPath {
    param([string]$WinPath)
    $p = [System.IO.Path]::GetFullPath($WinPath)
    if ($p.StartsWith("\\")) {
        Die "升级包在网络路径上，WSL 读取不稳定。`n请把整个升级包拷到本地磁盘（比如桌面）再运行。"
    }
    if ($p -notmatch '^[A-Za-z]:\\') { Die "无法识别的路径：$p" }
    if ($p.Contains("'")) { Die "路径里有单引号，麻烦换个目录名：$p" }
    $drive = $p.Substring(0,1).ToLower()
    $rest  = $p.Substring(2).Replace("\","/")
    return "/mnt/$drive$rest"
}

function Invoke-Wsl {
    param([string]$BashCommand)
    $wslArgs = @("-d", $script:Distro, "--", "bash", "-lc", $BashCommand)
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & wsl.exe @wslArgs 2>&1 | ForEach-Object { Write-Host $_ }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    return $code
}

# ================================================================== 开始
Write-Banner
$script:Distro = $Distro
$here = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Die "这台电脑没有 wsl.exe。这个升级包是给已经用 WSL2 安装过肽省心的电脑用的。"
}
$distros = Get-Distros
if ($distros.Count -eq 0) {
    Die "WSL 里没有可用的 Linux 发行版。请先在开始菜单打开一次 Ubuntu，确认能进入。"
}
if (-not $script:Distro) { $script:Distro = $distros[0] }
elseif ($distros -notcontains $script:Distro) {
    Die "找不到发行版「$script:Distro」。当前可用：$($distros -join ' / ')"
}
Ok "使用发行版：$script:Distro"

if (-not (Test-Path (Join-Path $here "upgrade.sh"))) {
    Die "升级包不完整：找不到 upgrade.sh。请重新解压整个升级包。"
}
$wslHere = ConvertTo-WslPath $here
$cmd = "cd '$wslHere' && bash upgrade.sh"
if ($InstallDir) {
    if ($InstallDir.Contains("'")) { Die "InstallDir 里不能有单引号：$InstallDir" }
    $cmd += " '$InstallDir'"
}

Info "开始执行 WSL 内升级…"
$code = Invoke-Wsl $cmd
if ($code -ne 0) {
    Bad "升级没有完成（退出码 $code）。请把上面的提示发回维护人员。"
    Pause-IfNeeded
    exit $code
}

# 产品改名后，把桌面上旧名称的快捷方式一并更新为新名称。
$relDir = "~/ITIM2_MD"
if ($InstallDir) { $relDir = $InstallDir }
$desktop = [Environment]::GetFolderPath("Desktop")
foreach ($oldName in @("ITIM-2 分子模拟配置台", "ITIM-2 后台开跑")) {
    $oldLnk = Join-Path $desktop "$oldName.lnk"
    if (Test-Path -LiteralPath $oldLnk) {
        try {
            Remove-Item -LiteralPath $oldLnk -Force
            Info "已清理旧快捷方式：$oldLnk"
        } catch {
            Warn "旧快捷方式没删掉（可手动删除）：$oldLnk"
        }
    }
}
New-MdShortcut -Name "肽省心" `
    -BashCommand "cd $relDir/08_gui && ./run_gui.sh" `
    -Desc "打开肽省心 · 多肽分子模拟全流程工作台（WSL2）"
New-MdShortcut -Name "肽省心 后台开跑" `
    -BashCommand "cd $relDir && bash 04_md/daemon.sh start && sleep 2 && bash 04_md/status.sh; exec bash" `
    -Desc "在后台开始跑肽省心的分子动力学模拟（WSL2）"

Ok "升级完成。桌面快捷方式已更新为「肽省心」，请关闭旧界面后重新打开。"
Pause-IfNeeded
exit 0
