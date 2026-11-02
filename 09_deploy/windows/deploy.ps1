#Requires -Version 5.1
<#
  肽省心（PepEase）· 多肽分子模拟全流程工作台
  Windows(WSL2) 一键部署 · Windows 侧编排

  用法（正常情况直接双击 一键部署.cmd 即可，不需要手敲）：
      powershell -NoProfile -ExecutionPolicy Bypass -File deploy.ps1

  可选参数：
      -Distro Ubuntu-22.04    指定 WSL 发行版（默认自动选第一个）
      -TarBall D:\x.tar.gz    指定项目压缩包（默认在部署包目录/桌面/下载里自动找）
      -InstallDir /home/me/ITIM2_MD   指定 WSL 内的安装目录（默认 ~/ITIM2_MD）
      -SkipWslConfig          不动 .wslconfig
      -ForceWslConfig         强行重写 .wslconfig（会先备份）
      -NoShortcut             不建桌面快捷方式
      -NoBench                跳过 GPU 基准测试
      -Check                  只做体检，不安装、不改任何东西
#>
[CmdletBinding()]
param(
    [string]$Distro     = "",
    [string]$TarBall    = "",
    [string]$InstallDir = "",
    [switch]$SkipWslConfig,
    [switch]$ForceWslConfig,
    [switch]$NoShortcut,
    [switch]$NoBench,
    [switch]$NoPause,
    [switch]$Check
)

$ErrorActionPreference = "Stop"
try { & chcp.com 65001 > $null } catch {}
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
    $OutputEncoding           = New-Object System.Text.UTF8Encoding $false
} catch {}

# ------------------------------------------------------------------ 输出helper
function Write-Banner {
    Write-Host ""
    Write-Host "==============================================" -ForegroundColor Cyan
    Write-Host " 肽省心 PepEase . Windows/WSL2 一键部署" -ForegroundColor Cyan
    Write-Host "==============================================" -ForegroundColor Cyan
}
function Step($n, $t) { Write-Host ""; Write-Host ("---- [{0}] {1}" -f $n, $t) -ForegroundColor Cyan }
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

# ------------------------------------------------------------------ WSL 工具
function Get-Distros {
    # wsl.exe 会把「代理未镜像」「tar 忽略 xattr」这类警告写到 stderr。
    # PowerShell 5.1 在 Stop 模式下会把它们当成致命异常，这里临时降级。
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

function Invoke-Wsl {
    param([string]$BashCommand, [switch]$Quiet)
    $wslArgs = @("-d", $script:Distro, "--", "bash", "-lc", $BashCommand)
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Quiet) {
            & wsl.exe @wslArgs *> $null
        } else {
            & wsl.exe @wslArgs 2>&1 | ForEach-Object { Write-Host $_ }
        }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    return $code
}

function ConvertTo-WslPath {
    param([string]$WinPath)
    $p = [System.IO.Path]::GetFullPath($WinPath)
    if ($p.StartsWith("\\")) {
        Die "部署包在网络路径上，WSL 读起来很慢且容易出错。
   请把整个部署包文件夹拷到本地磁盘（比如桌面），再重新双击 一键部署.cmd。"
    }
    if ($p -notmatch '^[A-Za-z]:\\') { Die "无法识别的路径：$p" }
    if ($p.Contains("'")) { Die "路径里有单引号，麻烦换个目录名：$p" }
    $drive = $p.Substring(0,1).ToLower()
    $rest  = $p.Substring(2).Replace("\","/")
    return "/mnt/$drive$rest"
}

function Find-TarBall {
    param([string]$Explicit, [string]$BaseDir)
    if ($Explicit) {
        if (Test-Path -LiteralPath $Explicit) { return (Resolve-Path -LiteralPath $Explicit).Path }
        Die "指定的压缩包不存在：$Explicit"
    }
    # 部署包目录里有就直接用它：避免桌面/下载里残留的旧压缩包被选中。
    $local = Get-ChildItem -LiteralPath $BaseDir -Filter "ITIM2_MD_*.tar.gz" -File -ErrorAction SilentlyContinue
    if ($local) {
        return ($local | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
    }
    $dirs = @(
        (Split-Path $BaseDir -Parent),
        (Join-Path $env:USERPROFILE "Desktop"),
        (Join-Path $env:USERPROFILE "Downloads")
    )
    $found = @()
    foreach ($d in $dirs) {
        if ($d -and (Test-Path -LiteralPath $d)) {
            $found += Get-ChildItem -LiteralPath $d -Filter "ITIM2_MD_*.tar.gz" -File -ErrorAction SilentlyContinue
        }
    }
    if ($found.Count -eq 0) { return $null }
    return ($found | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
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
        Warn "建快捷方式失败（不影响使用）：$($_.Exception.Message)"
    }
}

# ================================================================== 开始
Write-Banner
$script:Distro = $Distro

# ------------------------------------------------------------- 1 Windows 版本
Step 1 "Windows 版本"
$winName = "未知"
$build = 0
try {
    $cv    = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    $bn = $cv.CurrentBuildNumber
    if (-not $bn) { $bn = $cv.CurrentBuild }
    $build = [int]$bn
    $winName = ("{0} {1} (build {2})" -f $cv.ProductName, $cv.DisplayVersion, $build)
    Ok "Windows：$winName"
} catch { Warn "读不到 Windows 版本号" }

if ($build -gt 0 -and $build -lt 22000) {
    Warn "这是 Windows 10。WSLg（界面显示）不可用，需要额外装 VcXsrv；计算功能不受影响。"
    Info "详见项目里的 00_docs/跨平台迁移_Windows_WSL2.md"
}

# ------------------------------------------------------------- 2 WSL 与发行版
Step 2 "WSL 与发行版"
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Die "这台机器上没有 wsl.exe —— 还没装 WSL。

请按下面三步做（只需一次）：
  1) 右键开始菜单 -> 终端(管理员) 或 Windows PowerShell(管理员)
  2) 执行：  wsl --install -d Ubuntu-22.04
  3) 重启电脑；Ubuntu 首次启动会让你设一个用户名和密码（这一步必须你自己来）
