# =====================================================================
# setup_native.ps1 —— 肽省心 v2.0 Windows 原生一键部署
#
# 适用场景：一台干净的 Windows（无需 WSL），把 v2.0 从仓库检出部署为
# 原生可用的产品（runtime + 代码 + 快捷方式），装完即可导入老项目开跑。
#
# 用法（PowerShell，普通用户即可）：
#   powershell -ExecutionPolicy Bypass -File 09_deploy\windows\setup_native.ps1
#   可选参数：-InstallDir D:\PepEase   -RepoDir <仓库检出目录>
#
# 做什么：
#   1. 下载 micromamba（win-64，清华镜像 → 官方回退）
#   2. 创建 conda 环境 <InstallDir>\runtime\envs\md（GROMACS win-64 CPU
#      构建 + 全部科学栈；GPU 加速后续用 build_gromacs_win.ps1 的产物叠加）
#   3. pip 安装 PySide6 + psutil（GUI 与进程管理）
#   4. 复制代码载荷（tools / 08_gui / 05_analysis/scripts / BUILD_INFO）
#   5. 创建桌面+开始菜单快捷方式（pythonw 启动，无黑窗）
#   6. 跑 pepease doctor 自检
# =====================================================================
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\PepEase",
    [string]$RepoDir = ""
)

$ErrorActionPreference = "Stop"
function Info($m)  { Write-Host "[部署] $m" -ForegroundColor Cyan }
function Ok($m)    { Write-Host "[完成] $m" -ForegroundColor Green }
function Fail($m)  { Write-Host "[失败] $m" -ForegroundColor Red; exit 1 }

# ---- 0) 定位仓库 ----
if (-not $RepoDir) {
    $RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
if (-not (Test-Path (Join-Path $RepoDir "tools\mdconfig.py"))) {
    Fail "在 $RepoDir 没找到仓库标记（tools\mdconfig.py）。请用 -RepoDir 指定检出目录。"
}
Info "仓库：$RepoDir"
Info "安装目录：$InstallDir"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

# ---- 1) micromamba ----
$mb = "$env:LOCALAPPDATA\pepease-tools\micromamba.exe"
if (-not (Test-Path $mb)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $mb) | Out-Null
    $urls = @(
        "https://mirrors.tuna.tsinghua.edu.cn/github-release/mamba-org/micromamba-releases/latest/micromamba-win-64",
        "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64"
    )
    $got = $false
    $curl = Join-Path $env:SystemRoot "System32\curl.exe"
    foreach ($u in $urls) {
        Info "下载 micromamba：$u"
        try {
            if (Test-Path $curl) {
                & $curl -L --fail --retry 2 --progress-bar --connect-timeout 30 -o $mb $u
                if ($LASTEXITCODE -ne 0) { throw "curl 退出码 $LASTEXITCODE" }
            } else {
                [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                Invoke-WebRequest -Uri $u -OutFile $mb -UseBasicParsing -TimeoutSec 600
            }
            $got = $true; break
        } catch { Write-Host "  下载失败：$($_.Exception.Message)" -ForegroundColor Yellow }
    }
    if (-not $got) { Fail "micromamba 下载失败（检查网络或手动放置到 $mb）" }
}
Ok "micromamba 就绪"

# ---- 2) conda 环境（win-64 原生）----
$envDir = "$InstallDir\runtime\envs\md"
$env:MAMBA_ROOT_PREFIX = "$InstallDir\runtime\mamba"
if (-not (Test-Path "$envDir\python.exe")) {
    Info "创建 conda 环境（要下约 2-3 GB，视网速 10-40 分钟）…"
    # GROMACS 钉死 2026.3：与老版本（WSL 里）同版本，检查点才能跨系统续跑；
    # 也与本机编译的 CUDA 版 GROMACS 2026.3 一致。
    $pkgs = @("python=3.11", "gromacs=2026.3", "mdanalysis", "mdtraj", "dssp",
              "matplotlib", "numpy", "scipy", "pandas", "pyyaml", "openpyxl")
    & $mb create -y -p $envDir -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge @pkgs
    if ($LASTEXITCODE -ne 0) {
        Info "清华镜像解析失败，改用官方 conda-forge 重试…"
        & $mb create -y -p $envDir -c conda-forge @pkgs
        if ($LASTEXITCODE -ne 0) { Fail "conda 环境创建失败" }
    }
    # PyMOL（结构示意图）可选：win-64 构建若不可得，不影响主流程
    & $mb install -y -p $envDir -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge pymol-open-source 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Host "[提醒] PyMOL 未装上：结构示意图将跳过，其余功能不受影响" -ForegroundColor Yellow }
} else {
    Info "conda 环境已存在，跳过创建"
}
Ok "conda 环境：$envDir"

# ---- 3) pip 依赖（GUI + 进程管理）----
Info "安装 PySide6 / psutil（pip）…"
& "$envDir\python.exe" -m pip install -q -i https://pypi.tuna.tsinghua.edu.cn/simple PySide6 psutil
if ($LASTEXITCODE -ne 0) { Fail "PySide6/psutil 安装失败" }

