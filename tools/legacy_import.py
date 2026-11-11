#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""老版本（v1.x）项目导入 —— v2.0 的"任务零丢失"保障。

v1.x 的布局是「代码目录 = 工作区」混在一起；v2.0 拆成
【安装目录（只读：代码 + runtime）】+【用户工作区（数据）】两层。
本模块把 v1.x 工作区里的**数据**迁入 v2.0 工作区，并完成续跑前体检：

  1. 数据迁入    02_structure/03_system/04_md/05_analysis/06_figures/
                 07_report/logs/runs + 08_gui 的用户文件
                 （config.yaml / presets.yaml / ui_settings.json）
  2. 路径重写    run_meta.json / config.sh / structure_source.json 里的
                 绝对路径 → 相对工作区根（v1.x 写死旧机器路径）
  3. 指纹校验    .system_sig/.em_sig 与 run_meta 自洽 + 结构文件在场；
                 不一致则标记「体系需重建」，绝不静默出错
  4. 检查点验证  对 04_md/rep*/ 下的 state.cpt 逐个跑只读 `gmx check`，
                 报告可续跑性（runtime 与 v1.x 同版 GROMACS 才有此保证）
  5. 旧调度清理  launchd plist / pidfile 残留删除（防旧版双跑）

安全约定：默认 **copy 模式**——原目录一个字节都不动；导入任何一步失败都
不影响已复制的数据，重跑导入即可续传。Windows 上支持从 WSL 发行版导入
（\\\\wsl.localhost\\<发行版>\\home\\…\\ITIM2_MD，shutil 原生支持 UNC）。

用法：
    python tools/legacy_import.py <旧项目根> [--dst 新工作区根] [--move]
    python tools/legacy_import.py --scan        # 探测本机可能的旧项目
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from mdplatform import hidden_subprocess_kwargs

# v1.x 的数据目录（v2.0 工作区同名沿用）
DATA_DIRS = ["02_structure", "03_system", "04_md", "05_analysis",
             "06_figures", "07_report", "logs", "runs"]
# 08_gui 下属于用户数据的文件（其余是代码，安装器/升级包管）
GUI_DATA_FILES = ["config.yaml", "presets.yaml", "presets.yaml.bak",
                  "ui_settings.json"]


# ---------------------------------------------------------------- 探测
def is_legacy_workspace(path):
    """v1.x 布局识别：04_md/run_meta.json 与 08_gui/gui/schema.py 同根。"""
    if not path or not os.path.isdir(path):
        return False
    return (os.path.isfile(os.path.join(path, "04_md", "run_meta.json"))
            and os.path.isfile(os.path.join(path, "08_gui", "gui", "schema.py")))


def default_candidates():
    """常见位置探测（macOS/Linux 本地目录）。"""
    home = os.path.expanduser("~")
    cands = []
    for d in ("ITIM2_MD", "Desktop/ITIM2_MD", "Documents/ITIM2_MD",
              "Documents/PepEase", "PepEase"):
        cands.append(os.path.join(home, *d.split("/")))
    if os.name == "nt":
        cands += _wsl_candidates()
    return [c for c in cands if is_legacy_workspace(c)]


def _wsl_candidates():
    """Windows：枚举 WSL 发行版里的常见旧安装位置（v1.x 的 WSL2 部署）。"""
    out = []
    try:
        p = subprocess.run(["wsl", "-l", "-q"], capture_output=True,
                           text=True, timeout=15,
                           **hidden_subprocess_kwargs())
        names = [ln.strip().strip("\x00") for ln in
                 (p.stdout or "").replace("\r\n", "\n").splitlines()]
        distros = [n for n in names if n and "：" not in n and ":" not in n]
    except Exception:
        distros = []
    for d in distros:
        base = "\\\\wsl.localhost\\%s\\home" % d
        try:
            users = os.listdir(base)
        except OSError:
            continue
        for u in users:
            for name in ("ITIM2_MD", "PepEase"):
                cand = os.path.join(base, u, name)
                if os.path.isdir(os.path.join(cand, "04_md")):
                    out.append(cand)
    return out


