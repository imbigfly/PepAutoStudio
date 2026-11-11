# -*- coding: utf-8 -*-
"""实验批次存储：归档 / 导入 / 列表。

目录约定：
    runs/<run_id>/manifest.json
    runs/<run_id>/03_system/ 04_md/ 05_analysis/ 06_figures/ 07_report/

设计原则：
  * 归档只“复制”，不删除；只有显式 clear=True 才清理当前工作区。
  * 每批 manifest.json 记录参数快照、哈希、软件版本、平台、GPU、条件表。
  * 已有轨迹用 import 登记，只补算分析，不重跑 MD。
"""
import argparse
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from mdplatform import hidden_subprocess_kwargs
DIRS = ["03_system", "04_md", "05_analysis", "06_figures", "07_report"]
# 归档必须连轨迹/检查点一起复制：界面“新建批次”会在归档后清空工作区，
# 如果这里排除 *.xtc/*.cpt，就等于把用户唯一的一份原始轨迹删掉了。
IGNORE = shutil.ignore_patterns("_archive_*", "__pycache__", ".DS_Store")


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def safe_label(s):
    s = re.sub(r"[\\/:*?\"<>|\s]+", "_", str(s or "").strip())
    return s[:60].strip("_")


def new_id(root, label=""):
    base = time.strftime("%Y%m%d_%H%M%S")
    lab = safe_label(label)
    cand = base + ("_" + lab if lab else "")
    p = os.path.join(root, "runs", cand)
    n = 2
    while os.path.exists(p):
        cand = "%s_%02d" % (base + ("_" + lab if lab else ""), n)
        p = os.path.join(root, "runs", cand)
        n += 1
    return cand


def sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()
    except OSError:
        return ""


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default if default is not None else {}


