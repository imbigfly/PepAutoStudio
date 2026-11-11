# -*- coding: utf-8 -*-
"""
执行环境适配层 —— 让同一套引擎在本机与 WSL2 虚拟环境之间切换。

背景
----
Windows 原生 GROMACS 只有 thread_mpi，REMD（-multidir）必须用外部 MPI 版
GROMACS。项目里唯一可用的 REMD 环境是 WSL2 里的 conda 环境（md_mpi）。
v2.0 之前界面会直接拒绝 Windows REMD，用户只能手动进 WSL 跑 daemon。
本模块把"在哪台环境里执行"收成一个对象：

    NativeEnvironment   本机 python / gmx
    WslEnvironment      wsl.exe -d <distro> -- bash -c <script>

约定
----
- 工作区仍在 Windows 目录，WSL 通过 /mnt/<盘符> 访问；不搬数据。
- WSL 子进程显式导出 PATH / PEPEASE_* / GMXLIB 等变量，不依赖 .bashrc。
- 所有路径都经 win_to_wsl()/wsl_to_win() 转换，中文与空格用 shlex.quote。
- 本模块只依赖标准库，GUI 与引擎都能 import。
"""
import json
import os
import platform
import posixpath
import re
import shlex
import shutil
import subprocess
import sys

from . import hidden_subprocess_kwargs

NATIVE = "native"
WSL = "wsl"
AUTO = "auto"

# WSL 里引擎环境 / GROMACS 环境的默认位置（ext4，避免 /mnt 上的 conda 硬链接问题）
DEFAULT_ENV_ROOT = "~/.pepease/runtime"
MANIFEST_NAME = "remd_env.json"

_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
_WSL_UNC_RE = re.compile(r"^\\\\wsl(?:\$|\.localhost)\\[^\\]+\\(.*)$", re.I)
_MNT_RE = re.compile(r"^/mnt/([A-Za-z])(?:/(.*))?$")

_CACHE = {}


class ExecEnvError(RuntimeError):
    """执行环境不可用（可直接展示给用户）。"""


# ------------------------------------------------------------------ 基础判断
def is_windows():
    return os.name == "nt"


def system_kind():
    """与 mdplatform.__init__.system_kind 保持一致的轻量实现（避免循环 import）。"""
    s = platform.system().lower()
    if s == "darwin":
        return "macos"
    if s == "windows":
        return "windows"
    return "linux"


def inside_wsl():
    """当前进程是否已经在 WSL 里（由桥接层显式设置）。"""
    return os.environ.get("PEPEASE_EXEC_ENV", "").strip().lower() == WSL


def normalize_mode(value):
    """界面中文值 / 配置值 -> auto|native|wsl。"""
    s = str(value or "").strip()
    low = s.lower()
    if low in (WSL, "wsl2") or "wsl" in low:
        return WSL
    if low in (NATIVE, "local") or "本机" in s:
        return NATIVE
    if low in (AUTO, "自动") or "自动" in s:
        return AUTO
    return AUTO


def effective_kind(mode, remd_enabled=False, system=None):
    """解析实际执行环境。

    - 已经在 WSL 里（PEPEASE_EXEC_ENV=wsl）：强制 wsl。
    - 显式 wsl：仅 Windows 本机有意义；其他平台回退 native（由校验层报错）。
    - auto：Windows + REMD -> wsl；其余 -> native。
    """
    if inside_wsl():
        return WSL
    m = normalize_mode(mode)
    syskind = system or system_kind()
    if m == WSL:
        return WSL if syskind == "windows" else NATIVE
    if m == NATIVE:
        return NATIVE
    if remd_enabled and syskind == "windows":
        return WSL
    return NATIVE


def wsl_exe():
    """wsl.exe 的绝对路径（找不到返回 None）。"""
    if not is_windows():
        return None
    cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                        "System32", "wsl.exe")
    if os.path.isfile(cand):
        return cand
    return shutil.which("wsl.exe") or shutil.which("wsl")


