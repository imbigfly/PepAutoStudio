#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ITIM-2 MD 运行状态采集（命令行表格 / 界面 JSON 共用同一实现）

用法:
  python tools/mdstatus.py --root <项目根目录>          # 人类可读表格
  python tools/mdstatus.py --root <项目根目录> --json   # 供界面消费

状态含义:
  not_started  还没开始（无 .tpr）
  equilibration 预平衡中（NVT/NPT）
  running      生产模拟进行中
  paused       进程被冻结（暂停）
  done         该条轨迹 50 ns 已完成
"""
import argparse, json, os, re, subprocess, sys, time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import mdlayout                                     # noqa: E402
from mdplatform import procsig, procman             # noqa: E402
from mdplatform import gmx as gmxmod                # noqa: E402
from mdplatform import load_profile                 # noqa: E402

STEP_RE = re.compile(r"^\s+(\d+)\s+([\d.]+)\s*$")
LAUNCHD_LABEL = "com.itim2.md"

# launch.sh 启动/收工时会各写一行带时间戳的横幅，作为"本次运行"的时间锚点。
# 为什么不靠界面轮询计时：界面关掉以后没人计时，数据就断了；
# 这两行是调度器自己写的，关不关界面都真实存在。
LAUNCH_START_RE = re.compile(r"^=== ITIM2 MD 调度启动\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ===")
LAUNCH_DONE_RE = re.compile(r"^=== 全部轨迹完成\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ===")
TIMER_NAME = ".run_timer.json"


def _parse_ts(text):
    """'2026-10-09 22:55:24' -> epoch 秒；解析失败返回 None"""
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return None


def launch_anchor(root):
    """从 logs/launch.out 取本次调度的起点/终点 -> (started_at, finished_at)

    只读文件尾部：一次跑 7 天，这个文件可能很大，没必要全读。
    """
    path = os.path.join(root, "logs", "launch.out")
    if not os.path.exists(path):
        return None, None
    started = done = None
    try:
        size = os.path.getsize(path)
        with open(path, errors="replace") as f:
            if size > 512 * 1024:
                f.seek(size - 512 * 1024)
                f.readline()          # 丢掉可能被截断的半行
            for line in f:
                line = line.strip()
                m = LAUNCH_START_RE.match(line)
                if m:
                    t = _parse_ts(m.group(1))
                    if t:
                        started, done = t, None      # 新的一轮调度，终点作废
                    continue
                m = LAUNCH_DONE_RE.match(line)
                if m:
                    t = _parse_ts(m.group(1))
                    if t and started and t >= started:
                        done = t
    except OSError:
        return None, None
    return started, done


def human_dur(sec):
    """把秒数说成人话：'2 天 5 小时' / '37 分' / '12 秒'"""
    if sec is None:
        return "—"
    sec = int(round(float(sec)))
    if sec < 0:
        sec = 0
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d} 天 {h} 小时"
    if h:
        return f"{h} 小时 {m} 分"
    if m:
        return f"{m} 分"
    return f"{sec} 秒"


def load_timer(md):
    try:
        with open(os.path.join(md, TIMER_NAME), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_timer(md, data):
    try:
        with open(os.path.join(md, TIMER_NAME), "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        pass


def last_step(log_path):
    """从 mdrun 日志里取最后一个已完成的步数；文件不存在返回 None。"""
    if not os.path.exists(log_path):
        return None
    step = 0
    try:
        with open(log_path, errors="replace") as f:
            for line in f:
                m = STEP_RE.match(line)
                if m:
                    step = int(m.group(1))
    except OSError:
        return None
    return step


ENGINE_OUT_EXT = (".log", ".cpt", ".xtc", ".trr", ".edr")


def last_write_ts(md):
    """04_md/rep* 下计算产物最后一次被写入的时间（新旧布局都认）。

    引擎停机后，这个时间就是"它最后一次干活"的下界——用它兜底，
    即使计时文件里还没记过锚点（例如本次修复之前就在跑的会话），
    "已运行"也能停在一个合理的数字上，而不是继续往上爬。
    """
    newest = None
    for rep, w in mdlayout.find_rep_dirs(md):
        dirs = [w]
        try:
            dirs += [os.path.join(w, d) for d in os.listdir(w)
                     if os.path.isdir(os.path.join(w, d))
                     and not d.startswith(mdlayout.ARCHIVE_PREFIX)]
        except OSError:
            pass
        for d in dirs:
            try:
                for fn in os.listdir(d):
                    if not fn.endswith(ENGINE_OUT_EXT):
                        continue
                    m = os.path.getmtime(os.path.join(d, fn))
                    newest = m if newest is None else max(newest, m)
            except OSError:
                continue
    return newest


def mdrun_procs():
    """正在跑的 mdrun 进程 [(pid, state)]。

    按可执行文件名判断, 不拿命令行做模糊匹配: 否则任何命令行里恰好含
    "gmx mdrun" 字样的进程(例如你正在敲的 pgrep -fl "gmx mdrun")
    都会被误判成"有计算在跑"。实现见 mdplatform.procsig（跨平台）。
    """
    return procsig.mdrun_procs()


def scheduler_active():
    """后台托管是否还挂着（macOS=launchd / Linux=setsid pidfile）。

    名字沿用旧的 launchd 语义，界面 JSON 里的 "launchd" 字段也照旧，
    免得把界面和文档一起改乱。
    """
    try:
        return procman.get_manager(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))).is_active()
    except Exception:
        return False


def load_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def collect(root, with_speed=True):
    root = os.path.realpath(root)
    md = os.path.join(root, "04_md")
    meta = {}
    mp = os.path.join(md, "run_meta.json")
    if os.path.exists(mp):
        with open(mp, encoding="utf-8") as f:
            meta = json.load(f)

    conds = meta.get("conditions") or []
    reps = int(meta.get("replicas", 1) or 1)
    prod_ns = float(meta.get("prod_ns", 50.0) or 50.0)
    dt_ps = float(meta.get("dt_ps", 0.002) or 0.002)
    total_steps = max(int(round(prod_ns * 1000.0 / dt_ps)), 1)

    cache_path = os.path.join(md, ".status_cache.json")
    cache = load_cache(cache_path) if with_speed else {}
    now = time.time()

    tasks = []
    prod_exts = (".tpr", ".cpt", ".xtc", ".log", ".done", ".gro")
    for rep in range(1, reps + 1):
        w = mdlayout.rep_dir(md, rep)
        # 该重复是否还在做预平衡
        eq_running = (os.path.exists(os.path.join(w, "nvt.log"))
                      and not os.path.exists(os.path.join(w, "npt.gro")))
        for c in conds:
            slug, label = c.get("slug", "?"), c.get("label", "")
            # 新布局：rep<N>/<slug>/prod.*；旧布局：rep<N>/prod_<slug>.*。
            # 两者都在就优先新布局（那是当前调度器写出来的）。
            nested = mdlayout.run_dir(md, rep, slug)
            prefix_n = os.path.join(nested, "prod")
            prefix_l = os.path.join(w, "prod_" + slug)
            has_n = any(os.path.exists(prefix_n + e) for e in prod_exts)
            has_l = any(os.path.exists(prefix_l + e) for e in prod_exts)
            if has_n or not has_l:
                workdir, prefix = nested, prefix_n
            else:
                workdir, prefix = w, prefix_l
            tpr = prefix + ".tpr"
            gro = prefix + ".gro"
            cpt = prefix + ".cpt"
            log = prefix + ".log"

            # 完成判定优先看显式标记文件 .done（run_replica.sh 跑完后写入）。
            # 关键：.done 里记的是"上次跑满的步数"，不能只看文件在不在——
            # 用户把时长从 1 ns 改到 2 ns 时，run_replica.sh 会带着检查点往后延长，
            # 此时 .done 仍然存在，只看它就会把"正在延长"错报成"已完成 100%"，
            # 界面上的"预计剩余"也会跟着变成 0。所以要和目标步数比一比。
            done_path = prefix + ".done"
            done_steps = None
            if os.path.exists(done_path):
                try:
                    with open(done_path) as f:
                        raw = (f.read() or "").strip()
                    done_steps = int(raw) if raw.isdigit() else 0   # 空/非法 = 旧式标记
                except (OSError, ValueError):
                    done_steps = 0
            if done_steps is not None and (done_steps == 0 or done_steps >= total_steps):
                state, step = "done", total_steps
            elif (os.path.exists(gro) and (not os.path.exists(tpr)
                                           or os.path.getmtime(gro) >= os.path.getmtime(tpr))
                  and not os.path.exists(cpt)
                  and not (done_steps is not None and done_steps < total_steps)):
                state, step = "done", total_steps
            elif os.path.exists(cpt):
                state = "running"
                step = last_step(log) or 0
            elif os.path.exists(tpr):
                state, step = "pending", 0
            else:
                state = "equilibration" if eq_running else "not_started"
                step = 0

            ns = step * dt_ps / 1000.0
            key = f"{rep}:{slug}"
            speed = None
            if with_speed:
                if state == "running":
                    prev = cache.get(key)
                    if prev:
                        dt = now - float(prev[0])
                        dstep = step - float(prev[1])
                        if dt >= 20 and dstep > 0:
                            speed = dstep * dt_ps / 1000.0 / (dt / 86400.0)   # ns/day
                        elif len(prev) > 2 and float(prev[2]) > 0:
                            # 暂停 / 本次采样还没攒够新步数时，沿用上次测到的速度。
                            # 否则一按暂停，"预计剩余"立刻变成"—"，没法看。
                            speed = float(prev[2])
                    # prev[2] 记住最近一次测到的速度，供上面兜底
                    cache[key] = [now, step, round(speed, 4) if speed else 0.0]
                elif key in cache:
                    cache.pop(key, None)     # 任务已完成/还没开始：清掉，别污染下一次统计

            tasks.append({
                "rep": rep, "slug": slug, "label": label or slug,
                "dir": workdir, "prefix": prefix,
                "ref_p": c.get("ref_p"),
                "cond": f"{label or slug} ({c.get('ref_p')} bar)",
                "state": state, "ns": round(ns, 3), "total_ns": prod_ns,
                "pct": round(100.0 * ns / prod_ns, 2) if prod_ns else 0.0,
                "speed": round(speed, 1) if speed else None,
                "eta_h": round((prod_ns - ns) / speed * 24.0, 1) if speed else None,
                "eta_text": (human_dur((prod_ns - ns) / speed * 86400.0)
                             if (speed and state == "running") else "—"),
            })

    if with_speed:
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(cache, f)
        except OSError:
            pass

    # GPU 探测：给界面/命令行显示"当前这台机器会不会用 GPU 跑"。
    # 每次轮询都探测一次，探测本身只是跑一下 gmx -version + nvidia-smi，开销可接受。
    gpu_info = {}
    try:
        gpu_info = gmxmod.gpu_status(root, load_profile(meta.get("runtime")))
    except Exception as ex:
        gpu_info = {"available": False, "device": "—", "gmx": None,
                    "detail": "GPU 探测失败：%s" % ex}

    procs = mdrun_procs()
    paused = bool(procs) and all(s.startswith("T") for _, s in procs)
    sched = scheduler_active()
    active = bool(procs) or sched
    if paused:
        engine = "paused"
    elif active:
        engine = "running"
    else:
        engine = "stopped"

    # 引擎已停但仍留有 .cpt 的任务, 说明上次是中途停的 -> 标为"已中断", 比"进行中"准确
    if engine == "stopped":
        for t in tasks:
            if t["state"] == "running":
                t["state"] = "interrupted"

    done = sum(1 for t in tasks if t["state"] == "done")
    total_ns_done = sum(t["ns"] for t in tasks)
    total_ns_all = prod_ns * len(tasks)
    speeds = [t["speed"] for t in tasks if t["speed"]]

    # ---------------- 时间轴：已运行 / 预计剩余 ----------------
    started_at, finished_at = launch_anchor(root)
    timer = load_timer(md)
    if timer.get("session") != started_at:
        timer = {"session": started_at}       # 新一轮调度：暂停累计清零
    paused_s = float(timer.get("paused_s") or 0.0)
    last_active = timer.get("last_active")
    tick = timer.get("tick")
    if paused:
        if tick:
            # 暂停时长 = 这次看到的时刻 - 上次采样时刻，如实累计，不设上限。
            # （原来封了 900 s，是因为担心界面隔很久才轮询；但现在暂停是
            #  人手动触发的，界面上"含暂停 XX"必须等于真实暂停时间。）
            paused_s += max(0.0, now - float(tick))
        tick = now
    elif engine == "running":
        tick = now
    else:
        tick = None
    if engine in ("running", "paused"):
        last_active = now     # 引擎还活着：时间锚点跟着当前时刻走
        timer["last_active"] = last_active
    timer["paused_s"] = round(paused_s, 1)
    timer["tick"] = tick
    save_timer(md, timer)

    if started_at is None and engine == "running":
        started_at = now      # 兜底：launch.out 丢了也至少从现在开始计
    if finished_at and started_at:
        end = finished_at
    elif engine in ("running", "paused"):
        end = now
    else:
        # 引擎已经停了：把"已运行"冻结在最后一次看到它在跑的瞬间，
        # 否则停掉之后这个数字还会一直往上爬，看着像仍在计算。
        anchor = last_active or last_write_ts(md)
        end = min(float(anchor), now) if (anchor and started_at) else now
    elapsed_s = max(0.0, end - started_at) if started_at else None
    active_s = max(0.0, elapsed_s - paused_s) if elapsed_s is not None else None

    remain_ns = max(0.0, total_ns_all - total_ns_done)
    speed_sum = sum(speeds)
    if remain_ns <= 1e-9:
        remain_s = 0.0
    elif speed_sum > 0:
        remain_s = remain_ns / speed_sum * 86400.0
    else:
        remain_s = None
    eta_ts = int(now + remain_s) if remain_s else None

    return {
        "root": root, "engine": engine, "launchd": sched,
        "scheduler": sched,
        "mdrun_procs": len(procs), "paused": paused,
        "gpu": gpu_info,
        "pause_accounted": round(paused_s, 1),
        "speed_total": round(sum(speeds), 1) if speeds else None,
        "tasks": tasks,
        "summary": {
            "n_total": len(tasks), "n_done": done,
            "total_ns_done": round(total_ns_done, 2),
            "total_ns_all": round(total_ns_all, 2),
            "pct": round(100.0 * total_ns_done / total_ns_all, 2) if total_ns_all else 0.0,
            "speed_sum_ns_day": round(sum(speeds), 1) if speeds else None,
            "prod_ns": prod_ns, "replicas": reps,
            # ---- 时间轴 ----
            "started_at": int(started_at) if started_at else None,
            "started_text": (time.strftime("%m-%d %H:%M", time.localtime(started_at))
                             if started_at else "—"),
            "finished_at": int(finished_at) if finished_at else None,
            "elapsed_s": round(elapsed_s, 1) if elapsed_s is not None else None,
            "elapsed_text": human_dur(elapsed_s),
            "paused_s": round(paused_s, 1),
            "active_s": round(active_s, 1) if active_s is not None else None,
            "remain_ns": round(remain_ns, 2),
            "remain_s": round(remain_s, 1) if remain_s is not None else None,
            "remain_text": human_dur(remain_s),
            "eta_ts": eta_ts,
            "eta_text": (time.strftime("%m-%d %H:%M", time.localtime(eta_ts))
                         if eta_ts else "—"),
        },
        "ts": int(now),
    }


STATE_CN = {"not_started": "未开始", "equilibration": "预平衡", "pending": "待运行",
            "running": "进行中", "paused": "已暂停", "done": "已完成",
            "interrupted": "已中断"}


def print_table(st):
    s = st["summary"]
    eng = {"running": "运行中", "paused": "已暂停", "stopped": "已停止"}[st["engine"]]
    print("=" * 84)
    gpu = st.get("gpu") or {}
    gpu_txt = "GPU 可用" if gpu.get("available") else "CPU"
    if gpu.get("available") and gpu.get("device") not in (None, "", "—"):
        gpu_txt += "（%s）" % gpu["device"]
    u = gpu.get("usage")
    if u:
        gpu_txt += "  利用率 %.0f%%  显存 %.1f/%.1f GB" % (
            u["util_pct"], u["mem_used_mb"] / 1024.0, u["mem_total_mb"] / 1024.0)
    print(f"  引擎状态: {eng}    mdrun 进程: {st['mdrun_procs']}    "
          f"后台托管: {'是' if st['launchd'] else '否'}    设备: {gpu_txt}")
    _nrun = sum(1 for t in st["tasks"] if t.get("state") in ("running", "paused"))
    print(f"  总进度: {s['n_done']}/{s['n_total']} 条完成   "
          f"{s['total_ns_done']:.1f}/{s['total_ns_all']:g} ns ({s['pct']:.1f}%)"
          + (f"   {_nrun} 条在跑合计: {s['speed_sum_ns_day']} ns/day"
             if s["speed_sum_ns_day"] else ""))
    # 已运行 / 预计剩余：界面监控页与命令行共用同一份计算结果
    line = []
    if s.get("elapsed_text", "—") != "—":
        seg = f"已运行: {s['elapsed_text']}"
        if s.get("paused_s", 0) >= 60:
            seg += f"（含暂停 {human_dur(s['paused_s'])}）"
        line.append(seg)
    if s.get("remain_text", "—") != "—":
        line.append(f"预计剩余: {s['remain_text']}")
        if st["engine"] == "running" and s.get("eta_text", "—") != "—":
            line.append(f"约 {s['eta_text']} 完成")
    elif st["engine"] == "running":
        line.append("预计剩余: 正在测速…")
    if line:
        print("  " + "    ".join(line))
    print("=" * 84)
    print(f"{'轨迹':<22}{'已跑(ns)':>10}{'进度':>9}{'状态':>10}{'速度(ns/d)':>12}{'预计剩余':>12}")
    print("-" * 84)
    for t in st["tasks"]:
        name = f"rep{t['rep']}/{t['slug']}"
        spd = f"{t['speed']:.1f}" if t["speed"] else "-"
        print(f"{name:<22}{t['ns']:>10.2f}{t['pct']:>8.1f}%"
              f"{STATE_CN.get(t['state'], t['state']):>10}{spd:>12}{t.get('eta_text', '-'):>12}")
    print("-" * 84)
    if st["engine"] == "stopped" and s["n_done"] < s["n_total"]:
        if s["total_ns_done"] > 0:
            print("提示: 引擎已停止但仍有未完成轨迹 -> 运行  bash 04_md/daemon.sh start  续跑")
        else:
            print("提示: 尚未开始 -> 运行  bash 04_md/daemon.sh start  开跑")
    elif st["engine"] == "paused":
        print("提示: 已暂停 -> 运行  bash 04_md/resume.sh  继续")
    elif any(t["state"] == "interrupted" for t in st["tasks"]):
        print("提示: 有轨迹是中途停下的, 进度已存进检查点 -> 运行  bash 04_md/daemon.sh start  续跑")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-speed", action="store_true", help="不更新速度缓存（只读）")
    a = ap.parse_args()
    st = collect(a.root, with_speed=not a.no_speed)
    if a.json:
        print(json.dumps(st, ensure_ascii=False))
    else:
        print_table(st)


if __name__ == "__main__":
    main()
