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
    # 已验证可用：ghfast 镜像的裸 exe（MZ 头）；micro.mamba.pm 官方 API 的 tar.bz2。
    # 注意：清华 github-release 镜像没有该产品（404）；GitHub 直连在国内常 302/超时。
    $rawUrls = @(
        "https://ghfast.top/https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64",
        "https://gh-proxy.com/https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64",
        "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64"
    )
    $got = $false
    $curl = Join-Path $env:SystemRoot "System32\curl.exe"
    foreach ($u in $rawUrls) {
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
    if (-not $got) {
        # 兜底：官方 API 的 tar.bz2（内含 Library\bin\micromamba.exe）
        Info "改用官方 API 压缩包…"
        $tar = "$env:TEMP\micromamba-win.tar.bz2"
        try {
            if (Test-Path $curl) {
                & $curl -L --fail --progress-bar -o $tar "https://micro.mamba.pm/api/micromamba/win-64/latest"
                if ($LASTEXITCODE -ne 0) { throw "curl 退出码 $LASTEXITCODE" }
            } else {
                Invoke-WebRequest -Uri "https://micro.mamba.pm/api/micromamba/win-64/latest" `
                    -OutFile $tar -UseBasicParsing -TimeoutSec 600
            }
            $x = "$env:TEMP\micromamba-x"
            if (Test-Path $x) { Remove-Item $x -Recurse -Force }
            New-Item -ItemType Directory -Force -Path $x | Out-Null
            tar -xjf $tar -C $x
            $cand = Get-ChildItem $x -Recurse -Filter "micromamba.exe" -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if (-not $cand) { throw "压缩包里找不到 micromamba.exe" }
            Copy-Item $cand.FullName $mb -Force
            $got = $true
        } catch { Write-Host "  兜底下载失败：$($_.Exception.Message)" -ForegroundColor Yellow }
    }
    if (-not $got) { Fail "micromamba 下载失败（检查网络或手动放置到 $mb）" }
}
Ok "micromamba 就绪"

# ---- 2) conda 环境（win-64 原生）----
$envDir = "$InstallDir\runtime\envs\md"
$env:MAMBA_ROOT_PREFIX = "$InstallDir\runtime\mamba"
if (-not (Test-Path "$envDir\python.exe")) {
    Info "创建 conda 环境（要下约 2-3 GB，视网速 10-40 分钟）…"
    # 注意：conda-forge **没有 win-64 的 GROMACS 包**（已核实），GROMACS 靠
    # build_gromacs_win.ps1 自建后放进 bin.CUDA_* / bin.MPI_* 目录；
    # pdb2pqr 同样没有 win-64 构建（仅 APBS 用，Windows 不支持 APBS）。
    # 版本上限防止 win-64 拉到 pandas 3 / numpy 3 等超出代码兼容范围的新版。
    $pkgs = @("python=3.11",
              "numpy>=2,<3", "pandas>=2,<3", "scipy>=1.11,<2",
              "matplotlib>=3.8,<4", "pyyaml", "openpyxl",
              "mdanalysis", "mdtraj", "dssp")
    & $mb create -y -p $envDir -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge @pkgs
    if ($LASTEXITCODE -ne 0) {
        Info "清华镜像解析失败，改用官方 conda-forge 重试…"
        & $mb create -y -p $envDir -c conda-forge @pkgs
        if ($LASTEXITCODE -ne 0) { Fail "conda 环境创建失败" }
    }
    # PyMOL（结构示意图）可选：win-64 构建若不可得，不影响主流程。
    # 注意：Windows PowerShell 5.1 把「原生 stderr 被重定向」包装成 ErrorRecord，
    # 在 $ErrorActionPreference="Stop" 下，micromamba 的一条安全提示就会中止部署——
    # 这里临时降级，只用退出码判断成败。
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $mb install -y -p $envDir -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge pymol-open-source 2>$null
        $pymolRc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    if ($pymolRc -ne 0) { Write-Host "[提醒] PyMOL 未装上：结构示意图将跳过，其余功能不受影响" -ForegroundColor Yellow }
} else {
    Info "conda 环境已存在，跳过创建"
}
Ok "conda 环境：$envDir"

# ---- 2.6) 直接启动 python 时的 DLL 搜索路径 ----
# 快捷方式/守护进程都是直接跑 <env>\pythonw.exe，不走 conda activate，于是
# <env>\Library\bin 不在 PATH 里：matplotlib 的 ft2font 会加载到错误版本的
# freetype.dll，第一次绘图就崩（Windows 异常 0xC06D007F，界面一闪即退）。
# 放一个 sitecustomize.py，解释器启动即补上搜索路径；重复部署不会重复追加。
$scPath = "$envDir\Lib\site-packages\sitecustomize.py"
$scBlock = @'
# -*- coding: utf-8 -*-
# >>> PepEase DLL path >>>
# 肽省心：Windows 上直接运行 <env>\python.exe / pythonw.exe（不经 conda activate）时，
# Windows 的 DLL 搜索路径里没有 <env>\Library\bin。matplotlib 的扩展模块（ft2font 等）
# 需要这里的 freetype.dll / libpng16.dll，找不到正确版本会在第一次绘图时崩溃
# （Windows 异常 0xC06D007F：DLL 缺少导出函数）。这里在解释器启动时补上搜索路径。
import os
import sys

if sys.platform == "win32":
    _prefix = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    _dll_dirs = [
        os.path.join(_prefix, "Library", "bin"),
        os.path.join(_prefix, "Library", "usr", "bin"),
        os.path.join(_prefix, "Scripts"),
        _prefix,
    ]
    for _d in _dll_dirs:
        if os.path.isdir(_d):
            try:
                os.add_dll_directory(_d)
            except (AttributeError, OSError):
                pass
    _existing = os.environ.get("PATH", "")
    _parts = _existing.split(os.pathsep) if _existing else []
    _prepend = [d for d in _dll_dirs if os.path.isdir(d) and d not in _parts]
    if _prepend:
        os.environ["PATH"] = os.pathsep.join(_prepend + _parts)
    # GROMACS 的数据目录（力场/拓扑）编译期写死在安装前缀里；产品把 bin 收进
    # 运行时后，必须用 GMXDATA 指到随包的那份 share\gromacs，否则 pdb2gmx 等
    # 依赖力场的步骤会失败。
    _gmxdata = os.path.join(_prefix, "share", "gromacs")
    if os.path.isdir(_gmxdata) and not os.environ.get("GMXDATA"):
        os.environ["GMXDATA"] = _gmxdata
    del _prefix, _dll_dirs, _d, _existing, _parts, _prepend, _gmxdata
# <<< PepEase DLL path <<<
'@
if (-not (Test-Path $scPath)) {
    Set-Content -Path $scPath -Value $scBlock -Encoding UTF8
    Ok "已写入 DLL 搜索路径修复：$scPath"
} elseif (-not (Select-String -Path $scPath -Pattern "PepEase DLL path" -SimpleMatch -Quiet)) {
    Add-Content -Path $scPath -Value "`r`n$scBlock" -Encoding UTF8
    Ok "已追加 DLL 搜索路径修复：$scPath"
} else {
    Info "DLL 搜索路径修复已存在，跳过"
}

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
# 来源 B：本机编译产物（GPU/CPU × 普通/MPI 四种，按目录名区分）
#   gromacs-<v>-cuda-win64-<SIMD>      → bin.CUDA_<SIMD>        （GPU 普通任务）
#   gromacs-<v>-cuda-mpi-win64-<SIMD>  → bin.MPI_CUDA_<SIMD>    （GPU + REMD）
#   gromacs-<v>-cpu-win64-<SIMD>       → bin.<SIMD>             （纯 CPU）
#   gromacs-<v>-cpu-mpi-win64-<SIMD>   → bin.MPI_<SIMD>         （纯 CPU + REMD）
$variants = @(
    @{ Pattern = "gromacs-*-cuda-mpi-win64-*"; Target = "bin.MPI_CUDA_AVX2_256"; Exe = "gmx_mpi.exe" },
    @{ Pattern = "gromacs-*-cpu-mpi-win64-*";  Target = "bin.MPI_AVX2_256";      Exe = "gmx_mpi.exe" },
    @{ Pattern = "gromacs-*-cuda-win64-*";     Target = "bin.CUDA_AVX2_256";     Exe = "gmx.exe" },
    @{ Pattern = "gromacs-*-cpu-win64-*";      Target = "bin.AVX2_256";         Exe = "gmx.exe" }
)
foreach ($v in $variants) {
    $built = Get-ChildItem "$RepoDir\build_gmx\$($v.Pattern)" -Directory `
        -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
    if ($built -and (Test-Path (Join-Path $built.FullName "bin\$($v.Exe)"))) {
        Info "检测到本机编译的 GROMACS（$($built.Name)）→ $($v.Target)"
        $dst = "$envDir\$($v.Target)"
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        Copy-Item (Join-Path $built.FullName "bin") $dst -Recurse -Force
        # 只拷 bin 不够：gmx 的数据目录是编译期写死的安装前缀，安装目录里没有
        # build_gmx 时找不到力场/拓扑（pdb2gmx 直接失败）。把 share\gromacs 一并
        # 收进运行时，并靠 sitecustomize 设置 GMXDATA 指到这里。
        $shareSrc = Join-Path $built.FullName "share\gromacs"
        if (Test-Path $shareSrc) {
            $shareDst = "$envDir\share\gromacs"
            New-Item -ItemType Directory -Force -Path $shareDst | Out-Null
            Copy-Item (Join-Path $shareSrc "*") $shareDst -Recurse -Force
            Ok "GROMACS 数据目录已就位：$shareDst"
        } else {
            Warn "编译产物里没有 share\gromacs（力场/拓扑会缺失）：$shareSrc"
        }
    }
}
# GROMACS 不在 conda 里（conda-forge 无 win-64 构建），必须有自建产物
$hasGmx = (Test-Path "$envDir\bin.CUDA_AVX2_256\gmx.exe") -or
          (Test-Path "$envDir\bin.MPI_CUDA_AVX2_256\gmx_mpi.exe") -or
          (Test-Path "$envDir\bin.AVX2_256\gmx.exe") -or
          (Test-Path "$envDir\bin.MPI_AVX2_256\gmx_mpi.exe")
if (-not $hasGmx) {
    Write-Host "[提醒] 还没有可用的 GROMACS：先运行 build_gromacs_win.ps1 编译（" `
        -ForegroundColor Yellow -NoNewline
    Write-Host "一键升级会自动做这一步）" -ForegroundColor Yellow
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

# ---- 4.6) 示例项目（首启播种到工作区）----
# 安装包默认 config.yaml 指向 02_structure/ITIM2_from_AF.pdb。工作区首启为空，
# 没有这个文件时「开始运行」会报「结构文件不存在」。这里随包带一份示例结构，
# GUI 的 ensure_workspace() 会把它复制到用户工作区。
$sampleDir = "$InstallDir\sample_project\02_structure"
New-Item -ItemType Directory -Force -Path $sampleDir | Out-Null
foreach ($f in @("ITIM2_from_AF.pdb", "structure_source.json")) {
    $src = Join-Path $RepoDir "02_structure\$f"
    if (Test-Path $src) { Copy-Item $src $sampleDir -Force }
}
Ok "示例结构已就位：$sampleDir"

# ---- 4.7) 出图脚本（PyMOL 渲染用，代码层）----
# gui.engine.run_figures() 按 <代码根>/06_figures/make_figures.pml 找脚本；
# 安装包里没有这个目录时，自动出图会以「未找到出图脚本」告警跳过。
$figDir = "$InstallDir\06_figures"
New-Item -ItemType Directory -Force -Path $figDir | Out-Null
foreach ($f in @("make_figures.pml", "extract_frames.sh")) {
    $src = Join-Path $RepoDir "06_figures\$f"
    if (Test-Path $src) { Copy-Item $src $figDir -Force }
}
Ok "出图脚本已就位：$figDir"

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
