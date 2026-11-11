# -*- coding: utf-8 -*-
"""运行位置解析：源码运行、PyInstaller 可执行程序、便携版安装目录共用。"""
from __future__ import annotations

import os
import shutil
import sys
from functools import lru_cache


PROGRAM_MARKERS = (
    # v2.0：代码载荷标记。04_md/daemon.sh 不再算代码标记——安装布局下
    # 04_md/ 是工作区数据，安装目录里没有它（v1.x 代码=工作区才有）。
    os.path.join("08_gui", "gui", "schema.py"),
    os.path.join("08_gui", "app.py"),
    os.path.join("tools", "mdconfig.py"),
)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"))


def bundle_root() -> str:
    """编译进程序包内的只读资源目录。"""
    if is_frozen():
        return os.path.realpath(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    return os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))


def source_root() -> str:
    return os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _user_root() -> str:
    override = os.environ.get("PEPEASE_HOME", "").strip()
    if override:
        return os.path.realpath(os.path.expanduser(override))
    if sys.platform == "darwin":
        return os.path.realpath(os.path.expanduser(
            os.path.join("~", "Library", "Application Support", "PepEase")))
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.realpath(os.path.join(base, "PepEase"))
    return os.path.realpath(os.path.expanduser(
        os.path.join(os.environ.get("XDG_DATA_HOME", "~/.local/share"), "pepease")))


def _app_container() -> str:
    """返回 .app 自身（macOS）或可执行文件所在目录。"""
    exe = os.path.realpath(sys.executable)
    if sys.platform == "darwin":
        marker = ".app" + os.sep
        pos = exe.find(marker)
        if pos >= 0:
            return exe[:pos + 4]
    return os.path.dirname(exe)


def _looks_like_root(path: str) -> bool:
    return bool(path) and all(os.path.exists(os.path.join(path, rel))
                              for rel in PROGRAM_MARKERS)


def _candidates() -> list[str]:
    out: list[str] = []

    def add(path: str | None):
        if path:
            path = os.path.realpath(os.path.expanduser(path))
            if path not in out:
                out.append(path)

    add(os.environ.get("ITIM2_ROOT", "").strip())
    if not is_frozen():
        add(source_root())
        return out

    container = _app_container()
    app_dir = os.path.dirname(container) if container.endswith(".app") else container
    add(os.path.join(app_dir, "runtime"))
    add(os.path.join(app_dir, "肽省心运行时"))
    add(os.path.join(app_dir, "ITIM2_MD"))
    add(os.path.join(_user_root(), "runtime"))
    add(_user_root())
    return out


@lru_cache(maxsize=1)
def project_root() -> str:
    for path in _candidates():
        if _looks_like_root(path):
            return path
    return _user_root()


# ---------------------------------------------------------------- v2.0 双层定位
# 产品分两层：安装目录（只读：代码 + runtime）与用户工作区（读写：数据）。
# 源码开发布局下两层重合（都在仓库根，04_md/daemon.sh 等标记齐全）；
# 安装布局（P5 离线安装器交付）下工作区独立，默认在 Documents/PepEase。

def install_root() -> str:
    """产品代码层根（= project_root：源码布局是仓库根，安装布局是安装目录）。"""
    return project_root()


def _default_workspace() -> str:
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Documents", "PepEase")
    if sys.platform.startswith("win"):
        base = os.environ.get("USERPROFILE") or home
        return os.path.join(base, "Documents", "PepEase")
    # Linux：优先 xdg-user-dir，退回 ~/Documents
    docs = os.path.join(home, "Documents")
    try:
        import subprocess as _sp
        out = _sp.run(["xdg-user-dir", "DOCUMENTS"], capture_output=True,
                      text=True, timeout=5).stdout.strip()
        if out and os.path.isdir(out):
            docs = out
    except Exception:
        pass
    return os.path.join(docs, "PepEase")


def _workspace_pref_path() -> str:
    return os.path.join(_user_root(), "workspace.json")


def _saved_workspace() -> str:
    try:
        import json
        with open(_workspace_pref_path(), encoding="utf-8") as f:
            d = json.load(f) or {}
        ws = str(d.get("workspace") or "").strip()
        return ws if ws else ""
    except Exception:
        return ""


def save_workspace(path: str) -> None:
    """把用户选择的工作区写进用户数据目录（不在安装目录里，安装目录可能只读）。"""
    import json
    os.makedirs(_user_root(), exist_ok=True)
    tmp = _workspace_pref_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"workspace": os.path.realpath(os.path.expanduser(path))}, f,
                  ensure_ascii=False)
    os.replace(tmp, _workspace_pref_path())


