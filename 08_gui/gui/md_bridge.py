# -*- coding: utf-8 -*-
"""
界面 <-> 执行层 的桥接模块。

分工：
  界面    负责【配置参数】与【展示状态】
  执行层（tools/mdruns.py）负责【真正跑计算】——支持断点续跑与脱离界面

v2.0 起执行层可能不在本机：Windows 原生界面 + REMD 时，调度器跑在
WSL2 的 md_mpi 环境里。本模块统一决定"这次任务在哪执行"，并把
同步 / 启动 / 暂停 / 停止 / 状态全部路由过去：

  sync_config()    把 config.yaml 同步成 04_md/run_meta.json + mdp
  start()          后台启动（本机 DETACHED / WSL setsid）
  pause()/resume() 冻结/解冻进程
  stop()           写下检查点后停止（可续跑）
  status()         读取 tools/mdstatus.py 的 JSON（WSL 路径会翻回 Windows）
"""
import json
import os
import subprocess
import sys

from . import runtime

# 引擎侧模块（mdplatform.*）在代码层 tools/ 下；界面可能先于 config_io
# 导入本模块，这里显式补一次 sys.path。
_TOOLS = runtime.tools_dir()
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
from mdplatform import execenv, hidden_subprocess_kwargs  # noqa: E402


def root():
    # realpath: 项目真实目录在家目录, 桌面位置是软链接; 统一用物理路径,
    # 保证交给后台调度器的路径不经过 macOS TCC 保护的「桌面」目录。
    return runtime.workspace_root()


def _load_cfg():
    try:
        from . import config_io
        return config_io.load(runtime.config_path()) or {}
    except Exception:
        return {}


def runtime_cfg(cfg=None):
    """config.yaml 扁平键 -> runtime dict（含 exec_env / wsl_*）。"""
    cfg = cfg if cfg is not None else _load_cfg()
    try:
        from . import config_io
        return config_io.runtime_dict(cfg)
    except Exception:
        return dict(cfg.get("runtime") or {})


def effective_kind(cfg=None):
    cfg = cfg if cfg is not None else _load_cfg()
    return execenv.effective_kind(
        runtime_cfg(cfg).get("exec_env"),
        remd_enabled=bool(cfg.get("remd.enabled")),
        system=execenv.system_kind())


def config_environment(cfg=None):
    """按 config.yaml 构造环境（用于同步 / 预检 / 安装）。"""
    cfg = cfg if cfg is not None else _load_cfg()
    return execenv.get_environment(
        runtime_cfg(cfg), root(),
        remd_enabled=bool(cfg.get("remd.enabled")))


def _meta_environment():
    """按 run_meta.json 里记录的实际执行环境构造环境。

    start/stop/status 一律看 run_meta：用户可能在配置页切换了执行环境，
    但当前正在跑的任务仍属于上次同步时选定的环境。
    """
    meta = read_meta() or {}
    rt = dict(meta.get("runtime") or {})
    if (rt.get("exec_env") or "").strip().lower() == execenv.WSL:
        try:
            return execenv.WslEnvironment(root=root(), runtime_cfg=rt)
        except Exception:
            # WSL 当前不可用：回退原生，至少让界面能显示"已停止"并给出日志
            pass
    return execenv.NativeEnvironment(root=root(), runtime_cfg=rt)


def _run(args, timeout=120, env=None):
    p = subprocess.run(args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout,
                       env=runtime.child_env(env),
                       **hidden_subprocess_kwargs())
    return p.returncode, (p.stdout + p.stderr).strip()


def _script(name):
    return os.path.join(runtime.tools_dir(), name)


def sync_config(config_path):
    """config.yaml -> 04_md/config.sh + run_meta.json（按目标环境执行）。"""
    try:
        env = config_environment()
    except Exception as ex:
        return 2, str(ex)
    target = root()
    if isinstance(env, execenv.WslEnvironment):
        try:
            p = env.run_script(_script("mdconfig.py"),
                               ["--config", config_path, "--root", target],
                               timeout=180)
        except Exception as ex:
            return 2, str(ex)
        return p.returncode, (p.stdout or "").strip()
    try:
        py = runtime.python_or_error()
    except RuntimeError as ex:
        return 2, str(ex)
    return _run([py, _script("mdconfig.py"),
                 "--config", config_path, "--root", target])


def _cli(*args, timeout=120, env=None):
    """调用引擎统一入口 tools/cli.py（按 run_meta 选择本机/WSL）。"""
    env = env or _meta_environment()
    target = root()
    if isinstance(env, execenv.WslEnvironment):
        try:
            p = env.run_script(_script("cli.py"),
                               ["--root", target] + list(args), timeout=timeout)
        except Exception as ex:
            return 2, str(ex)
        return p.returncode, (p.stdout or "").strip()
    try:
        py = runtime.python_or_error()
    except RuntimeError as ex:
        return 2, str(ex)
    return _run([py, _script("cli.py"), "--root", target] + list(args),
                timeout=timeout)