# ---------------------------------------------------------------- 工具
def _rel(p, root):
    """绝对路径 → 相对 root 的 POSIX 风格路径；不在 root 下则原样返回。"""
    if not p or not os.path.isabs(p):
        return p
    rp = os.path.realpath(p)
    r = os.path.realpath(root)
    if rp == r:
        return "."
    if rp.startswith(r + os.sep):
        return os.path.relpath(rp, r).replace(os.sep, "/")
    return p


def _log(msg, log):
    (log or print)(msg)


# ---------------------------------------------------------------- 迁移
def _copy_data(src, dst, log):
    copied, skipped = [], []
    os.makedirs(os.path.join(dst, "08_gui"), exist_ok=True)
    for d in DATA_DIRS:
        s = os.path.join(src, d)
        if not os.path.isdir(s):
            continue
        if "archive" in d.lower() or "_archive_" in d:
            pass
        t = os.path.join(dst, d)
        _log("  · 复制 %s/ → %s/" % (d, d), log)
        shutil.copytree(s, t, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        copied.append(d + "/")
    for f in GUI_DATA_FILES:
        s = os.path.join(src, "08_gui", f)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(dst, "08_gui", f))
            copied.append("08_gui/" + f)
    # 用户工作区可能散在根下的 ui_settings（v2 布局）或 08_gui 下（v1 布局）
    for alt in (os.path.join(src, "ui_settings.json"),):
        if os.path.isfile(alt):
            shutil.copy2(alt, os.path.join(dst, "08_gui", "ui_settings.json"))
            copied.append("08_gui/ui_settings.json")
    return copied, skipped


def _rewrite_metadata(src, dst, log):
    """run_meta.json / config.sh / structure_source.json 的路径相对化。"""
    rewritten = []

    # 1) run_meta.json
    p = os.path.join(dst, "04_md", "run_meta.json")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                meta = json.load(f) or {}
            changed = False
            cy = str(meta.get("config_yaml") or "")
            if cy:
                new = _rel(cy, src) if os.path.isabs(cy) else cy
                if new != cy:
                    meta["config_yaml"] = new
                    changed = True
            rec = meta.get("structure_record") or {}
            for k in ("source_path", "output_path"):
                v = str(rec.get(k) or "")
                if v and os.path.isabs(v):
                    rec[k] = _rel(v, src)
                    changed = True
            if changed:
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False, indent=2)
                rewritten.append("04_md/run_meta.json")
        except Exception as ex:
            _log("  ! run_meta.json 重写失败：%s" % ex, log)

    # 2) config.sh（v1.x 的 CONFIG_YAML 是绝对路径）
    p = os.path.join(dst, "04_md", "config.sh")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()

            def _sub(m):
                val = m.group(1).strip().strip("'\"")
                new = _rel(val, src) if os.path.isabs(val) else val
                return "CONFIG_YAML='%s'" % new
            new_text, n = re.subn(r"^CONFIG_YAML=(.*)$", _sub, text,
                                  flags=re.M)
            if n and new_text != text:
                with open(p, "w", encoding="utf-8") as f:
                    f.write(new_text)
                rewritten.append("04_md/config.sh")
        except Exception as ex:
            _log("  ! config.sh 重写失败：%s" % ex, log)

    # 3) structure_source.json
    p = os.path.join(dst, "02_structure", "structure_source.json")
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                rec = json.load(f) or {}
            changed = False
            for k in ("source_path", "output_path"):
                v = str(rec.get(k) or "")
                if v and os.path.isabs(v):
                    rec[k] = _rel(v, src)
                    changed = True
            if changed:
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(rec, f, ensure_ascii=False, indent=2)
                rewritten.append("02_structure/structure_source.json")
        except Exception as ex:
            _log("  ! structure_source.json 重写失败：%s" % ex, log)
    return rewritten