# ------------------------------------------------------------------ WSL 路径
def win_to_wsl(path):
    """Windows 路径 -> WSL 路径。

    D:\\a b\\c -> /mnt/d/a b/c
    \\\\wsl$\\Ubuntu\\home\\u -> /home/u
    已经是 /... 的原样返回；UNC 网络盘无法从 WSL 访问，直接报错。
    """
    p = str(path or "").strip()
    if not p:
        return p
    if p.startswith("/"):
        return p.replace("\\", "/")
    # 先认盘符：在 WSL 的 POSIX Python 里 os.path.isabs("D:\\...") 是 False，
    # 若先 abspath 会把盘符路径拼到当前目录后面。
    m = _DRIVE_RE.match(p)
    if m:
        drive, rest = m.group(1).lower(), m.group(2).replace("\\", "/")
        return "/mnt/%s/%s" % (drive, rest)
    m = _WSL_UNC_RE.match(p)
    if m:
        return "/" + m.group(1).replace("\\", "/")
    if p.startswith("\\\\"):
        raise ExecEnvError(
            "WSL 无法访问网络路径：%s\n请把工作区放到本机磁盘（如 D:\\...）后再用 REMD。" % p)
    if not os.path.isabs(p):
        p = os.path.abspath(p)
    m = _DRIVE_RE.match(p)
    if not m:
        raise ExecEnvError("无法把路径转换为 WSL 路径：%s" % p)
    drive, rest = m.group(1).lower(), m.group(2).replace("\\", "/")
    return "/mnt/%s/%s" % (drive, rest)


def wsl_to_win(path):
    """/mnt/d/a/b -> D:\\a\\b；ext4 路径（/home/...）原样返回。"""
    p = str(path or "").strip()
    if not p:
        return p
    m = _MNT_RE.match(p)
    if not m:
        return p
    drive = m.group(1).upper()
    rest = (m.group(2) or "").replace("/", "\\")
    return "%s:\\%s" % (drive, rest) if rest else "%s:\\" % drive


def is_wsl_path(path):
    return str(path or "").startswith("/mnt/") or str(path or "").startswith("/")