def is_install_layout() -> bool:
    """是否「安装布局」（安装目录只读：代码 + runtime；工作区另在 Documents）。

    不能只看 is_frozen()：Windows 原生安装包不是 PyInstaller 冻结程序，
    安装目录里同样有 08_gui/gui/schema.py、tools/mdconfig.py 这些标记，
    单靠 _looks_like_root 会把安装目录误判成源码目录，于是把工作区也指向
    安装目录——相对路径（structure.path 等）就全部落到 Program Files/LocalAppData 下，
    首启「开始运行」直接报「结构文件不存在」。安装布局的判据是随包的
    runtime/envs/md（或构建时写入的 BUILD_INFO.json）。
    """
    root = project_root()
    return (os.path.isdir(os.path.join(root, "runtime", "envs", "md"))
            or os.path.isfile(os.path.join(root, "BUILD_INFO.json")))


def workspace_root() -> str:
    """用户工作区根（数据层）。

    解析链：PEPEASE_WORKSPACE 环境变量 > 已保存偏好（workspace.json）
    > 源码开发布局（project_root 标记齐全且不是安装布局 → 工作区=代码目录）
    > 默认 Documents/PepEase（安装布局首启，尚未初始化时）。
    """
    ws = os.environ.get("PEPEASE_WORKSPACE", "").strip()
    if ws:
        return os.path.realpath(os.path.expanduser(ws))
    pref = _saved_workspace()
    if pref:
        return os.path.realpath(os.path.expanduser(pref))
    if (not is_frozen() and not is_install_layout()
            and _looks_like_root(project_root())):
        return project_root()
    return _default_workspace()


def gui_dir() -> str:
    """界面包目录（代码层；用户数据文件在工作区根的 08_gui/ 子目录）。"""
    return os.path.join(install_root(), "08_gui")


def tools_dir() -> str:
    """代码层 tools/ 目录（引擎脚本、cli.py、mdstatus.py 等）。

    源码布局 = 仓库/tools；安装布局 = 安装目录/tools（工作区里没有 tools/）。
    界面里所有「找到某个引擎脚本」的地方都必须经这里，
    不能拿工作区根去拼 tools/——那样安装版点「开始运行」同步参数时
    会报 No such file: <工作区>/tools/mdconfig.py。
    """
    return os.path.join(install_root(), "tools")


def config_path() -> str:
    # v2.0：config.yaml 是用户数据，跟工作区走（安装布局下安装目录只读）。
    # 源码开发布局 workspace_root()==project_root()，行为与 v1.x 一致。
    return os.path.join(workspace_root(), "08_gui", "config.yaml")


def presets_path() -> str:
    return os.path.join(workspace_root(), "08_gui", "presets.yaml")


def logs_dir() -> str:
    path = os.path.join(workspace_root(), "logs")
    os.makedirs(path, exist_ok=True)
    return path


def resource_path(*parts: str) -> str:
    return os.path.join(bundle_root(), *parts)


def assets_dir() -> str:
    if is_frozen():
        return resource_path("08_gui", "assets")
    return os.path.join(source_root(), "08_gui", "assets")


def runtime_python() -> str | None:
    """界面侧引擎解释器。

    统一走 mdplatform.env_dir()：安装布局是 <安装目录>/runtime/envs/md，
    源码布局是 <仓库>/01_setup/envs/md。以前这里只看 01_setup，安装布局
    下会静默回落到 sys.executable——能跑只是因为快捷方式恰好用了对的
    pythonw.exe，换个启动方式就坏。
    """
    tools = tools_dir()
    if tools not in sys.path:
        sys.path.insert(0, tools)
    try:
        from mdplatform import env_dir
        envs = [env_dir(workspace_root())]
    except Exception:
        envs = [os.path.join(project_root(), "01_setup", "envs", "md")]

    candidates = []
    for env in envs:
        if sys.platform.startswith("win"):
            candidates += [os.path.join(env, "python.exe"),
                           os.path.join(env, "Scripts", "python.exe")]
        else:
            candidates += [os.path.join(env, "bin", "python"),
                           os.path.join(env, "bin", "python3")]
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    if not is_frozen():
        return sys.executable
    return None


def python_or_error() -> str:
    path = runtime_python()
    if path:
        return path
    raise RuntimeError(
        "没有找到肽省心的计算环境。\n\n"
        f"程序目录：{project_root()}\n"
        "请运行安装包中的「安装计算环境」，或执行 09_deploy/bootstrap.sh。")


def _seed_runtime() -> None:
    """首次单独启动 app 时，把随包携带的程序骨架复制到用户目录。"""
    target = _user_root()
    os.makedirs(target, exist_ok=True)
    seed = resource_path("runtime_seed")
    if os.path.isdir(seed):
        for name in os.listdir(seed):
            src = os.path.join(seed, name)
            dst = os.path.join(target, name)
            if os.path.isdir(src):
                if not os.path.exists(dst):
                    shutil.copytree(src, dst)
            elif not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
    for rel in ("02_structure", "03_system", "04_md", "05_analysis", "06_figures",
                "07_report", "08_gui", "logs"):
        os.makedirs(os.path.join(target, rel), exist_ok=True)
    config = os.path.join(target, "08_gui", "config.yaml")
    if not os.path.exists(config):
        src = resource_path("08_gui", "config.yaml")
        if os.path.isfile(src):
            shutil.copy2(src, config)
    presets = os.path.join(target, "08_gui", "presets.yaml")
    if not os.path.exists(presets):
        with open(presets, "w", encoding="utf-8") as fh:
            fh.write("version: 1\npresets: []\n")