def _status_with(env):
    target = root()
    if isinstance(env, execenv.WslEnvironment):
        p = env.run_script(_script("mdstatus.py"),
                           ["--root", target, "--json"], timeout=60)
        out = p.stdout or ""
    else:
        try:
            py = runtime.python_or_error()
        except RuntimeError:
            return None
        code, out = _run([py, _script("mdstatus.py"),
                          "--root", target, "--json"], timeout=60)
        if code != 0:
            return None
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                st = json.loads(line)
            except ValueError:
                continue
            if isinstance(env, execenv.WslEnvironment):
                # mdstatus 在 WSL 里看到的是 /mnt/d/...；界面在 Windows 上
                # 需要 X:\... 才能打开任务日志。
                st = execenv.translate_paths_in(st)
            return st
    return None


def _other_active(target_env):
    """另一个执行环境里是否有活动调度器（防止双 daemon 抢同一批文件）。"""
    if not execenv.is_windows():
        return False
    logs = os.path.join(root(), "logs")
    native_pid = os.path.join(logs, "mdrun_scheduler.pid")
    wsl_pid = os.path.join(logs, "mdrun_scheduler.wsl.pid")
    try:
        if isinstance(target_env, execenv.WslEnvironment):
            # 本机没有 pidfile 就不用去看；避免每次启动都白跑一次 status
            if not os.path.isfile(native_pid):
                return False
            other = execenv.NativeEnvironment(root=root())
        else:
            if not os.path.isfile(wsl_pid):
                return False
            other = execenv.WslEnvironment(root=root(), runtime_cfg=runtime_cfg())
        st = _status_with(other) or {}
        return st.get("engine") in ("running", "paused")
    except Exception:
        return False


def other_environment_active(cfg=None):
    """另一个执行环境里是否有活动调度器（供「开始运行」在同步前检查）。"""
    try:
        return _other_active(config_environment(cfg))
    except Exception:
        return False


def start():
    env = _meta_environment()
    if _other_active(env):
        return 1, ("检测到另一个执行环境里仍有计算在运行。\n"
                   "同一工作区不能同时跑本机与 WSL 两套调度器；"
                   "请先停止正在运行的那一批。")
    return _cli("daemon", "start")


def stop():
    return _cli("daemon", "stop")


def pause():
    return _cli("pause")


def resume():
    return _cli("resume")


def status():
    """返回状态字典；失败返回 None。"""
    try:
        return _status_with(_meta_environment())
    except Exception:
        return None


def read_meta():
    p = os.path.join(root(), "04_md", "run_meta.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# ------------------------------------------------------------------ 环境操作
def clear_environment_cache():
    """安装/修复环境后强制重新探测（否则会命中安装前的缓存）。"""
    execenv.clear_cache()


def check_environment(cfg=None, timeout=90):
    """在目标环境里跑 envcheck.py，返回结果 dict。"""
    cfg = cfg if cfg is not None else _load_cfg()
    clear_environment_cache()
    try:
        env = config_environment(cfg)
    except Exception as ex:
        return {"ok": False, "kind": effective_kind(cfg),
                "issues": ["无法定位执行环境：%s" % ex], "warnings": []}
    require_mpi = bool(cfg.get("remd.enabled"))
    args = ["--root", root(), "--json"]
    if require_mpi:
        args.append("--require-mpi")
    try:
        if isinstance(env, execenv.WslEnvironment):
            p = env.run_script(_script("envcheck.py"), args, timeout=timeout)
        else:
            py = runtime.python_or_error()
            p = subprocess.run([py, _script("envcheck.py")] + args,
                               capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                               env=runtime.child_env(), timeout=timeout,
                               **hidden_subprocess_kwargs())
    except Exception as ex:
        return {"ok": False, "kind": effective_kind(cfg),
                "issues": ["环境检测失败：%s" % ex], "warnings": []}
    out = (p.stdout or "") + (p.stderr or "")
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                res = json.loads(line)
            except ValueError:
                continue
            res.setdefault("kind", effective_kind(cfg))
            return res
    return {"ok": False, "kind": effective_kind(cfg),
            "issues": ["环境检测没有返回 JSON：%s" % out[-600:]],
            "warnings": []}


def install_command(cfg=None):
    """返回安装/修复 REMD 环境的命令（wsl.exe ...），不可用时返回 None。"""
    cfg = cfg if cfg is not None else _load_cfg()
    env = config_environment(cfg)
    if not isinstance(env, execenv.WslEnvironment):
        return None
    return env.wrap_install()


def wrap_command(script_name, args=None, cfg=None):
    """把引擎脚本包装成当前运行环境可执行的命令（给 exporters 用）。"""
    cfg = cfg if cfg is not None else _load_cfg()
    env = _meta_environment()
    if not os.path.isfile(os.path.join(root(), "04_md", "run_meta.json")):
        env = config_environment(cfg)
    script = _script(script_name)
    if isinstance(env, execenv.WslEnvironment):
        return env.wrap_script(script, list(args or []), cwd=root())
    return env.wrap_script(script, list(args or []))