def translate_paths_in(obj):
    """递归把 JSON 结构里的 /mnt/<盘符>/... 翻成 Windows 路径（给 GUI 用）。"""
    if isinstance(obj, dict):
        return {k: translate_paths_in(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [translate_paths_in(v) for v in obj]
    if isinstance(obj, str) and obj.startswith("/mnt/"):
        return wsl_to_win(obj)
    return obj


# ------------------------------------------------------------------ WSL 发行版
def _decode_wsl_output(raw):
    if not raw:
        return ""
    if raw.startswith(b"\xff\xfe") or (len(raw) > 1 and raw[1:2] == b"\x00"):
        try:
            return raw.decode("utf-16-le", "replace")
        except Exception:
            pass
    try:
        return raw.decode("utf-8", "replace")
    except Exception:
        return raw.decode("utf-16-le", "replace")


def list_distros(timeout=20):
    """返回 WSL 发行版名称列表（去重、去空行）。"""
    exe = wsl_exe()
    if not exe:
        return []
    try:
        p = subprocess.run([exe, "-l", "-q"], capture_output=True,
                           timeout=timeout, **hidden_subprocess_kwargs())
    except Exception:
        return []
    text = _decode_wsl_output(p.stdout or b"") + "\n" + \
        _decode_wsl_output(p.stderr or b"")
    out = []
    for line in text.replace("\x00", "").splitlines():
        s = line.strip()
        if not s or s.startswith("Windows Subsystem") or s.startswith("适用于"):
            continue
        if s not in out:
            out.append(s)
    return out


def default_distro(preferred=""):
    """配置里的发行版优先；否则第一个可用发行版。"""
    names = list_distros()
    pref = str(preferred or "").strip()
    if pref and pref in names:
        return pref
    if pref and not names:
        return pref
    if names:
        return names[0]
    raise ExecEnvError(
        "没有找到可用的 WSL 发行版。\n"
        "请先在 Windows 终端执行：wsl --install -d Ubuntu-22.04\n"
        "装完重启后，再回到本页点「检测环境」。")


def wsl_home(distro, timeout=30):
    """WSL 用户 home（用于展开配置里的 ~）。"""
    key = "home:" + str(distro)
    if key in _CACHE:
        return _CACHE[key]
    exe = wsl_exe()
    if not exe:
        raise ExecEnvError("当前不是 Windows，无法解析 WSL 路径。")
    try:
        p = subprocess.run(
            [exe, "-d", distro, "--", "bash", "-c",
             _dollar_escape('printf %s "$HOME"')],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, **hidden_subprocess_kwargs())
    except Exception as ex:
        raise ExecEnvError("无法连接 WSL 发行版 %s：%s" % (distro, ex))
    home = (p.stdout or "").strip()
    if p.returncode != 0 or not home.startswith("/"):
        err = (p.stderr or p.stdout or "").strip()
        raise ExecEnvError("无法连接 WSL 发行版 %s：%s"
                           % (distro, err or "wsl.exe 返回 %s" % p.returncode))
    _CACHE[key] = home
    return home


def expand_wsl_path(path, distro):
    """展开 WSL 路径里的 ~（在 Windows 侧解析，不依赖 shell）。"""
    p = str(path or "").strip()
    if not p:
        return p
    home = None
    if p == "~":
        home = wsl_home(distro)
        return home
    if p.startswith("~/"):
        home = wsl_home(distro)
        return home.rstrip("/") + "/" + p[2:]
    return p


def _pjoin(*parts):
    """WSL/Linux 路径拼接（Windows 上 os.path.join 会用反斜杠）。"""
    return posixpath.join(*[str(p) for p in parts if str(p)])


def _looks_win_path(value):
    s = str(value or "")
    return bool(re.match(r"^[A-Za-z]:[\\/]", s)) or s.startswith("\\\\")


def _convert_arg(value):
    """把命令参数里的 Windows 绝对路径转成 WSL 路径。

    引擎脚本的参数（--root/--config/--trj/--tpr/...）经常是工作区绝对路径；
    不转换的话 WSL 里会把它当成相对路径，拼出
    /mnt/d/.../D:\\DNA-TEST-LOCAL 这种非法目录。
    """
    s = str(value)
    if not is_windows():
        return s
    if _looks_win_path(s):
        return win_to_wsl(s)
    if "=" in s:
        head, _, tail = s.partition("=")
        if _looks_win_path(tail):
            return head + "=" + win_to_wsl(tail)
    return s


# ------------------------------------------------------------------ 探测 WSL 环境
def _probe_script(env_root, workspace_wsl):
    """一次性探测 home / manifest / 常见环境目录，输出 KEY=VALUE 行。"""
    roots = []
    if env_root:
        roots.append(env_root)
    roots += ['"$HOME/.pepease/runtime"', '"$HOME/ITIM2_MD/01_setup"']
    if workspace_wsl:
        roots.append(shlex.quote(workspace_wsl.rstrip("/") + "/01_setup"))

    lines = [
        'set +e',
        'echo "HOME=$HOME"',
        'echo "MANIFEST_BEGIN"',
        'cat "$HOME/.pepease/runtime/%s" 2>/dev/null' % MANIFEST_NAME,
        'echo',
        'echo "MANIFEST_END"',
    ]
    for i, r in enumerate(roots):
        q = r if r.startswith('"') else shlex.quote(r)
        lines += [
            'B=%s' % q,
            # 引擎环境：md_remd / md / md_mpi 都可能有 python
            'for e in "$B/envs/md_remd" "$B/envs/md" "$B/envs/md_mpi"; do',
            '  [ -x "$e/bin/python" ] && echo "ENGINE=$e"',
            '  [ -x "$e/bin/python3" ] && echo "ENGINE=$e"',
            'done',
            # GROMACS 环境：md_mpi 优先（REMD 必须外部 MPI）
            'for e in "$B/envs/md_mpi" "$B/envs/md_remd" "$B/envs/md"; do',
            '  if [ -x "$e/bin/gmx_mpi" ]; then echo "GMXENV=$e"; fi',
            'done',
            # 只有 gmx、没有 gmx_mpi 时也登记，作为最后兜底
            'for e in "$B/envs/md_remd" "$B/envs/md" "$B/envs/md_mpi"; do',
            '  if [ ! -x "$e/bin/gmx_mpi" ] && [ -x "$e/bin/gmx" ]; then echo "GMXENV=$e"; fi',
            'done',
            'for m in "$B/bin/micromamba" "$B/micromamba"; do',
            '  [ -x "$m" ] && echo "MICROMAMBA=$m"',
            'done',
        ]
    lines.append("exit 0")
    return "\n".join(lines)


def _dollar_escape(script):
    """转义 `$`，防止 wsl.exe 在参数到达 bash 前就把 $VAR 吃掉。

    WSL 的 Windows 侧参数处理会对 `bash -c` 字符串里的 `$VAR` 做一次
    "预处理"（实测未定义的 $x 会直接消失）。把 `$` 写成 `\\$` 后，bash
    收到的仍是 `$`，变量展开/命令替换/`$PATH` 都照常工作。
    """
    return str(script).replace("$", r"\$")


def _run_in_wsl(distro, script, timeout=30):
    exe = wsl_exe()
    if not exe:
        raise ExecEnvError("当前不是 Windows，无法使用 WSL 执行环境。")
    try:
        p = subprocess.run([exe, "-d", distro, "--", "bash", "-c",
                            _dollar_escape(script)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, **hidden_subprocess_kwargs())
    except Exception as ex:
        raise ExecEnvError("WSL 命令执行失败（%s）：%s" % (distro, ex))
    if p.returncode != 0:
        msg = (p.stderr or p.stdout or "").strip()
        raise ExecEnvError("WSL 命令执行失败（%s）：%s"
                           % (distro, msg or "退出码 %s" % p.returncode))
    return p.stdout or ""


def probe_wsl(rt=None, root=None, distro=None, timeout=30):
    """探测 WSL 里的环境，返回 dict（不要求 env 一定存在）。"""
    rt = dict(rt or {})
    distro = default_distro((rt.get("wsl_distro") or distro or "").strip())
    home = wsl_home(distro)
    env_root = expand_wsl_path(rt.get("wsl_env_root") or DEFAULT_ENV_ROOT, distro)
    workspace_wsl = win_to_wsl(root) if root else ""

    key = "probe:%s:%s:%s" % (distro, env_root, workspace_wsl)
    if key in _CACHE:
        return _CACHE[key]

    out = _run_in_wsl(distro, _probe_script(env_root, workspace_wsl),
                      timeout=timeout)
    engines, gmxenvs, mambas = [], [], []
    manifest = {}
    in_manifest = False
    manifest_lines = []
    for line in out.splitlines():
        line = line.rstrip("\r")
        if line.strip() == "MANIFEST_BEGIN":
            in_manifest = True
            continue
        if line.strip() == "MANIFEST_END":
            in_manifest = False
            continue
        if in_manifest:
            manifest_lines.append(line)
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k == "ENGINE" and v not in engines:
            engines.append(v)
        elif k == "GMXENV" and v not in gmxenvs:
            gmxenvs.append(v)
        elif k == "MICROMAMBA" and v not in mambas:
            mambas.append(v)
    if manifest_lines:
        try:
            manifest = json.loads("\n".join(manifest_lines)) or {}
        except ValueError:
            manifest = {}

    info = {
        "distro": distro,
        "home": home,
        "env_root": env_root,
        "workspace_wsl": workspace_wsl,
        "engines": engines,
        "gmxenvs": gmxenvs,
        "mambas": mambas,
        "manifest": manifest,
    }
    _CACHE[key] = info
    return info


def resolve_wsl_settings(rt=None, root=None, distro=None, probe=None):
    """把配置 + 探测结果收敛成实际要用的 WSL 路径。"""
    rt = dict(rt or {})
    manifest = {}
    if inside_wsl():
        # 已经在 WSL 里：本地文件系统直接判断，不需要 wsl.exe。
        home = os.path.expanduser("~")
        env_root = os.path.expanduser(
            str(rt.get("wsl_env_root") or DEFAULT_ENV_ROOT))
        wsl_distro = (rt.get("wsl_distro")
                      or os.environ.get("PEPEASE_WSL_DISTRO")
                      or os.environ.get("WSL_DISTRO_NAME") or "")
        info = {"distro": wsl_distro, "home": home,
                "env_root": env_root, "workspace_wsl": root or "",
                "engines": [], "gmxenvs": [], "mambas": [], "manifest": {}}
        for d in ("md_remd", "md", "md_mpi"):
            p = _pjoin(env_root, "envs", d)
            if os.path.isfile(_pjoin(p, "bin", "python")) or \
                    os.path.isfile(_pjoin(p, "bin", "python3")):
                info["engines"].append(p)
        for d in ("md_mpi", "md_remd", "md"):
            p = _pjoin(env_root, "envs", d)
            if os.path.isfile(_pjoin(p, "bin", "gmx_mpi")):
                info["gmxenvs"].append(p)
        for p in (_pjoin(env_root, "bin", "micromamba"),
                  _pjoin(env_root, "micromamba")):
            if os.path.isfile(p):
                info["mambas"].append(p)
        # 兼容旧项目
        base = _pjoin(home, "ITIM2_MD", "01_setup")
        for d in ("md", "md_mpi"):
            p = _pjoin(base, "envs", d)
            if os.path.isfile(_pjoin(p, "bin", "python")):
                info["engines"].append(p)
            if os.path.isfile(_pjoin(p, "bin", "gmx_mpi")):
                info["gmxenvs"].append(p)
        m = _pjoin(base, "bin", "micromamba")
        if os.path.isfile(m):
            info["mambas"].append(m)
        try:
            with open(_pjoin(home, ".pepease", "runtime", MANIFEST_NAME),
                      encoding="utf-8") as f:
                info["manifest"] = json.load(f) or {}
        except Exception:
            info["manifest"] = {}
        probe = info
    else:
        info = probe or probe_wsl(rt, root, distro)
        env_root = info["env_root"]
    manifest = info.get("manifest") or {}

    def _expand(p):
        if not p:
            return ""
        return os.path.expanduser(p) if inside_wsl() else \
            expand_wsl_path(p, info["distro"])

    # ---- 引擎环境 ----
    engine = ""
    explicit = _expand(str(rt.get("wsl_env_prefix") or "").strip())
    if explicit:
        if inside_wsl():
            if (os.path.isfile(_pjoin(explicit, "bin", "python"))
                    or os.path.isfile(_pjoin(explicit, "bin", "python3"))):
                engine = explicit
        else:
            # Windows 侧不能 stat /home；信任用户显式配置，由 envcheck 验证
            engine = explicit
    if not engine:
        engine = str(manifest.get("engine_env") or "").strip()
    if not engine:
        engine = next(iter(info.get("engines", [])), "")
    if not engine:
        engine = _pjoin(env_root, "envs", "md")

    # ---- GROMACS ----
    explicit_gmx = _expand(str(rt.get("wsl_gmx_path") or "").strip())
    gmx = explicit_gmx or str(manifest.get("gmx") or "").strip()
    if not gmx:
        gmx_env0 = next(iter(info.get("gmxenvs", [])), "")
        if gmx_env0:
            gmx = _pjoin(gmx_env0, "bin", "gmx_mpi")
    if not gmx:
        gmx = _pjoin(env_root, "envs", "md_mpi", "bin", "gmx_mpi")

    # ---- Python ----
    python = _expand(str(rt.get("wsl_python") or "").strip())
    if not python:
        py = _pjoin(engine, "bin", "python")
        if inside_wsl() and not os.path.isfile(py):
            py = _pjoin(engine, "bin", "python3")
        python = py

    # ---- micromamba / mamba root ----
    micromamba = _expand(str(rt.get("wsl_micromamba") or "").strip())
    if not micromamba:
        micromamba = str(manifest.get("micromamba") or "").strip()
    if not micromamba:
        micromamba = next(iter(info.get("mambas", [])), "")
    if not micromamba:
        micromamba = _pjoin(env_root, "bin", "micromamba")

    mamba_root = _expand(str(rt.get("wsl_mamba_root") or "").strip())
    if not mamba_root:
        mamba_root = str(manifest.get("mamba_root") or "").strip()
    if not mamba_root:
        # <base>/bin/micromamba -> <base>/mamba；否则用 env_root/mamba
        if micromamba.endswith("/bin/micromamba"):
            mamba_root = _pjoin(posixpath.dirname(posixpath.dirname(micromamba)),
                                "mamba")
        else:
            mamba_root = _pjoin(env_root, "mamba")

    gmx_env = ""
    if gmx:
        parent = posixpath.dirname(gmx)
        gmx_env = posixpath.dirname(parent) if posixpath.basename(parent) == "bin" else parent
    return {
        "distro": info["distro"],
        "home": info["home"],
        "env_root": env_root,
        "engine_env": engine,
        "gmx_env": gmx_env,
        "python": python,
        "gmx": gmx,
        "micromamba": micromamba,
        "mamba_root": mamba_root,
        "source": ("config" if explicit or explicit_gmx else
                   ("manifest" if manifest else "detected")),
    }


def resolve_runtime(runtime_cfg=None, root=None, remd_enabled=False,
                    system=None, mode=None):
    """把 config.yaml 的 runtime.* 收敛成 run_meta 里要落盘的 runtime 字典。

    - 原生：原样保留 gmx_path。
    - WSL：写入实际要用的 WSL python/gmx/env 前缀，并把 gmx_path 指向 WSL 的
      gmx_mpi（只影响 run_meta，不改 config.yaml）。
    """
    rt = dict(runtime_cfg or {})
    m = normalize_mode(mode if mode is not None else rt.get("exec_env"))
    kind = effective_kind(m, remd_enabled=remd_enabled, system=system)
    out = dict(rt)
    out["exec_env"] = kind
    if kind != WSL:
        return out
    settings = resolve_wsl_settings(rt, root)
    out.update({
        "exec_env": WSL,
        "wsl_distro": settings["distro"],
        "wsl_env_root": settings["env_root"],
        "wsl_env_prefix": settings["engine_env"],
        "wsl_gmx_path": settings["gmx"],
        "wsl_python": settings["python"],
        "wsl_micromamba": settings["micromamba"],
        "wsl_mamba_root": settings["mamba_root"],
        # run_meta 的 gmx_path 是"本次实际执行"的 gmx，不是原生配置
        "gmx_path": settings["gmx"],
    })
    return out


# ------------------------------------------------------------------ 命令包装
def _export_lines(env):
    lines = []
    for k, v in (env or {}).items():
        if v is None or k == "PATH":
            continue
        lines.append("export %s=%s" % (k, shlex.quote(str(v))))
    return lines


def shell_script(argv, cwd=None, env=None):
    """把 argv 包成 `bash -c` 脚本；路径/参数全部单引号转义。

    PATH 单独处理：配置值只是前缀，必须保留 WSL 自带的 PATH（动态加入
    $PATH 不能用单引号，否则会被当成字面量）。
    """
    lines = ["set -e"]
    if cwd:
        lines.append("cd " + shlex.quote(str(cwd)))
    lines += _export_lines(env)
    prefix = (env or {}).get("PATH")
    if prefix:
        lines.append("export PATH=%s:$PATH" % shlex.quote(str(prefix)))
    lines.append("exec " + " ".join(shlex.quote(str(a)) for a in argv))
    return "\n".join(lines)


def wsl_env_vars(settings, root=None, extra=None):
    """WSL 内引擎子进程统一环境变量。"""
    engine = settings.get("engine_env") or ""
    gmx_env = settings.get("gmx_env") or ""
    gmx = settings.get("gmx") or ""
    mamba_root = settings.get("mamba_root") or ""
    micromamba = settings.get("micromamba") or ""
    path = [_pjoin(engine, "bin")]
    if gmx_env:
        path.append(_pjoin(gmx_env, "bin"))
    env = {
        "PEPEASE_EXEC_ENV": WSL,
        "PEPEASE_WSL_DISTRO": settings.get("distro") or "",
        "PEPEASE_ENV_PREFIX": engine,
        "PEPEASE_MAMBA_ROOT": mamba_root,
        "PEPEASE_MICROMAMBA": micromamba,
        "PEPEASE_GMX": gmx,
        # gui.engine.find_gmx 直接认这个旧变量
        "ITIM2_GMX": gmx,
        "MAMBA_ROOT_PREFIX": mamba_root,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    }
    if gmx_env:
        env["OPAL_PREFIX"] = gmx_env
    if root:
        env["PEPEASE_WORKSPACE"] = win_to_wsl(root) if is_windows() else root
    # 项目力场（WSL 里必须是 /mnt/... 路径）
    try:
        from . import fflib
        lib = fflib()
        env["GMXLIB"] = win_to_wsl(lib) if is_windows() else lib
    except Exception:
        pass
    env["PATH"] = ":".join(path)
    if extra:
        env.update(extra)
    return env


class NativeEnvironment(object):
    kind = NATIVE

    @staticmethod
    def _utf8_env(env=None):
        """本机子进程统一 UTF-8。

        Windows 中文系统的默认 ANSI 是 GBK：界面里显示的引擎输出（mdstatus 的
        预计剩余、条件名、分析日志…）大部分来自「python 子进程往管道写 JSON」。
        不强制 UTF-8 时子进程按 GBK 写、父进程按 UTF-8 读，就是满屏 �。
        """
        e = dict(os.environ if env is None else env)
        e["PYTHONUTF8"] = "1"
        e["PYTHONIOENCODING"] = "utf-8"
        return e

    def __init__(self, root=None, runtime_cfg=None):
        self.root = root
        self.runtime_cfg = dict(runtime_cfg or {})

    @property
    def python(self):
        try:
            from . import env_dir
            env = env_dir(self.root)
            cands = ([os.path.join(env, "python.exe"),
                      os.path.join(env, "Scripts", "python.exe")]
                     if is_windows() else
                     [os.path.join(env, "bin", "python"),
                      os.path.join(env, "bin", "python3")])
            for p in cands:
                if os.path.isfile(p):
                    return p
        except Exception:
            pass
        return sys.executable

    def wrap_script(self, script_path, args=None):
        # -X utf8：QProcess 等调用方不一定能传环境变量，命令自带开关更稳。
        return [self.python, "-X", "utf8", str(script_path)] + list(args or [])

    def run_script(self, script_path, args=None, cwd=None, env=None,
                   timeout=None, merge=True):
        argv = self.wrap_script(script_path, args)
        p = subprocess.run(
            argv, cwd=cwd, env=self._utf8_env(env), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            **hidden_subprocess_kwargs())
        if merge:
            p.stdout = p.stdout + p.stderr
        return p

    def describe(self):
        return "本机（%s）" % platform.system()


class WslEnvironment(object):
    kind = WSL

    def __init__(self, root=None, runtime_cfg=None, distro=None, settings=None):
        self.root = root
        self.runtime_cfg = dict(runtime_cfg or {})
        self._settings = settings or resolve_wsl_settings(
            self.runtime_cfg, root, distro)
        self.distro = self._settings["distro"]

    @property
    def settings(self):
        return self._settings

    @property
    def python(self):
        return self._settings.get("python") or ""

    @property
    def gmx(self):
        return self._settings.get("gmx") or ""

    def env_vars(self, extra=None):
        return wsl_env_vars(self._settings, self.root, extra)

    def _script(self, argv, cwd=None, extra_env=None):
        return shell_script(argv, cwd=cwd, env=self.env_vars(extra_env))

    def wrap_script(self, script_path, args=None, cwd=None, extra_env=None):
        """返回可直接交给 QProcess / subprocess 的 wsl.exe 命令。"""
        script_wsl = win_to_wsl(script_path) if is_windows() else str(script_path)
        argv = [self.python, script_wsl] + [_convert_arg(a) for a in (args or [])]
        cwd_wsl = win_to_wsl(cwd) if (cwd and is_windows()) else cwd
        return [wsl_exe(), "-d", self.distro, "--", "bash", "-c",
                _dollar_escape(self._script(argv, cwd_wsl, extra_env))]

    def run_script(self, script_path, args=None, cwd=None, env=None,
                   timeout=None, merge=True):
        if not self.python:
            raise ExecEnvError("WSL 里没有找到 Python 引擎环境。")
        argv = self.wrap_script(script_path, args, cwd)
        p = subprocess.run(argv, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           **hidden_subprocess_kwargs())
        if merge:
            p.stdout = (p.stdout or "") + (p.stderr or "")
        return p

    def wrap_install(self):
        """安装/修复 REMD 环境的 wsl.exe 命令。"""
        from . import code_root
        distro = self.distro
        env_root = self._settings.get("env_root") or \
            expand_wsl_path(DEFAULT_ENV_ROOT, distro)
        workspace = win_to_wsl(self.root) if self.root else ""
        script = os.path.join(code_root(), "09_deploy", "wsl",
                              "setup_remd_env.sh")
        if not os.path.isfile(script):
            raise ExecEnvError("安装脚本缺失：%s" % script)
        script_wsl = win_to_wsl(script)
        argv = ["bash", script_wsl, "--workspace", workspace,
                "--env-root", env_root]
        return [wsl_exe(), "-d", distro, "--", "bash", "-c",
                "exec " + " ".join(shlex.quote(str(a)) for a in argv)]

    def describe(self):
        s = self._settings
        return "WSL2（%s，%s）" % (s.get("distro") or "?", s.get("engine_env") or "环境未就绪")


def get_environment(runtime_cfg=None, root=None, mode=None, remd_enabled=False,
                    distro=None):
    """按配置返回执行环境对象。"""
    rt = dict(runtime_cfg or {})
    m = normalize_mode(mode if mode is not None else rt.get("exec_env"))
    kind = effective_kind(m, remd_enabled=remd_enabled)
    if kind == WSL and is_windows():
        return WslEnvironment(root=root, runtime_cfg=rt, distro=distro)
    return NativeEnvironment(root=root, runtime_cfg=rt)


def clear_cache():
    _CACHE.clear()