def gpu_info(root):
    out = {"available": False, "name": "", "driver": "", "version": ""}
    exe = shutil.which("nvidia-smi")
    if not exe:
        return out
    try:
        p = subprocess.run([exe, "--query-gpu=name,driver_version",
                            "--format=csv,noheader"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=10, **hidden_subprocess_kwargs())
        line = (p.stdout or "").strip().splitlines()[0] if p.stdout else ""
        if line:
            parts = [x.strip() for x in line.split(",")]
            out.update({"available": True, "name": parts[0],
                        "driver": parts[1] if len(parts) > 1 else ""})
    except Exception:
        pass
    return out


def gromacs_version(root):
    try:
        sys.path.insert(0, HERE)
        from mdplatform import gmx as gmxmod
        g = gmxmod.gmx_bin(root)
        p = subprocess.run([g, "--version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20,
                           **hidden_subprocess_kwargs())
        for ln in (p.stdout or "").splitlines():
            if "GROMACS version" in ln:
                return ln.split(":", 1)[1].strip()
    except Exception:
        pass
    return ""


def git_info(root):
    """记录代码版本；工作区脏时明确标脏，避免把未提交改动冒充可复现版本。"""
    out = {"git_commit": "", "git_dirty": None, "git_branch": "", "error": ""}
    try:
        commit = subprocess.run(
            ["git", "-C", root, "rev-parse", "HEAD"], capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=15,
            **hidden_subprocess_kwargs())
        branch = subprocess.run(
            ["git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=15, **hidden_subprocess_kwargs())
        dirty = subprocess.run(
            ["git", "-C", root, "status", "--porcelain", "--untracked-files=normal"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30, **hidden_subprocess_kwargs())
        out["git_commit"] = (commit.stdout or "").strip() if commit.returncode == 0 else ""
        out["git_branch"] = (branch.stdout or "").strip() if branch.returncode == 0 else ""
        out["git_dirty"] = bool((dirty.stdout or "").strip()) if dirty.returncode == 0 else None
        if commit.returncode != 0:
            out["error"] = (commit.stderr or "git rev-parse 失败").strip()[-300:]
    except Exception as ex:
        out["error"] = str(ex)
    return out


def environment_info(root):
    """记录解释器、GROMACS 与环境锁；锁缺失时留空，不伪造版本。"""
    candidates = [
        os.path.join(os.path.dirname(HERE), "runtime", "envs", "md",
                     "conda-meta", "history"),  # 安装布局：runtime 在代码层
        os.path.join(root, "01_setup", "envs", "md", "conda-meta", "history"),
        os.path.join(root, "01_setup", "environment.yml"),
        os.path.join(root, "01_setup", "environment.yaml"),
        os.path.join(root, "01_setup", "requirements.lock"),
    ]
    locks = []
    for p in candidates:
        if os.path.isfile(p):
            locks.append({"path": os.path.relpath(p, root), "sha256": sha256(p),
                          "size": os.path.getsize(p)})
    versions = {}
    for name in ("numpy", "pandas", "scipy", "mdtraj", "PySide6", "yaml"):
        try:
            mod = __import__(name)
            versions[name] = str(getattr(mod, "__version__", "") or "")
        except Exception:
            versions[name] = ""
    rt = {}
    try:
        with open(os.path.join(root, "04_md", "run_meta.json"),
                  encoding="utf-8") as f:
            rt = (json.load(f) or {}).get("runtime") or {}
    except Exception:
        rt = {}
    return {"python_executable": sys.executable,
            "python_version": sys.version.split()[0],
            "packages": versions, "environment_locks": locks,
            "exec_env": rt.get("exec_env") or "native",
            "wsl_distro": rt.get("wsl_distro") or "",
            "wsl_env_prefix": rt.get("wsl_env_prefix") or "",
            "gmx_path": rt.get("gmx_path") or "",
            "gromacs": gromacs_version(root)}


def artifact_inventory(root):
    """对结构、拓扑、TPR、轨迹和能量文件做大小/时间/SHA256 清单。"""
    root = os.path.realpath(root)
    patterns = [
        "02_structure/peptide.pdb", "02_structure/structure_source.json",
        "03_system/topol.top", "03_system/pep.gro", "03_system/box.gro",
        "03_system/solv.gro", "03_system/ionized.gro", "03_system/em.gro",
        "03_system/em.tpr", "04_md/run_meta.json", "04_md/analysis.json",
        "04_md/mdp/*.mdp",
        # 实际目录是 04_md/rep1/<condition>/prod.xtc；同时保留旧的一层布局兼容。
        "04_md/rep*/*.tpr", "04_md/rep*/*/*.tpr",
        "04_md/rep*/*.xtc", "04_md/rep*/*/*.xtc",
        "04_md/rep*/*.edr", "04_md/rep*/*/*.edr",
        "04_md/rep*/*.gro", "04_md/rep*/*/*.gro",
        "04_md/rep*/*.cpt", "04_md/rep*/*/*.cpt",
        "04_md/rep*/*.log", "04_md/rep*/*/*.log",
    ]
    paths = []
    for pat in patterns:
        paths.extend(glob.glob(os.path.join(root, pat)))
    artifacts = {}
    for p in sorted(set(os.path.realpath(x) for x in paths if os.path.isfile(x))):
        # realpath 可能把项目内的符号链接解析到项目外；这类文件不能作为
        # 本批次产物写入 manifest，否则相对路径会变成 ../../...
        try:
            if os.path.commonpath([root, p]) != root:
                continue
        except ValueError:
            continue
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        try:
            st = os.stat(p)
            artifacts[rel] = {
                "path": rel, "size": int(st.st_size),
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                "sha256": sha256(p), "kind": os.path.splitext(p)[1].lower().lstrip("."),
            }
        except OSError as ex:
            artifacts[rel] = {"path": rel, "size": None, "sha256": "",
                              "kind": "", "error": str(ex)}
    return artifacts


def verify_manifest(root, man):
    """按清单逐项校验存在性、大小与 SHA256；返回明确差异，不把缺失当通过。"""
    root = os.path.realpath(root)
    checked = missing = size_bad = sha_bad = 0
    problems = []
    for rel, item in (man.get("artifacts") or {}).items():
        p = os.path.join(root, *str(rel).split("/"))
        if not os.path.isfile(p):
            missing += 1
            problems.append({"path": rel, "problem": "missing"})
            continue
        checked += 1
        st = os.stat(p)
        expected_size = item.get("size")
        if expected_size is not None and int(expected_size) != int(st.st_size):
            size_bad += 1
            problems.append({"path": rel, "problem": "size",
                             "expected": expected_size, "actual": int(st.st_size)})
        expected_sha = item.get("sha256")
        if expected_sha and sha256(p) != expected_sha:
            sha_bad += 1
            problems.append({"path": rel, "problem": "sha256"})
    return {"ok": not problems, "checked": checked, "missing": missing,
            "size_mismatch": size_bad, "sha256_mismatch": sha_bad,
            "problems": problems,
            "scope": "仅校验 manifest.artifacts 中登记的本地产物"}


def _config_run_mismatch(cfg, meta):
    prod_cfg = cfg.get("prod.time")
    reps_cfg = cfg.get("run.replicas")
    conds_cfg = cfg.get("pressure_conditions") or []
    prod_meta = meta.get("prod_ns")
    reps_meta = meta.get("replicas")
    conds_meta = meta.get("conditions") or []
    checks = {
        "prod_ns": {"config": prod_cfg, "run_meta": prod_meta,
                    "match": prod_cfg is None or prod_meta is None or abs(float(prod_cfg) - float(prod_meta)) < 1e-12},
        "replicas": {"config": reps_cfg, "run_meta": reps_meta,
                     "match": reps_cfg is None or reps_meta is None or int(reps_cfg) == int(reps_meta)},
        "n_conditions": {"config": len(conds_cfg), "run_meta": len(conds_meta),
                          "match": len(conds_cfg) == len(conds_meta)},
    }
    return {"consistent": all(v["match"] for v in checks.values()), "checks": checks}


def manifest(root, run_id, label="", note=""):
    root = os.path.realpath(root)
    cfgp = os.path.join(root, "08_gui", "config.yaml")
    cfg = {}
    try:
        import yaml
        with open(cfgp, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except Exception:
        pass
    meta = read_json(os.path.join(root, "04_md", "run_meta.json"), {})
    ana = read_json(os.path.join(root, "04_md", "analysis.json"), {})
    conds = []
    for c in meta.get("conditions") or []:
        conds.append({k: c.get(k) for k in
                      ("slug", "kind", "tag", "label", "ref_p", "p_xy", "p_z",
                       "force_pN", "geometry", "axis", "duration_ns", "display", "note")
                      if c.get(k) is not None})
    structure = read_json(os.path.join(root, "02_structure", "structure_source.json"), {})
    cd = read_json(os.path.join(root, "05_analysis", "data", "cd_experiment.json"), {})
    gi = git_info(root)
    env = environment_info(root)
    arts = artifact_inventory(root)
    out = {
        "schema": 2,
        "schema_version": 2,
        "run_id": run_id,
        "label": label or read_json(os.path.join(root, "runs", run_id,
                                                "manifest.json"), {}).get("label", ""),
        "note": note,
        "created_at": now(),
        "finished_at": now(),
        "host": socket.gethostname(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "gromacs": gromacs_version(root),
        "git_commit": gi.get("git_commit", ""),
        "git_dirty": gi.get("git_dirty"),
        "git_branch": gi.get("git_branch", ""),
        "git_error": gi.get("error", ""),
        "environment": env,
        "gpu": gpu_info(root),
        "config_path": cfgp,
        "config_sha256": sha256(cfgp),
        "config": cfg,
        "run_meta": meta,
        "analysis": ana,
        "structure": structure or (meta.get("structure_record") or meta.get("structure") or {}),
        "experiment_cd": cd or (meta.get("experiment_cd") or {}),
        "artifacts": arts,
        "config_vs_run": _config_run_mismatch(cfg, meta),
        "conditions": conds,
        "n_tasks": meta.get("n_tasks"),
        "system_sig": meta.get("system_sig"),
        "em_sig": meta.get("em_sig"),
    }
    out["artifact_verification"] = verify_manifest(root, out)
    return out


def write_active_manifest(root, run_id="active"):
    """把当前工作区的批次清单写到 04_md/run_manifest.json。"""
    root = os.path.realpath(root)
    outdir = os.path.join(root, "04_md")
    os.makedirs(outdir, exist_ok=True)
    m = manifest(root, run_id=run_id, label="当前工作区",
                 note="finalize/归档时的实际产物快照")
    p = os.path.join(outdir, "run_manifest.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    return p, m


def _copy_dirs(root, dest):
    made = []
    for d in DIRS:
        src = os.path.join(root, d)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(dest, d)
        shutil.copytree(src, dst, ignore=IGNORE, dirs_exist_ok=True,
                        symlinks=True)
        made.append(d)
    return made


def archive(root, label="", run_id=None, note="", clear=False, log=print):
    """把当前工作区归档到 runs/<run_id>/。返回 manifest dict。

    clear=True 时，在归档成功后清理当前工作区里“可重新生成”的结果：
    03_system、04_md/rep*、05_analysis/data、06_figures、07_report。
    绝不删除 04_md/mdp 与脚本、08_gui、tools、01_setup。
    """
    root = os.path.realpath(root)
    if not _idle(root):
        raise RuntimeError("检测到 mdrun/调度器仍在运行。请先 stop，再归档或新建批次。")
    run_id = run_id or new_id(root, label)
    dest = os.path.join(root, "runs", run_id)
    os.makedirs(dest, exist_ok=True)
    made = _copy_dirs(root, dest)
    m = manifest(root, run_id, label=label, note=note)
    m["archived_dirs"] = made
    m["size_bytes"] = sum(os.path.getsize(os.path.join(dp, f))
                          for dp, _, fs in os.walk(dest) for f in fs
                          if os.path.exists(os.path.join(dp, f)))
    m["artifact_verification_archived"] = verify_manifest(dest, m)
    with open(os.path.join(dest, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    log("[batch] 已归档 %s -> %s（%s）" % ("、".join(made), dest,
                                          _human(m["size_bytes"])))
    if clear:
        _clear_active(root, log=log)
    return m


def _human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%.0f %s" if u == "B" else "%.1f %s") % (n, u)
        n /= 1024.0


def _idle(root):
    try:
        sys.path.insert(0, HERE)
        from mdplatform import procsig
        if procsig.mdrun_procs(root):
            return False
    except Exception:
        pass
    try:
        p = subprocess.run(["ps", "-Ao", "command="], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=10, **hidden_subprocess_kwargs())
        needle = os.path.join("tools", "mdruns.py")
        real_root = os.path.normcase(os.path.realpath(root))
        if any(needle in l and "dispatch" in l
               and real_root in os.path.normcase(l)
               for l in p.stdout.splitlines()):
            return False
    except Exception:
        pass
    return True


def _clear_active(root, log=print):
    # 03_system 全部是生成物
    for p in [os.path.join(root, "03_system")]:
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
            os.makedirs(p, exist_ok=True)
            log("[batch] 已清空 03_system（可从 02_structure 重新构建）")
    # 04_md 只清 rep*，保留 mdp/脚本/_archive
    md = os.path.join(root, "04_md")
    if os.path.isdir(md):
        for name in os.listdir(md):
            if re.match(r"^rep\d+$", name):
                shutil.rmtree(os.path.join(md, name), ignore_errors=True)
        log("[batch] 已清空 04_md/rep*（保留 mdp 与调度脚本）")
    # 分析/图/报告
    for sub, pats in (("05_analysis/data", None), ("06_figures", None),
                      ("07_report", ("*.md",))):
        d = os.path.join(root, sub)
        os.makedirs(d, exist_ok=True)
        if pats is None:
            for name in os.listdir(d):
                p = os.path.join(d, name)
                if name.startswith("_archive") or name == ".gitkeep":
                    continue
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        else:
            import glob
            for pat in pats:
                for p in glob.glob(os.path.join(d, pat)):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        log("[batch] 已清空 %s" % sub)


def list_batches(root):
    d = os.path.join(root, "runs")
    out = []
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d), reverse=True):
        p = os.path.join(d, name)
        if not os.path.isdir(p):
            continue
        m = read_json(os.path.join(p, "manifest.json"), {})
        m.setdefault("run_id", name)
        m.setdefault("label", "")
        m.setdefault("created_at", time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(p))))
        m["path"] = p
        out.append(m)
    return out


def batch_dir(root, run_id):
    return os.path.join(root, "runs", run_id)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.realpath(os.path.join(HERE, "..")))
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("list")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("archive")
    p.add_argument("--label", default="")
    p.add_argument("--note", default="")
    p.add_argument("--id", default=None)
    p.add_argument("--clear", action="store_true")
    p = sub.add_parser("import")
    p.add_argument("--label", default="导入的历史数据")
    p.add_argument("--note", default="只登记，不重跑 MD")
    p.add_argument("--id", default=None)
    p = sub.add_parser("manifest")
    a = ap.parse_args()
    root = os.path.realpath(a.root)
    if a.cmd == "list":
        rows = list_batches(root)
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for r in rows:
                print("%-34s %-24s %s" % (r["run_id"], r.get("label", ""),
                                          r.get("created_at", "")))
        return 0
    if a.cmd in ("archive", "import"):
        clear = bool(getattr(a, "clear", False))
        m = archive(root, label=getattr(a, "label", ""),
                    run_id=getattr(a, "id", None),
                    note=getattr(a, "note", ""), clear=clear)
        print(m["run_id"])
        return 0
    if a.cmd == "manifest":
        p, _ = write_active_manifest(root)
        print(p)
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