完成后重新双击 一键部署.cmd 即可。"
}

Ok "wsl.exe 存在"
$distros = Get-Distros
if ($distros.Count -eq 0) {
    Die "WSL 已安装，但还没有任何 Linux 发行版。

请按下面两步做（只需一次）：
  1) 管理员 PowerShell 执行：  wsl --install -d Ubuntu-22.04
  2) 重启后 Ubuntu 会要你设一个用户名和密码（这一步必须你自己来）
完成后重新双击 一键部署.cmd 即可。"
}
if (-not $script:Distro) { $script:Distro = $distros[0] }
elseif ($distros -notcontains $script:Distro) {
    Die "找不到发行版「$script:Distro」。当前可用：$($distros -join ' / ')"
}
Ok "使用发行版：$script:Distro"

$prevEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    $wslVer = (& wsl.exe -d $script:Distro -- bash -lc 'echo $WSL_DISTRO_NAME' 2>$null)
    $wslCode = $LASTEXITCODE
    $rel = (& wsl.exe -d $script:Distro -- bash -lc 'sed -n "s/^PRETTY_NAME=//p" /etc/os-release' 2>$null | Select-Object -First 1)
} finally {
    $ErrorActionPreference = $prevEAP
}
if ($wslCode -ne 0) { Die "发行版 $script:Distro 启动失败，先在开始菜单里点开一次 Ubuntu 确认能进。" }
if ($rel) { $rel = ([string]$rel).Trim('"').Trim() }
Ok "WSL 内系统：$rel"

# ------------------------------------------------------------- 3 显卡
Step 3 "显卡 / 驱动"
$smi = $null
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { $smi = "nvidia-smi" }
else {
    $p = Join-Path $env:ProgramFiles "NVIDIA Corporation\NVSMI\nvidia-smi.exe"
    if (Test-Path $p) { $smi = $p }
}
if ($smi) {
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $g = (& $smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>$null | Select-Object -First 1) }
    finally { $ErrorActionPreference = $prevEAP }
    if ($g) { Ok "Windows 侧显卡：$g" } else { Warn "nvidia-smi 在，但查不到显卡" }
} else {
    Warn "Windows 侧没找到 nvidia-smi（可能没装 NVIDIA 驱动）"
    Info "装 NVIDIA 驱动（>= 550），然后在管理员 PowerShell 里执行 wsl --update"
}

$prevEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try { $gpuInWsl = (& wsl.exe -d $script:Distro -- bash -lc 'command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1' 2>$null | Select-Object -First 1) }
finally { $ErrorActionPreference = $prevEAP }
if ($gpuInWsl) { Ok "WSL 里能看到显卡：$gpuInWsl" }
else {
    Warn "WSL 里看不到显卡 —— 这次会先装 CPU 路径，等驱动就位后重跑一次本脚本即可启用 GPU"
    Info "处理：装/更新 NVIDIA 驱动 -> 管理员执行 wsl --update -> 关闭所有 WSL 窗口重开"
}

if ($Check) {
    Write-Host ""
    Write-Host "体检完成（-Check 模式，未做任何改动）。" -ForegroundColor Green
    Pause-IfNeeded
    exit 0
}