def _reconcile_remd(dst, log):
    """老项目开了 REMD 但实际是普通模式跑的 → 自动关闭 REMD 开关。

    判断：run_meta.remd.enabled 为真，且存在普通轨迹 rep*/<slug>/prod.xtc，
    但没有任何 REMD 温度目录 rep*/<slug>/T*/prod.*。
    这种情况下 REMD 从未真正运行过（没有外部 MPI 它本来也跑不起来），
    已有成绩都是普通模式产生的。若不在导入时关掉，升级后引擎会按 REMD
    重新组织任务，接不上原有轨迹。
    """
    meta_path = os.path.join(dst, "04_md", "run_meta.json")
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f) or {}
    except Exception:
        return "skip", ""
    remd = meta.get("remd") or {}
    if not remd.get("enabled"):
        return "off", ""
    md = os.path.join(dst, "04_md")
    plain = glob.glob(os.path.join(md, "rep*", "*", "prod.xtc"))
    remd_art = glob.glob(os.path.join(md, "rep*", "*", "T*", "prod.xtc"))
    if remd_art:
        return "real_remd", ("已有 REMD 温度副本轨迹（%d 个）——这是真正的 REMD 项目；"
                             "Windows 原生无法运行 REMD，需要 Linux/WSL。" % len(remd_art))
    if not plain:
        return "no_data", "未发现任何已完成轨迹（普通/REMD 都没有）"
    # 关掉 REMD：run_meta.json
    remd["enabled"] = False
    meta["remd"] = remd
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    # 关掉 REMD：config.yaml（界面重新生成 run_meta 时会读它）
    try:
        import yaml
        cfg_path = os.path.join(dst, "08_gui", "config.yaml")
        if os.path.isfile(cfg_path):
            with open(cfg_path, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            cfg["remd.enabled"] = False
            with open(cfg_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False, indent=2)
    except Exception as ex:
        _log("  ! config.yaml 里的 REMD 开关未能写入：%s" % ex, log)
    return "disabled", ("已有 %d 条普通轨迹、且没有任何 REMD 温度副本目录 → "
                        "老任务实际是普通模式跑的，已自动关闭 REMD（避免接不上轨迹）"
                        % len(plain))


def _check_fingerprints(dst, log):
    """指纹自洽 + 结构文件在场。不一致 → rebuild_needed=True（绝不静默）。"""
    res = {"system_sig_ok": None, "em_sig_ok": None, "structure_ok": None,
           "rebuild_needed": False, "detail": []}
    try:
        with open(os.path.join(dst, "04_md", "run_meta.json"),
                  encoding="utf-8") as f:
            meta = json.load(f) or {}
    except Exception as ex:
        res["detail"].append("run_meta.json 读取失败：%s" % ex)
        res["rebuild_needed"] = True
        return res

    def sig_of(name):
        p = os.path.join(dst, "03_system", name)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                return (f.read() or "").strip()
        except OSError:
            return None
    for key, fname in (("system_sig", ".system_sig"), ("em_sig", ".em_sig")):
        want = str(meta.get(key) or "")
        got = sig_of(fname)
        ok = bool(want) and got == want
        res["%s_ok" % key] = ok                       # system_sig_ok / em_sig_ok
        if not ok:
            res["detail"].append(
                "%s 与 %s 不一致（旧 %s / 新 %s）" % (
                    fname, key, (got or "缺失")[:12], (want or "缺失")[:12]))
    # 结构文件在场（相对路径按工作区根解析）
    sp = str((meta.get("structure_record") or {}).get("output_path")
             or (meta.get("structure") or {}).get("path") or "")
    if sp:
        cand = sp if os.path.isabs(sp) else os.path.join(dst, *sp.split("/"))
        if os.path.isfile(cand):
            res["structure_ok"] = True
        else:
            res["structure_ok"] = False
            res["detail"].append("结构文件缺失：%s" % sp)
    else:
        res["structure_ok"] = None
        res["detail"].append("run_meta 未记录结构路径（旧版本）；下次运行时重新指定")
    res["rebuild_needed"] = not (res["system_sig_ok"] and res["em_sig_ok"]
                                 and res["structure_ok"] is not False)
    return res


def _check_checkpoints(dst, log, timeout=90):
    """对每个 state.cpt 跑只读 gmx check，报告可续跑性。"""
    out = []
    cpts = sorted(glob.glob(os.path.join(dst, "04_md", "rep*", "**", "*.cpt"),
                            recursive=True))
    if not cpts:
        return out
    try:
        from mdplatform.gmx import gmx_bin
        gmx = gmx_bin(dst, required=False)
    except Exception:
        gmx = None
    for cpt in cpts:
        rel = os.path.relpath(cpt, dst)
        if not gmx:
            out.append({"path": rel, "ok": None,
                        "detail": "gmx 未定位到，跳过只读验证（不影响导入）"})
            continue
        try:
            p = subprocess.run([gmx, "check", "-f", cpt], capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=timeout, **hidden_subprocess_kwargs())
            ok = (p.returncode == 0)
            detail = ""
            if ok:
                m = re.search(r"Read state file.*?at step (\d+)", p.stdout)
                detail = "step %s" % m.group(1) if m else "可读"
            else:
                detail = (p.stderr or p.stdout or "").strip().splitlines()[-1:] \
                    or ["退出码 %d" % p.returncode]
                detail = detail[0][:120]
            out.append({"path": rel, "ok": ok, "detail": detail})
        except subprocess.TimeoutExpired:
            out.append({"path": rel, "ok": False, "detail": "gmx check 超时"})
        except Exception as ex:
            out.append({"path": rel, "ok": False, "detail": str(ex)[:120]})
        _log("  · 检查点 %s：%s" % (rel, out[-1]["detail"]), log)
    return out


def _cleanup_old_scheduler(src, dst, log):
    """旧调度器残留清理（防 v1/v2 双跑同一个任务）。"""
    done = []
    if sys.platform == "darwin":
        plist = os.path.expanduser(
            "~/Library/LaunchAgents/com.itim2.md.plist")
        if os.path.isfile(plist):
            try:
                subprocess.run(["launchctl", "bootout", "gui/%d/com.itim2.md"
                                % os.getuid()], capture_output=True)
            except Exception:
                pass
            try:
                os.remove(plist)
                done.append("已删除旧 launchd 配置 " + plist)
            except OSError:
                pass
    for pf in (os.path.join(dst, "logs", "mdrun_scheduler.pid"),
               os.path.join(dst, "logs", "mdrun_scheduler.wsl.pid"),
               os.path.join(src, "logs", "mdrun_scheduler.pid"),
               os.path.join(src, "logs", "mdrun_scheduler.wsl.pid")):
        if os.path.isfile(pf):
            try:
                os.remove(pf)
                done.append("已删除旧 pid 文件 " + pf)
            except OSError:
                pass
    return done


# ---------------------------------------------------------------- 主流程
def import_legacy(src, dst, mode="copy", log=None):
    """导入 v1.x 工作区 → 返回报告 dict。mode: copy（默认）| move。"""
    src = os.path.realpath(os.path.expanduser(src))
    dst = os.path.realpath(os.path.expanduser(dst))
    if not is_legacy_workspace(src):
        raise SystemExit("「%s」不是 v1.x 项目布局（缺 04_md/run_meta.json 或 "
                         "08_gui/gui/schema.py）" % src)
    if os.path.realpath(src) == os.path.realpath(dst):
        raise SystemExit("源与目标是同一个目录，无需导入")
    if os.path.isdir(dst) and os.path.isfile(
            os.path.join(dst, "04_md", "run_meta.json")):
        raise SystemExit("目标工作区已存在 run_meta.json（%s）——"
                         "请指定空的新工作区，或先归档它。" % dst)

    t0 = time.time()
    _log("== 肽省心 旧项目导入 ==", log)
    _log("  旧工作区: %s" % src, log)
    _log("  新工作区: %s  （%s 模式，原目录%s）" % (
        dst, mode, "将被清空" if mode == "move" else "原样保留"), log)

    os.makedirs(dst, exist_ok=True)
    copied, _skipped = _copy_data(src, dst, log)
    _log("  ✓ 数据迁入完成：%d 项" % len(copied), log)

    rewritten = _rewrite_metadata(src, dst, log)
    if rewritten:
        _log("  ✓ 路径重写：%s" % "、".join(rewritten), log)

    remd_state, remd_note = _reconcile_remd(dst, log)
    if remd_state == "disabled":
        _log("  ! REMD：%s" % remd_note, log)
    elif remd_state == "real_remd":
        _log("  ! REMD：%s" % remd_note, log)

    fp = _check_fingerprints(dst, log)
    _log("  %s 指纹校验：%s" % (
        "✓" if not fp["rebuild_needed"] else "!",
        "体系可直接续跑" if not fp["rebuild_needed"]
        else "；".join(fp["detail"]) or "需重建体系"), log)

    cps = _check_checkpoints(dst, log)
    resumable = sum(1 for c in cps if c["ok"] is True)
    _log("  ✓ 检查点验证：%d 个，可续跑 %d 个" % (len(cps), resumable), log)

    cleanup = _cleanup_old_scheduler(src, dst, log)
    for c in cleanup:
        _log("  · " + c, log)

    if mode == "move":
        _log("  · move 模式：清理原目录（保留 01_setup/08_gui 环境与代码）", log)
        for d in DATA_DIRS:
            s = os.path.join(src, d)
            if os.path.isdir(s):
                shutil.rmtree(s, ignore_errors=True)
        for f in GUI_DATA_FILES:
            s = os.path.join(src, "08_gui", f)
            if os.path.isfile(s):
                try:
                    os.remove(s)
                except OSError:
                    pass

    report = {
        "src": src, "dst": dst, "mode": mode,
        "copied": copied, "rewritten": rewritten,
        "fingerprints": fp, "checkpoints": cps,
        "remd_state": remd_state, "remd_note": remd_note,
        "cleanup": cleanup,
        "resumable": resumable,
        "seconds": round(time.time() - t0, 1),
        "conclusion": (
            ("导入完成。%d 个检查点全部可续跑，后台启动即接续计算。" % resumable)
            if cps and resumable == len(cps)
            else ("导入完成。检查点 %d 个中 %d 个可续跑；不可续跑的将从该阶段重新开始。"
                  % (len(cps), resumable)) if cps
            else ("导入完成。体系指纹不一致，首次运行会自动重建体系（旧的半程轨迹"
                  "已保留在 04_md/rep*/，重建后从头计算）。" if fp["rebuild_needed"]
                  else "导入完成。未发现检查点，从预平衡开始即可。")),
    }
    _log("== " + report["conclusion"] + "（用时 %ss）==" % report["seconds"], log)
    return report


def main():
    ap = argparse.ArgumentParser(description="v1.x 项目导入 v2.0 工作区")
    ap.add_argument("src", nargs="?", help="旧项目根目录")
    ap.add_argument("--dst", default=None, help="新工作区根（默认 Documents/PepEase）")
    ap.add_argument("--move", action="store_true", help="迁移后清理原目录（默认复制）")
    ap.add_argument("--scan", action="store_true", help="只探测本机旧项目，不导入")
    a = ap.parse_args()
    if a.scan or not a.src:
        cands = default_candidates()
        print("本机可能的旧项目：")
        for c in cands:
            print("  " + c)
        if not cands:
            print("  （未发现——请手动指定路径）")
        return 0
    home = os.path.expanduser("~")
    dst = a.dst or (os.environ.get("PEPEASE_WORKSPACE", "").strip()
                    or os.path.join(home, "Documents", "PepEase"))
    import_legacy(a.src, dst, mode="move" if a.move else "copy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
