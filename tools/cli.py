#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""pepease 引擎统一入口（v2.0）。

一个命令顶替 04_md 下的一堆薄壳脚本，三平台（macOS / Linux / Windows 原生）
行为一致，不依赖 bash：

    python tools/cli.py [--root 工作区根] <命令>

命令：
    daemon start            后台启动调度（macOS=launchd，Linux/WSL=setsid，
                            Windows=DETACHED_PROCESS；关掉界面照跑）
    daemon stop             停止后台调度（不停止正在写的检查点之外的 gmx？——
                            gmx 由 stop 命令礼貌终止）
    daemon status [--json]  调度器在不在
    run                     前台跑一次调度（调试用；平时用 daemon start）
    status [--json]         模拟进度状态
    pause / resume / stop   冻结 / 解冻 / 礼貌停止（写检查点，可续跑）
    finalize                全部轨迹完成后补做：出图 -> 分析 -> 报告
    build-system            重建模拟体系（pdb2gmx → solvate → genion → EM）
    report                  只重新生成分析报告
    import-legacy           v1.x 老项目导入 v2.0 工作区（检查点续跑）

根目录解析：--root > ITIM2_ROOT 环境变量 > PEPEASE_WORKSPACE > 当前目录
（须像工作区：有 04_md/）。v1.x 的 04_md/*.sh 保留为薄壳转发到这里，逐步退役。
"""
import json
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_CODE = os.path.dirname(_HERE)                       # 代码层根（tools/ 上一层）
from mdplatform import hidden_subprocess_kwargs  # noqa: E402


def _looks_like_workspace(path):
    return bool(path) and os.path.isdir(os.path.join(path, "04_md"))


def resolve_root(explicit=None):
    """工作区根解析：--root > ITIM2_ROOT > PEPEASE_WORKSPACE > 当前目录。"""
    for cand in (explicit,
                 os.environ.get("ITIM2_ROOT", "").strip(),
                 os.environ.get("PEPEASE_WORKSPACE", "").strip(),
                 os.getcwd()):
        if cand and _looks_like_workspace(cand):
            return os.path.realpath(cand)
    raise SystemExit(
        "找不到工作区根（应有 04_md/ 子目录）。\n"
        "  用 --root 指定，或设置 ITIM2_ROOT / PEPEASE_WORKSPACE 环境变量，\n"
        "  或在 工作区根 目录里执行本命令。")


def _engine_py(root=None):
    """优先用 runtime 环境的 python 跑引擎（依赖齐全）；失败用当前解释器。"""
    try:
        from mdplatform import env_dir
        env = env_dir(root)
        if os.name == "nt":
            cands = [os.path.join(env, "python.exe"),
                     os.path.join(env, "Scripts", "python.exe")]
        else:
            cands = [os.path.join(env, "bin", "python"),
                     os.path.join(env, "bin", "python3")]
        for p in cands:
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    except Exception:
        pass
    return sys.executable


def _run_mdruns(root, *args, timeout=None):
    argv = [_engine_py(root), os.path.join(_HERE, "mdruns.py"), "--root", root] \
        + list(args)
    return subprocess.run(argv, **hidden_subprocess_kwargs()).returncode


def _run_status(root, json_out):
    argv = [_engine_py(root), os.path.join(_HERE, "mdstatus.py"),
            "--root", root] + (["--json"] if json_out else [])
    return subprocess.run(argv, **hidden_subprocess_kwargs()).returncode


def cmd_daemon(root, action, json_out=False):
    if action == "status":
        from mdplatform import procman
        mgr = procman.get_manager(root)
        if json_out:
            print(json.dumps({"active": mgr.is_active(), "kind": mgr.kind},
                             ensure_ascii=False))
        else:
            print("运行中（%s）" % mgr.kind if mgr.is_active() else "未运行")
        return 0
    if action == "start":
        return _run_mdruns(root, "start")
    if action == "stop":
        return _run_mdruns(root, "stop")
    raise SystemExit("daemon 的子命令只能是 start / stop / status")


def _config_file(root):
    for cand in (os.path.join(root, "08_gui", "config.yaml"),
                 os.path.join(root, "config.yaml")):
        if os.path.isfile(cand):
            return cand
    return None


def _runtime_cfg(root):
    """读 config.yaml 的 runtime.*（扁平键 + 嵌套写法都认）。"""
    p = _config_file(root)
    if not p:
        return {}
    try:
        import yaml
        with open(p, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except Exception:
        return {}
    from mdplatform import execenv
    keys = ("device", "gpu_id", "ntomp", "parallel", "gmx_path", "mdrun_flags",
            "exec_env", "wsl_distro", "wsl_env_root", "wsl_env_prefix",
            "wsl_gmx_path", "wsl_python", "wsl_micromamba", "wsl_mamba_root")
    out = dict(cfg.get("runtime")) if isinstance(cfg.get("runtime"), dict) else {}
    for k in keys:
        v = cfg.get("runtime." + k)
        if v is not None:
            out[k] = v
    out["exec_env"] = execenv.normalize_mode(out.get("exec_env"))
    return out


def cmd_env(root, action, json_out=False, yes=False, distro=""):
    from mdplatform import execenv
    rt = _runtime_cfg(root)
    if distro:
        rt["wsl_distro"] = distro
    cfg_p = _config_file(root)
    remd = False
    if cfg_p:
        try:
            import yaml
            with open(cfg_p, encoding="utf-8") as f:
                remd = bool((yaml.safe_load(f) or {}).get("remd.enabled"))
        except Exception:
            pass

    if action == "list":
        try:
            distros = execenv.list_distros()
        except Exception:
            distros = []
        info = {"distros": distros, "workspace": root,
                "effective": execenv.effective_kind(rt.get("exec_env"), remd)}
        try:
            info["wsl"] = execenv.resolve_wsl_settings(rt, root, distro or None)
        except Exception as ex:
            info["wsl_error"] = str(ex)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    try:
        env = execenv.get_environment(rt, root, remd_enabled=remd,
                                      distro=distro or None)
    except Exception as ex:
        print("无法定位执行环境：%s" % ex)
        return 1
    if action == "check":
        args = ["--root", root, "--json"] + (["--require-mpi"] if remd else [])
        script = os.path.join(_HERE, "envcheck.py")
        try:
            if isinstance(env, execenv.WslEnvironment):
                p = env.run_script(script, args, timeout=120)
            else:
                p = subprocess.run([_engine_py(root), script] + args,
                                   capture_output=True, text=True,
                                   encoding="utf-8", errors="replace",
                                   timeout=120, **hidden_subprocess_kwargs())
        except Exception as ex:
            print(json.dumps({"ok": False, "issues": [str(ex)]},
                             ensure_ascii=False) if json_out else
                  "环境检测失败：%s" % ex)
            return 1
        out = (p.stdout or "") + (p.stderr or "")
        if json_out:
            for line in reversed(out.splitlines()):
                if line.strip().startswith("{"):
                    print(line.strip())
                    return 0 if p.returncode == 0 else 1
            print(json.dumps({"ok": False, "issues": [out[-600:]]},
                             ensure_ascii=False))
            return 1
        print(out.strip())
        return p.returncode

    if action == "install":
        if not isinstance(env, execenv.WslEnvironment):
            print("当前执行环境不是 WSL2；安装命令只用于 WSL REMD 环境。")
            return 1
        argv = env.wrap_install()
        print("将执行：\n  " + " ".join(argv))
        if not yes:
            print("（加 --yes 才会真正安装；约 3–5 GB，10–30 分钟）")
            return 0
        return subprocess.run(argv, **hidden_subprocess_kwargs()).returncode

    print("env 的子命令只能是 list / check / install")
    return 2


def main():
    ap = __import__("argparse").ArgumentParser(
        prog="pepease", description="肽省心 引擎统一入口（跨平台，无 bash 依赖）")
    ap.add_argument("--root", default=None, help="工作区根（默认自动解析）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("daemon", help="后台调度器")
    d.add_argument("action", choices=["start", "stop", "status"])
    d.add_argument("--json", action="store_true")

    s = sub.add_parser("status", help="模拟进度")
    s.add_argument("--json", action="store_true")

    for name, help_ in (("run", "前台跑一次调度"), ("pause", "冻结 mdrun"),
                        ("resume", "解冻 mdrun"), ("stop", "礼貌停止（可续跑）"),
                        ("finalize", "出图→分析→报告"),
                        ("build-system", "重建模拟体系"),
                        ("report", "只重新生成报告")):
        sub.add_parser(name, help=help_)

    imp = sub.add_parser("import-legacy", help="v1.x 老项目导入 v2.0 工作区")
    imp.add_argument("src", nargs="?", help="旧项目根目录")
    imp.add_argument("--dst", default=None, help="新工作区根")
    imp.add_argument("--move", action="store_true", help="迁移后清理原目录")
    imp.add_argument("--scan", action="store_true", help="只探测，不导入")

    sub.add_parser("doctor", help="环境自检（依赖/GROMACS/GPU/力场/工作区）")

    e = sub.add_parser("env", help="执行环境（本机 / WSL2）")
    e.add_argument("action", choices=["list", "check", "install"])
    e.add_argument("--json", action="store_true")
    e.add_argument("--distro", default="", help="WSL 发行版（默认自动）")
    e.add_argument("--yes", action="store_true", help="install 时确认执行")

    a = ap.parse_args()
    root = resolve_root(a.root)

    if a.cmd == "env":
        return cmd_env(root, a.action, a.json, a.yes, a.distro)

    if a.cmd == "daemon":
        return cmd_daemon(root, a.action, a.json)
    if a.cmd == "status":
        return _run_status(root, a.json)
    if a.cmd in ("run", "pause", "resume", "stop", "finalize"):
        arg = {"run": ["start", "--foreground"], "finalize": ["finalize"]}.get(
            a.cmd, [a.cmd])
        return _run_mdruns(root, *arg)
    if a.cmd == "build-system":
        # build_system 需要 config.yaml（dev 布局在 08_gui/ 下，v2 工作区布局在根下）
        for cand in (os.path.join(root, "08_gui", "config.yaml"),
                     os.path.join(root, "config.yaml")):
            if os.path.isfile(cand):
                return subprocess.run([_engine_py(root),
                                       os.path.join(_HERE, "build_system.py"),
                                       "--config", cand,
                                       "--root", root],
                                      **hidden_subprocess_kwargs()).returncode
        raise SystemExit("工作区里找不到 config.yaml（08_gui/config.yaml 或 config.yaml）")
    if a.cmd == "report":
        return subprocess.run([_engine_py(root),
                               os.path.join(_HERE, "mdreport.py"),
                               "--root", root],
                               **hidden_subprocess_kwargs()).returncode
    if a.cmd == "import-legacy":
        import legacy_import
        if a.scan or not a.src:
            for c in legacy_import.default_candidates():
                print("  " + c)
            return 0
        dst = a.dst or os.environ.get("PEPEASE_WORKSPACE", "").strip() or \
            os.path.join(os.path.expanduser("~"), "Documents", "PepEase")
        legacy_import.import_legacy(
            a.src, dst, mode="move" if a.move else "copy")
        return 0
    if a.cmd == "doctor":
        # doctor.py 自带 argparse（--root/--json），用干净子进程跑
        return subprocess.run([_engine_py(root), os.path.join(_HERE, "doctor.py"),
                               "--root", root],
                               **hidden_subprocess_kwargs()).returncode
    return 2


if __name__ == "__main__":
    sys.exit(main())