# ------------------------------------------------------------- 4 找压缩包
Step 4 "定位项目压缩包"
$tar = Find-TarBall -Explicit $TarBall -BaseDir $PSScriptRoot
if (-not $tar) {
    Die "在部署包目录、桌面、下载里都没找到 ITIM2_MD_*.tar.gz。

请在 Mac 上执行：  bash 3_打包Windows部署包.sh
然后把生成的整个文件夹拷到这台电脑，再双击 一键部署.cmd。"
}
Ok "压缩包：$tar"
Info ("大小：{0:N1} MB" -f ((Get-Item -LiteralPath $tar).Length / 1MB))

# ------------------------------------------------------------- 5 .wslconfig
Step 5 "WSL 资源配置（.wslconfig）"
if ($SkipWslConfig) {
    Info "已按要求跳过"
} else {
    $cfg = Join-Path $env:USERPROFILE ".wslconfig"
    $ramGB = 0
    $proc  = 0
    try {
        $cs    = Get-CimInstance Win32_ComputerSystem
        $ramGB = [int][math]::Floor($cs.TotalPhysicalMemory / 1GB)
        $proc  = [int]$cs.NumberOfLogicalProcessors
    } catch {
        Warn "读不到本机内存/CPU 信息：$($_.Exception.Message)"
    }
    if ($ramGB -le 0) { $ramGB = 32 }
    if ($proc  -le 0) { $proc  = 8 }
    [int]$memGB = [math]::Min(48, [math]::Max(8, $ramGB - 16))

    if ((Test-Path $cfg) -and (-not $ForceWslConfig)) {
        Warn ".wslconfig 已存在，保持不动（要重写请加 -ForceWslConfig）"
        Get-Content $cfg | ForEach-Object { Write-Host "        $_" }
    } else {
        if (Test-Path $cfg) {
            $bak = "$cfg.bak.$(Get-Date -Format yyyyMMdd_HHmmss)"
            Copy-Item $cfg $bak -Force
            Info "已备份旧配置到：$bak"
        }
        $body = "[wsl2]`r`nmemory=${memGB}GB`r`nprocessors=$proc`r`n"
        [System.IO.File]::WriteAllText($cfg, $body, (New-Object System.Text.UTF8Encoding $false))
        Ok "已写入 $cfg"
        Info "  memory=${memGB}GB  processors=$proc   (本机物理内存 ${ramGB} GB / ${proc} 线程)"
        Info "正在重启 WSL 让配置生效（如果有别的 WSL 任务在跑，请先自行保存）…"
        $prevEAP = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { & wsl.exe --shutdown 2>$null } finally { $ErrorActionPreference = $prevEAP }
        Start-Sleep -Seconds 3
    }
}

# ------------------------------------------------------------- 6 跑 WSL 安装
Step 6 "开始在 WSL 里部署（下载约 3 GB，视网速 5-40 分钟，请不要关窗口）"
$shWin = Join-Path $PSScriptRoot "wsl_setup.sh"
if (-not (Test-Path -LiteralPath $shWin)) { Die "部署包不完整：缺少 $shWin" }

$shWsl  = ConvertTo-WslPath $shWin
$tarWsl = ConvertTo-WslPath $tar

$argLine = "bash '$shWsl' '$tarWsl'"
if ($InstallDir) { $argLine += " '$InstallDir'" }
if ($NoBench)    { $argLine += " --no-bench" }

Info "执行：$argLine"
Write-Host ""
$rc = Invoke-Wsl -BashCommand $argLine
if ($rc -ne 0) {
    Die "WSL 内部署没有完成（退出码 $rc）。按上面的提示处理后，重新双击 一键部署.cmd 即可续跑。"
}

# ------------------------------------------------------------- 7 快捷方式
$relDir = "~/ITIM2_MD"
if ($InstallDir) { $relDir = $InstallDir }

if ($NoShortcut) {
    Step 7 "桌面快捷方式"
    Info "已按要求跳过"
} else {
    Step 7 "桌面快捷方式"
    # 旧版本的桌面快捷方式改名后不再使用，顺手清掉，避免桌面上出现两个入口。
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
}

# ------------------------------------------------------------- 收尾
Write-Host ""
Write-Host "==============================================" -ForegroundColor Green
Write-Host " 全部完成" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Green
Write-Host @"
 项目位置 ： WSL 里的 $relDir
 打开界面 ： 双击桌面上的「肽省心」

 想用命令行，在 WSL 终端里：
   cd $relDir
   bash 04_md/status.sh          # 看进度
   bash 04_md/daemon.sh start    # 后台开跑
   bash 04_md/pause.sh           # 暂停
   bash 04_md/resume.sh          # 继续
   bash 04_md/stop.sh            # 停止

 建议先做一次「快速测试」验证全链路，再正式开跑 400 ns。
"@
Pause-IfNeeded