# ---- 3.5) GPU 加速：两个来源自动入位（有则启用，无则纯 CPU，不影响部署）----
# 来源 A：交付包随带的 gmx_cuda\（开发机编译好随包分发）
if (Test-Path "$RepoDir\gmx_cuda") {
    Info "随包 CUDA GROMACS 入位 → $envDir\"
    $dst = "$envDir\bin.CUDA_AVX2_256"
    if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
    Copy-Item "$RepoDir\gmx_cuda" $dst -Recurse -Force
}
# 来源 B：本机编译产物（非 MPI 与 MS-MPI 两种，按目录名区分）
#   gromacs-<v>-cuda-win64-<SIMD>      → bin.CUDA_<SIMD>        （普通任务）
#   gromacs-<v>-cuda-mpi-win64-<SIMD>  → bin.MPI_CUDA_<SIMD>    （REMD 任务）
$variants = @(
    @{ Pattern = "gromacs-*-cuda-mpi-win64-*"; Target = "bin.MPI_CUDA_AVX2_256"; Exe = "gmx_mpi.exe" },
    @{ Pattern = "gromacs-*-cuda-win64-*";     Target = "bin.CUDA_AVX2_256";     Exe = "gmx.exe" }
)
foreach ($v in $variants) {
    $built = Get-ChildItem "$RepoDir\build_gmx\$($v.Pattern)" -Directory `
        -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
    if ($built -and (Test-Path (Join-Path $built.FullName "bin\$($v.Exe)"))) {
        Info "检测到本机编译的 GROMACS（$($built.Name)）→ $($v.Target)"
        $dst = "$envDir\$($v.Target)"
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        Copy-Item (Join-Path $built.FullName "bin") $dst -Recurse -Force
    }
}

# ---- 4) 代码载荷 ----
Info "复制代码载荷…"
foreach ($d in @("tools", "05_analysis\scripts")) {
    $src = Join-Path $RepoDir $d
    $dst = Join-Path $InstallDir $d
    if (Test-Path $src) {
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
        Copy-Item $src $dst -Recurse -Force
    }
}
foreach ($d in @("$InstallDir\tools", "$InstallDir\05_analysis")) {
    Get-ChildItem $d -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force
}
$gui = "$InstallDir\08_gui"
New-Item -ItemType Directory -Force -Path $gui | Out-Null
if (Test-Path "$gui\gui") { Remove-Item "$gui\gui" -Recurse -Force }
Copy-Item "$RepoDir\08_gui\gui" "$gui\gui" -Recurse -Force
foreach ($f in @("app.py", "config.yaml", "README.md")) {
    Copy-Item "$RepoDir\08_gui\$f" "$gui\" -Force -ErrorAction SilentlyContinue
}
if (Test-Path "$RepoDir\08_gui\assets") {
    if (Test-Path "$gui\assets") { Remove-Item "$gui\assets" -Recurse -Force }
    Copy-Item "$RepoDir\08_gui\assets" "$gui\assets" -Recurse -Force
}
if (Test-Path "$RepoDir\08_gui\build\icon") {
    New-Item -ItemType Directory -Force -Path "$gui\build_icon" | Out-Null
    Copy-Item "$RepoDir\08_gui\build\icon\*" "$gui\build_icon\" -Force -ErrorAction SilentlyContinue
}
Get-ChildItem $gui -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
# BUILD_INFO（版本号从载荷代码读）
$ver = (& "$envDir\python.exe" -c "import sys; sys.path.insert(0, r'$gui'); from gui import __version__; print(__version__)")
@"
{"version": "$ver", "built_at": "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"}
"@ | Set-Content -Path "$InstallDir\BUILD_INFO.json" -Encoding UTF8
if (Test-Path "$RepoDir\09_deploy\installer\THIRD_PARTY_NOTES.md") {
    Copy-Item "$RepoDir\09_deploy\installer\THIRD_PARTY_NOTES.md" "$InstallDir\" -Force
}
Ok "代码载荷就绪"

# ---- 5) 快捷方式 ----
Info "创建快捷方式（桌面 + 开始菜单）…"
$wsh = New-Object -ComObject WScript.Shell
$icon = "$gui\build_icon\AppIcon.ico"
foreach ($lnkPath in @(
    "$([Environment]::GetFolderPath('Desktop'))\肽省心.lnk",
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\肽省心.lnk"
)) {
    $s = $wsh.CreateShortcut($lnkPath)
    $s.TargetPath = "$envDir\pythonw.exe"
    $s.Arguments = "-X utf8 `"$gui\app.py`""
    $s.WorkingDirectory = $InstallDir
    if (Test-Path $icon) { $s.IconLocation = $icon }
    $s.Save()
}
Ok "快捷方式就绪"

# ---- 6) 自检 ----
Info "运行 pepease doctor 自检…"
$wspace = "$env:USERPROFILE\Documents\PepEase"
$env:PEPEASE_WORKSPACE = $wspace
& "$envDir\python.exe" "$InstallDir\tools\doctor.py" --root $wspace

Write-Host ""
Ok "部署完成：$InstallDir"
Write-Host ""
Write-Host "接下来："
Write-Host "  1. 双击桌面「肽省心」启动界面（首启自动创建工作区 Documents\PepEase）"
Write-Host "  2. 老版本迁移：菜单「关于 → 导入旧版项目…」，旧目录填："
Write-Host "     \\wsl.localhost\<发行版名>\home\<用户名>\ITIM2_MD"
Write-Host "     （先在 WSL 里 bash 04_md/stop.sh 优雅停机写出检查点）"
Write-Host "  3. GPU 加速（可选）：先跑 09_deploy\build_gromacs_win.ps1 产出"
Write-Host "     bin.CUDA_AVX2_256\，整个目录拷进 $envDir\ 下即可自动启用"
Write-Host "  4. 自检入口：runtime\envs\md\python.exe tools\doctor.py"