def child_env(base=None) -> dict:
    """给子进程用的环境变量：强制 Python 的 stdin/stdout/stderr 用 UTF-8。

    Windows 中文系统的默认 ANSI 是 GBK。安装版快捷方式用 `-X utf8` 启动界面，
    但 `-X utf8` 只作用于界面自己，不会传给子进程；子进程（mdstatus.py、
    build_system.py …）便按 GBK 往管道写中文，界面再按 UTF-8 解码，就成了
    「14 ��� 0 小时」这种乱码。这里把开关落到环境变量上，子进程及其孙进程都能继承。
    """
    env = dict(os.environ if base is None else base)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def bootstrap() -> str:
    """冻结程序启动时定位/初始化运行目录，并写入 ITIM2_ROOT。"""
    root = project_root()
    if is_frozen() and not _looks_like_root(root):
        _seed_runtime()
        project_root.cache_clear()
        root = project_root()
    os.environ["ITIM2_ROOT"] = root
    # 工作区交给引擎（tools/cli.py 的 resolve_root 认它）
    os.environ["PEPEASE_WORKSPACE"] = ensure_workspace()
    # 界面本体已由 `-X utf8` 保证 UTF-8；子进程（含 QProcess 拉起的分析/建模、
    # 以及 detach 出去的后台 daemon）只能靠环境变量，统一在这里设一次。
    os.environ.update(child_env())
    return root


def ensure_workspace() -> str:
    """保证用户工作区存在且可启动（v2.0 安装/导入布局首启时初始化）。

    - 建 02-07 / 04_md/mdp / logs 目录骨架；
    - 工作区没有 config.yaml/presets.yaml 时，从安装载荷复制模板
      （config.yaml 的 workdir 是自动字段，载入时按 workspace_root 填写）；
    - 源码开发布局下工作区=代码目录，全部已存在 → 纯 no-op。
    """
    ws = workspace_root()
    os.makedirs(ws, exist_ok=True)
    for rel in ("02_structure", "03_system", "04_md", "04_md/mdp",
                "05_analysis", "05_analysis/scripts", "06_figures",
                "07_report", "logs", "08_gui"):
        os.makedirs(os.path.join(ws, *rel.split("/")), exist_ok=True)
    # 分析器脚本：代码层按需播种进工作区（mdanalysis 按 <工作区>/05_analysis/scripts 找）
    src_scripts = os.path.join(source_root(), "05_analysis", "scripts")
    dst_scripts = os.path.join(ws, "05_analysis", "scripts")
    # 注意：上面的骨架已经建了 05_analysis/scripts（空目录）。原来的判据是
    # 「目标目录不存在才复制」，于是首启永远不播种分析脚本，跑到自动分析时
    # 才报找不到 analyze.py。改为逐文件补齐缺失项，不覆盖用户改过的脚本。
    if os.path.isdir(src_scripts):
        try:
            os.makedirs(dst_scripts, exist_ok=True)
            for name in os.listdir(src_scripts):
                src = os.path.join(src_scripts, name)
                dst = os.path.join(dst_scripts, name)
                if os.path.isdir(src):
                    if not os.path.isdir(dst):
                        shutil.copytree(src, dst)
                elif not os.path.exists(dst):
                    shutil.copy2(src, dst)
        except OSError:
            pass
    for name in ("config.yaml", "presets.yaml"):
        dst = os.path.join(ws, "08_gui", name)
        if os.path.exists(dst):
            continue
        for cand_dir in (os.path.join(source_root(), "08_gui"),):
            src = os.path.join(cand_dir, name)
            if os.path.isfile(src):
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
                break
    if not os.path.exists(os.path.join(ws, "08_gui", "presets.yaml")):
        p = os.path.join(ws, "08_gui", "presets.yaml")
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write("version: 1\npresets: []\n")
        except OSError:
            pass
    # 首启播种示例结构：安装包默认 config.yaml 指向 02_structure/ITIM2_from_AF.pdb，
    # 全新工作区里没有这个文件时，「开始运行」会因「结构文件不存在」停下。
    # 优先用随包的 sample_project/（安装布局），源码布局回退到仓库 02_structure/。
    seed_dirs = (os.path.join(source_root(), "sample_project", "02_structure"),
                 os.path.join(source_root(), "02_structure"))
    for name in ("ITIM2_from_AF.pdb", "structure_source.json"):
        dst = os.path.join(ws, "02_structure", name)
        if os.path.exists(dst):
            continue
        for seed_dir in seed_dirs:
            src = os.path.join(seed_dir, name)
            if os.path.isfile(src):
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
                break
    return ws
