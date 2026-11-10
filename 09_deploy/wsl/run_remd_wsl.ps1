# =====================================================================
# run_remd_wsl.ps1 —— 在 WSL 里安装 REMD 运行环境（MPI + CUDA 版 GROMACS）
#
# 由「REMD在WSL里运行.cmd」调用，客户双击即可；不需要管理员权限。
# 做三件事：找到 WSL 发行版与老项目 → 调 setup_remd_wsl.sh 装环境 →
# 把项目切到 gmx_mpi（之后在 WSL 里 bash 04_md/daemon.sh start 就能跑 REMD）
# =====================================================================
param(
    [string]$Distro = "",
    [string]$Project = ""        # 留空=脚本内部用 $HOME/ITIM2_MD（波浪号在参数里不会展开）
)

$ErrorActionPreference = "Stop"
function Info($m) { Write-Host "[REMD] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[REMD] [完成] $m" -ForegroundColor Green }
function Fail($m) { Write-Host "[REMD] [失败] $m" -ForegroundColor Red
                    Read-Host "按回车键关闭本窗口"; exit 1 }

# ---- 1) 找到装了老项目的 WSL 发行版 ----
$names = @()
try {
    $raw = & wsl.exe -l -q 2>$null
    $names = ($raw -replace "`0", "") | Where-Object { $_ -match "\S" } |
        ForEach-Object { $_.Trim() } | Where-Object { $_ -and $_ -notmatch "：" }
} catch { }
if (-not $names) { Fail "这台电脑上没有 WSL，或 WSL 不可用。" }

$picked = ""
if ($Distro) {
    if ($names -contains $Distro) { $picked = $Distro }
    else { Fail "指定的发行版不存在：$Distro（可用：$($names -join '、')）" }
} else {
    foreach ($n in $names) {
        $t = & wsl.exe -d $n -- bash -lc "test -f ~/ITIM2_MD/04_md/run_meta.json && echo YES" 2>$null
        if (($t | Out-String) -match "YES") { $picked = $n; break }
    }
}
if (-not $picked) {
    Fail ("在 WSL 里没找到老项目（~/ITIM2_MD/04_md/run_meta.json）。" +
          "REMD 需要在老版本环境里运行；如果老项目已删除，就无法使用 REMD。")
}
Ok "发行版：$picked"

# ---- 2) 把脚本路径转换成 WSL 路径并执行 ----
$local = Join-Path $PSScriptRoot "setup_remd_wsl.sh"
if (-not (Test-Path $local)) { Fail "升级包里缺少 09_deploy\wsl\setup_remd_wsl.sh" }
$unix = (& wsl.exe -d $picked -- wslpath -a -u "$local" | Out-String).Trim()
if (-not $unix) { Fail "无法把路径转换为 WSL 路径：$local" }
Info "安装脚本：$unix"
Write-Host ""

if ($Project) {
    & wsl.exe -d $picked -- bash "$unix" "$Project"
} else {
    & wsl.exe -d $picked -- bash "$unix"
}
$rc = $LASTEXITCODE
Write-Host ""
if ($rc -ne 0) {
    Fail "REMD 环境安装未成功（退出码 $rc）。把上面的报错发给维护者。"
}
Ok "REMD 环境已就绪"
Write-Host ""
Write-Host "以后要跑 REMD（在 WSL 里执行）：" -ForegroundColor White
Write-Host "  wsl -d $picked"
Write-Host "  cd ~/ITIM2_MD && bash 04_md/daemon.sh start"
Write-Host "  bash 04_md/status.sh"
Read-Host "按回车键关闭本窗口"
