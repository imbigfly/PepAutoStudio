#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
肽省心 MD 运行状态采集（命令行表格 / 界面 JSON 共用同一实现）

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
import argparse, hashlib, json, os, re, subprocess, sys, tempfile, time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import mdlayout                                     # noqa: E402
import conditions as condmod                        # noqa: E402
from mdplatform import procsig, procman             # noqa: E402
from mdplatform import gmx as gmxmod                # noqa: E402
from mdplatform import load_profile                 # noqa: E402

STEP_RE = re.compile(r"^\s+(\d+)\s+([\d.]+)\s*$")
PERF_RE = re.compile(r"^\s*Performance:\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)")
CHECKPOINT_RE = re.compile(r"^\s*Writing checkpoint, step\s+(\d+)\s+at\s+(.+?)\s*$")
STARTED_RE = re.compile(r"^\s*Started mdrun on rank 0\s+(.+?)\s*$")
_CTIME_MONTHS = {m: i for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}
LAUNCHD_LABEL = "com.itim2.md"

# launch.sh 启动/收工时会各写一行带时间戳的横幅，作为"本次运行"的时间锚点。
# 为什么不靠界面轮询计时：界面关掉以后没人计时，数据就断了；
# 这两行是调度器自己写的，关不关界面都真实存在。
LAUNCH_START_RE = re.compile(r"^=== ITIM2 MD 调度启动\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ===")
LAUNCH_DONE_RE = re.compile(r"^=== 全部轨迹完成\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ===")
TIMER_NAME = ".run_timer.json"
_XTC_CACHE = {}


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
        with open(path, encoding="utf-8", errors="replace") as f:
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


def _xtc_last_time(path):
    """读取 XTC 最后一帧的模拟时间（ps）。

    GROMACS 的 nstlog 可能比平衡段总步数还大，日志里只有 step 0；
    这时用轨迹最后一帧的时间补上真实进度。只读一个文件，50 ps 轨迹
    约 0.1 s；结果按 (size, mtime) 缓存，界面 5 秒轮询不会反复解析。
    """
    try:
        st = os.stat(path)
        key = (path, st.st_size, getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
        if key in _XTC_CACHE:
            return _XTC_CACHE[key]
        from mdtraj.formats import XTCTrajectoryFile
        last = None
        with XTCTrajectoryFile(path) as f:
            while True:
                _xyz, tm, step, _box = f.read(200)
                if len(tm) == 0:
                    break
                last = (float(tm[-1]), int(step[-1]))
        _XTC_CACHE[key] = last
        return last
    except Exception:
        return None


def _equil_progress(w, meta, dt_ps):
    """当前在 NVT 还是 NPT、跑到多少 ps。

    不能只看 "npt.gro 在不在"：目录里可能残留上一次运行的旧产物，
    会把正在跑的预平衡误判成"没开始"。这里用【日志比产物新】来判断
    哪一段正在写，再配合正在运行的 mdrun 进程，基本不会误判。
    日志只有 step 0 时，退回读 XTC 最后一帧。
    """
    nvt_log = os.path.join(w, "nvt.log")
    npt_log = os.path.join(w, "npt.log")

    def newer_than(log, out):
        try:
            return os.path.exists(log) and (
                not os.path.exists(out) or os.path.getmtime(log) > os.path.getmtime(out))
        except OSError:
            return False

    phase = None
    if newer_than(npt_log, os.path.join(w, "npt.gro")):
        phase = "NPT"
    elif newer_than(nvt_log, os.path.join(w, "nvt.gro")):
        phase = "NVT"
    if phase is None:
        return None
    logp = npt_log if phase == "NPT" else nvt_log
    step = last_step(logp) or 0
    ps = step * dt_ps
    if ps <= 0:
        xt = _xtc_last_time(os.path.join(w, phase.lower() + ".xtc"))
        if xt:
            ps = xt[0]
    total = float(meta.get("npt_ps" if phase == "NPT" else "nvt_ps") or 0)
    return {"phase": phase, "ps": round(ps, 1), "total_ps": round(total, 1)}


def _remd_equil_progress(tdirs, remd_meta, dt_ps):
    """REMD 逐温度预平衡进度：当前温度、NVT/NPT、已跑 ps。

    run_remd_group 是逐温度串行做 NVT/NPT；取最近写入的 nvt.xtc/npt.xtc
    所在温度作为当前温度。这样界面能看到"第 5/16 个温度 NVT 35/50 ps"，
    而不是一直 0/100 ns。
    """
    cands = []
    for d in tdirs:
        for phase, prefix in (("NPT", "npt"), ("NVT", "nvt")):
            p = os.path.join(d, prefix + ".xtc")
            try:
                if os.path.exists(p):
                    cands.append((os.path.getmtime(p), p, phase, d))
            except OSError:
                pass
    if not cands:
        return None
    _mtime, p, phase, d = max(cands)
    xt = _xtc_last_time(p)
    ps = xt[0] if xt else 0.0
    total = float(remd_meta.get("equil_npt_ps" if phase == "NPT"
                                else "equil_nvt_ps") or 0)
    if total <= 0:
        return None
    return {"phase": phase, "ps": round(ps, 1), "total_ps": round(total, 1),
            "temp": os.path.basename(d), "prepared": len(tdirs),
            "replicas": int(remd_meta.get("replicas") or len(tdirs))}


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return (f.read() or "").strip()
    except OSError:
        return ""


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _done_steps(path):
    """读取 .done 文件里的步数；不存在返回 None，旧式空标记按 0 处理。"""
    if not os.path.exists(path):
        return None
    raw = _read_text(path)
    return int(raw) if raw.isdigit() else 0


def _new_in_session(path, started_at):
    """文件是否在本次调度开始后写过（用于判断构建阶段走到哪一步）。"""
    if not started_at:
        return False
    try:
        return os.path.getmtime(path) >= float(started_at) - 1.0
    except OSError:
        return False


def _median(values):
    vals = sorted(float(v) for v in values if v and float(v) > 0)
    if not vals:
        return None
    return vals[len(vals) // 2]


def _system_estimate(root, meta, started_at):
    """估算体系构建/能量最小化还剩多久。

    能直接判断"已就绪"就不估；需要重建时，优先用上一次真实构建耗时
    （03_system/.build_info.json 里的 build_s/em_s），没有历史数据才用保守默认值。
    如果构建正在进行，再按 03_system 里已经出现的产物推进进度。
    """
    sysd = os.path.join(root, "03_system")
    em_gro = os.path.join(sysd, "em.gro")
    info_path = os.path.join(sysd, ".build_info.json")
    info = _read_json(info_path)

    sys_ok = (os.path.exists(em_gro)
              and _read_text(os.path.join(sysd, ".system_sig")) == str(meta.get("system_sig", "")))
    em_ok = (sys_ok
             and _read_text(os.path.join(sysd, ".em_sig")) == str(meta.get("em_sig", "")))
    if em_ok:
        return {"needed": False, "phase": "ready", "remaining_s": 0.0,
                "progress": 1.0, "total_s": 0.0, "detail": "体系与 EM 已就绪"}

    # 只重跑 EM：体系指纹没变，em_sig 对不上。
    if sys_ok and not em_ok:
        total = float(info.get("em_s") or 0.0) or 90.0
        progress = 0.0
        em_tpr = os.path.join(sysd, "em.tpr")
        em_log = os.path.join(sysd, "em.log")
        if _new_in_session(em_log, started_at):
            step = last_step(em_log) or 0
            target = int((info.get("em") or {}).get("nsteps") or 50000)
            progress = min(0.95, float(step) / max(target, 1))
        elif _new_in_session(em_tpr, started_at):
            progress = 0.10
        remain = max(1.0, total * (1.0 - progress))
        return {"needed": True, "phase": "em", "remaining_s": remain,
                "progress": progress, "total_s": total,
                "detail": "能量最小化（EM）"}

    # 完整重建：建模 -> 拓扑 -> 加盒 -> 溶剂化 -> 加离子 -> EM
    total = float(info.get("build_s") or 0.0)
    if not total and _new_in_session(info_path, started_at):
        # 旧版本 build_info 里没有 build_s，但 built_at 是构建完成的时刻；
        # 用"调度开始 -> 构建完成"近似一次全流程耗时。
        try:
            dt = os.path.getmtime(info_path) - float(started_at)
            if 5.0 <= dt <= 6 * 3600:
                total = dt
        except (OSError, TypeError, ValueError):
            pass
    if not total:
        total = 180.0

    steps = [
        ("pep.gro", 0.18, "建模/拓扑"),
        ("topol.top", 0.28, "生成拓扑"),
        ("box.gro", 0.40, "加盒"),
        ("solv.gro", 0.66, "溶剂化"),
        ("ionized.gro", 0.82, "加离子"),
        ("em.tpr", 0.86, "能量最小化"),
        ("em.log", 0.90, "能量最小化"),
        ("em.gro", 0.97, "能量最小化"),
    ]
    progress, stage = 0.0, "建模"
    for name, pct, label in steps:
        if _new_in_session(os.path.join(sysd, name), started_at):
            progress, stage = max(progress, pct), label
    remain = max(1.0, total * (1.0 - progress))
    return {"needed": True, "phase": "system", "remaining_s": remain,
            "progress": progress, "total_s": total,
            "detail": stage}


def _rep_equil_estimate(w, meta, dt_ps, nvt_default, npt_default, force=False):
    """估算一个重复的 NVT+NPT 还剩多少秒。

    .done 里的步数要和当前目标步数比较，避免用户把预平衡时长调长后，
    旧的 .done 把"还要继续跑"误判成"已完成"。
    """
    out = {"remaining_s": 0.0, "phase": "done", "ps": 0.0, "total_ps": 0.0,
           "nvt_speed": None, "npt_speed": None, "done": False}
    remaining = 0.0
    phase, cur_ps, cur_total = None, 0.0, 0.0
    for name, key, default_speed in (("nvt", "nvt_ps", nvt_default),
                                     ("npt", "npt_ps", npt_default)):
        total_ps = float(meta.get(key) or 0.0)
        if total_ps <= 0:
            continue
        target_steps = max(1, int(round(total_ps * 1000.0 / dt_ps)))
        logp = os.path.join(w, name + ".log")
        cpt = os.path.join(w, name + ".cpt")
        gro = os.path.join(w, name + ".gro")
        done_steps = _done_steps(os.path.join(w, name + ".done"))
        step = last_step(logp) or 0
        finished = bool(done_steps is not None
                        and (done_steps == 0 or done_steps >= target_steps))
        if not finished and os.path.exists(gro) and not os.path.exists(cpt) and step >= target_steps:
            finished = True
        if force:
            # 体系指纹变了 -> build_system 会归档旧的 rep*，预平衡必须重做。
            # 旧 .done 只用来测速，不能当成新任务已完成。
            finished, step = False, 0
        elif finished:
            step = target_steps

        speed = log_performance(logp) or log_checkpoint_speed(logp, dt_ps)
        if not speed:
            speed = default_speed
        out[name + "_speed"] = speed

        done_ps = min(total_ps, max(0.0, step * dt_ps))
        remain_ps = max(0.0, total_ps - done_ps)
        if remain_ps > 1e-9:
            remaining += remain_ps / 1000.0 / max(speed, 1e-6) * 86400.0
            if phase is None:
                phase, cur_ps, cur_total = name.upper(), done_ps, total_ps

    out["remaining_s"] = remaining
    out["done"] = remaining <= 1e-9
    out["phase"] = phase or "done"
    out["ps"] = round(cur_ps, 1)
    out["total_ps"] = round(cur_total, 1)
    return out


def _schedule_makespan(durations, slots):
    """按实际 semaphore 的先后顺序，把任务放进 N 个并行槽位，返回总墙钟时间。"""
    slots = max(1, int(slots))
    free = [0.0] * slots
    for dur in durations:
        i = min(range(slots), key=lambda k: free[k])
        free[i] += max(0.0, float(dur))
    return max(free) if free else 0.0


def _flow_estimate(root, meta, tasks, started_at, gpu_available, now):
    """全流程估算：体系构建/EM + NVT/NPT + 生产轨迹。"""
    reps = int(meta.get("replicas", 1) or 1)
    dt_ps = float(meta.get("dt_ps", 0.002) or 0.002)
    prod_ns = float(meta.get("prod_ns", 50.0) or 50.0)
    system = _system_estimate(root, meta, started_at)
    full_rebuild = bool(system.get("needed")) and system.get("phase") == "system"

    nvt_default = 150.0 if gpu_available else 45.0
    npt_default = 95.0 if gpu_available else 25.0
    md = os.path.join(root, "04_md")
    eq_by_rep = {}
    eq_speeds = []
    for rep in range(1, reps + 1):
        w = mdlayout.rep_dir(md, rep)
        eq = _rep_equil_estimate(w, meta, dt_ps, nvt_default, npt_default,
                                  force=full_rebuild)
        eq_by_rep[rep] = eq
        for k in ("nvt_speed", "npt_speed"):
            if eq.get(k):
                eq_speeds.append(eq[k])

    actual_speeds = [float(t["speed"]) for t in tasks if t.get("speed")]
    fallback = _median(actual_speeds)
    if not fallback:
        npt_med = _median([eq.get("npt_speed") for eq in eq_by_rep.values()])
        fallback = npt_med * 0.60 if npt_med else (120.0 if gpu_available else 15.0)
    fallback = max(float(fallback), 0.1)

    # 实际调度顺序是：条件在外、重复在内；按这个顺序把"谁的预平衡"
    # 算到该重复的第一条任务上，才能和 mdruns.py 的 semaphore 行为对上。
    slug_order = {c.get("slug", "?"): i for i, c in enumerate(meta.get("conditions") or [])}
    ordered = sorted(tasks, key=lambda t: (slug_order.get(t.get("slug"), 0), t.get("rep", 0)))
    eq_used = set()
    prod_durations, flow_durations = [], []
    for t in ordered:
        task_total = float(t.get("total_ns") or prod_ns)
        remain_ns = (task_total if full_rebuild
                     else max(0.0, task_total - float(t.get("ns") or 0.0)))
        speed = float(t.get("speed") or fallback)
        dur = remain_ns / max(speed, 1e-6) * 86400.0
        prod_durations.append(dur)

        extra = 0.0
        rep = int(t.get("rep") or 0)
        if rep not in eq_used:
            extra = float((eq_by_rep.get(rep) or {}).get("remaining_s") or 0.0)
            eq_used.add(rep)
        flow_durations.append(extra + dur)

    parallel = int(meta.get("parallel") or 0)
    if parallel <= 0:
        parallel = int((meta.get("runtime") or {}).get("parallel") or 0)
    if parallel <= 0:
        parallel = 1 if gpu_available else min(2, os.cpu_count() or 1)
    parallel = max(1, min(parallel, len(ordered) or 1))

    prod_wall = _schedule_makespan(prod_durations, parallel)
    flow_wall = _schedule_makespan(flow_durations, parallel)
    equil_wall = max(0.0, flow_wall - prod_wall)
    total_s = system["remaining_s"] + flow_wall

    all_done = (bool(tasks) and not full_rebuild
                and all(t.get("state") == "done" for t in tasks))
    if all_done:
        total_s = system["remaining_s"]
        equil_wall = prod_wall = flow_wall = 0.0

    if not tasks and not system["needed"]:
        return None

    eq_running = [eq for eq in eq_by_rep.values()
                  if not eq.get("done") and (eq.get("ps") or 0) > 0]
    prod_started = any((t.get("ns") or 0) > 0 or t.get("state") in ("running", "interrupted")
                       for t in tasks)
    if system["needed"]:
        phase = system["phase"] if system["phase"] in ("system", "em") else "system"
        note = "当前：%s %d%%" % (system["detail"], int(round(system["progress"] * 100)))
    elif all_done:
        phase, note = "done", "全部完成"
    elif eq_running:
        eq = eq_running[0]
        phase = "equil"
        note = "当前：预平衡 %s %.0f / %.0f ps" % (eq["phase"], eq["ps"], eq["total_ps"])
    elif not prod_started:
        first = next((eq for eq in eq_by_rep.values() if not eq.get("done")), None)
        phase = "equil"
        note = ("下一步：预平衡 %s" % first["phase"]) if first else "下一步：生产模拟"
    else:
        phase = "prod"
        running_ns = sum(float(t.get("ns") or 0.0) for t in tasks)
        note = "生产阶段：已跑 %.2f / %.2f ns，速度随实测更新" % (
            running_ns, sum(float(t.get("total_ns") or prod_ns) for t in tasks))

    breakdown = {
        "system_s": round(system["remaining_s"], 1),
        "equil_s": round(equil_wall, 1),
        "prod_s": round(prod_wall, 1),
        "total_s": round(total_s, 1),
        "system_detail": system.get("detail", ""),
        "parallel": parallel,
        "prod_speed_used": round(fallback, 1),
    }
    return {"phase": phase, "note": note, "breakdown": breakdown,
            "total_s": max(0.0, total_s)}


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


def _tail_lines(log_path, max_bytes=4 * 1024 * 1024):
    """只读日志尾部。

    正式跑 100 ns 时 prod.log 会越来越大，每次刷新都从头扫一遍既慢又没必要。
    步数、Performance、checkpoint 都只在文件尾部附近。
    """
    try:
        size = os.path.getsize(log_path)
        with open(log_path, encoding="utf-8", errors="replace") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                f.readline()          # 丢掉可能被截断的半行
            return f.readlines()
    except OSError:
        return []


def last_step(log_path):
    """从 mdrun 日志里取最后一个已完成的步数；文件不存在返回 None。"""
    if not os.path.exists(log_path):
        return None
    step = 0
    for line in _tail_lines(log_path):
        m = STEP_RE.match(line)
        if m:
            step = int(m.group(1))
    return step


def log_performance(log_path):
    """从 mdrun 日志里读 GROMACS 自己算出的 ns/day。

    刚开跑时界面还没攒够两次采样（旧逻辑要 20 s），但 mdrun 已经把
    `Performance: 247.590 ...` 写进日志了。直接读它，速度/剩余时间可以
    在第一次轮询就显示，不用让用户干等。
    """
    if not os.path.exists(log_path):
        return None
    last = None
    for line in _tail_lines(log_path):
        m = PERF_RE.match(line)
        if m:
            try:
                v = float(m.group(1))
            except ValueError:
                continue
            if v > 0:
                last = v
    return last


def _parse_ctime(text):
    """GROMACS 日志里的 ctime：'Sun Oct 18 09:15:45 2026' -> epoch 秒。"""
    p = str(text).split()
    if len(p) < 5:
        return None
    try:
        month = _CTIME_MONTHS[p[1][:3].title()]
        day = int(p[2])
        hh, mm, ss = (int(x) for x in p[3].split(":")[:3])
        year = int(p[4])
        return time.mktime((year, month, day, hh, mm, ss, 0, 0, -1))
    except Exception:
        return None


def log_checkpoint_speed(log_path, dt_ps):
    """从 mdrun 日志中相邻的 checkpoint 直接算 ns/day。

    这是测速的主路径，不依赖界面轮询，也不依赖 .status_cache.json 是否可写。
    GROMACS 默认每 5 分钟写一次：
        Writing checkpoint, step 4384800 at Sun Oct 18 09:15:45 2026
    用最近两个（或最近几段的中位数）即可得到稳定速度。
    """
    if not os.path.exists(log_path):
        return None
    pts = []
    started = None
    for line in _tail_lines(log_path):
        m = CHECKPOINT_RE.match(line)
        if m:
            ts = _parse_ctime(m.group(2))
            if ts is not None:
                pts.append((int(m.group(1)), ts))
            continue
        m = STARTED_RE.match(line)
        if m:
            ts = _parse_ctime(m.group(1))
            if ts is not None:
                started, pts = ts, []        # 新一段 mdrun：旧 checkpoint 不参与配对

    def pair_speed(a, b):
        (step_a, ts_a), (step_b, ts_b) = a, b
        dstep, dt = step_b - step_a, ts_b - ts_a
        # 同一秒内连续写多个 checkpoint 会产生假速度，至少间隔 60 s 才算。
        if dstep <= 0 or dt < 60:
            return None
        return dstep * float(dt_ps) / 1000.0 / (dt / 86400.0)

    # 优先用最后几段 checkpoint 的中位数，抗单次 I/O 抖动。
    vals = []
    for i in range(len(pts) - 1, 0, -1):
        v = pair_speed(pts[i - 1], pts[i])
        if v and v > 0:
            vals.append(v)
            if len(vals) >= 3:
                break
    if vals:
        vals.sort()
        return vals[len(vals) // 2]

    # 还没攒到两个 checkpoint 时，用本次 mdrun 启动时间兜底。
    if started is not None and pts:
        v = pair_speed((0, started), pts[-1])
        if v and v > 0:
            return v
    return None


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


def mdrun_procs(root=None):
    """正在跑的 mdrun 进程（只统计属于当前工作区的）。

    按可执行文件名判断, 不拿命令行做模糊匹配: 否则任何命令行里恰好含
    "gmx mdrun" 字样的进程(例如你正在敲的 pgrep -fl "gmx mdrun")
    都会被误判成"有计算在跑"。实现见 mdplatform.procsig（跨平台）。
    """
    return procsig.mdrun_procs(root)


def scheduler_active(root):
    """后台托管是否还挂着（macOS=launchd / Linux=setsid / Windows=detached）。

    root 必须是工作区根：pidfile 在 <root>/logs 下。以前这里传的是代码根，
    安装布局（代码与工作区分离）下会永远报"未运行"；WSL 模式下同样必须
    用工作区根，否则看不到 WSL 侧写的 pidfile。
    名字沿用旧的 launchd 语义，界面 JSON 里的 "launchd" 字段也照旧。
    """
    try:
        return procman.get_manager(root).is_active()
    except Exception:
        return False


def load_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def cache_file(md, root):
    """速度缓存路径。

    优先放在 04_md；如果那个文件被 root 创建过、当前用户写不进去，
    就自动退回 ~/.cache/itim2。以前写失败被静默吞掉，界面就会永远
    显示“测速中”，这正是本次问题的根因之一。
    """
    primary = os.path.join(md, ".status_cache.json")
    try:
        with open(primary, "a", encoding="utf-8"):
            pass
        return primary
    except OSError:
        pass
    base = os.path.join(os.path.expanduser("~"), ".cache", "itim2")
    try:
        os.makedirs(base, exist_ok=True)
    except OSError:
        base = tempfile.gettempdir()
    digest = hashlib.sha1(root.encode("utf-8")).hexdigest()[:12]
    return os.path.join(base, "status_cache_%s.json" % digest)


def save_cache(path, data):
    """原子写，避免两个状态查询同时写时把 JSON 截断。"""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _cfg_get(cfg, key, default=None):
    """支持扁平键（run.replicas）和嵌套 YAML 两种写法。"""
    if not isinstance(cfg, dict):
        return default
    if key in cfg:
        return cfg[key]
    cur = cfg
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _config_stale_reasons(root, meta):
    """比较 04_md/run_meta.json 快照与当前 config.yaml 的关键运行参数。

    进度条 ETA 只能按已同步的 run_meta 计算；如果用户改了界面参数但还没
    点「开始运行」同步，必须明确告诉用户当前显示的是旧批次口径。
    返回 (config_path, config_replicas, reasons)。
    """
    if not meta:
        return "", None, []
    rel = str(meta.get("config_yaml") or "08_gui/config.yaml")
    cands = []
    if os.path.isabs(rel):
        cands.append(rel)
    else:
        cands.append(os.path.join(root, *rel.split("/")))
    cands += [os.path.join(root, "08_gui", "config.yaml"),
              os.path.join(root, "config.yaml")]
    cfg_path = next((p for p in cands if os.path.isfile(p)), "")
    if not cfg_path:
        return "", None, []
    try:
        import yaml
        with open(cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except Exception:
        return cfg_path, None, []
    reasons = []
    cfg_reps = None
    c_reps = _cfg_get(cfg, "run.replicas")
    m_reps = meta.get("replicas")
    if c_reps is not None:
        try:
            cfg_reps = int(float(c_reps))
        except (TypeError, ValueError):
            cfg_reps = None
        if cfg_reps is not None and m_reps is not None:
            try:
                if int(m_reps) != cfg_reps:
                    reasons.append("重复次数：当前配置 %d，进度快照 %d" % (cfg_reps, int(m_reps)))
            except (TypeError, ValueError):
                pass
    c_par = _cfg_get(cfg, "run.parallel")
    m_par = meta.get("parallel")
    try:
        if c_par is not None and m_par is not None and int(float(c_par)) != int(m_par):
            reasons.append("同时运行条数：当前配置 %d，进度快照 %d"
                           % (int(float(c_par)), int(m_par)))
    except (TypeError, ValueError):
        pass
    c_prod = _cfg_get(cfg, "prod.time")
    m_prod = meta.get("prod_ns")
    try:
        if (c_prod is not None and m_prod is not None
                and abs(float(c_prod) - float(m_prod)) > 1e-9):
            reasons.append("生产时长：当前配置 %g ns，进度快照 %g ns"
                           % (float(c_prod), float(m_prod)))
    except (TypeError, ValueError):
        pass
    rows = cfg.get("pressure_conditions") or []
    try:
        if rows:
            prod_default = float(c_prod if c_prod is not None
                                 else (m_prod if m_prod is not None else 100.0))
            c_slugs = [condmod.normalize(r, prod_default).get("slug")
                       for r in rows if isinstance(r, dict) and str(r.get("tag", "")).strip()]
            m_slugs = [c.get("slug") for c in (meta.get("conditions") or [])]
            if c_slugs != m_slugs:
                reasons.append("压强/力学条件表与进度快照不一致")
    except Exception:
        pass
    return cfg_path, cfg_reps, reasons


def collect(root, with_speed=True):
    root = os.path.realpath(root)
    md = os.path.join(root, "04_md")
    meta = {}
    mp = os.path.join(md, "run_meta.json")
    if os.path.exists(mp):
        with open(mp, encoding="utf-8") as f:
            meta = json.load(f)

    cfg_path, cfg_reps, stale_reasons = _config_stale_reasons(root, meta)
    conds = meta.get("conditions") or []
    reps = int(meta.get("replicas", 1) or 1)
    prod_ns = float(meta.get("prod_ns", 50.0) or 50.0)
    dt_ps = float(meta.get("dt_ps", 0.002) or 0.002)
    total_steps = max(int(round(prod_ns * 1000.0 / dt_ps)), 1)

    cache_path = cache_file(md, root) if with_speed else ""
    cache = load_cache(cache_path) if with_speed else {}
    now = time.time()
    procs = mdrun_procs(root)

    # GPU 探测放在任务扫描之前：全流程估算需要知道当前是 GPU 还是 CPU，
    # 以便在还没测到真实速度时给出合理的预平衡/生产速度默认值。
    gpu_info = {}
    try:
        gpu_info = gmxmod.gpu_status(root, load_profile(meta.get("runtime")))
    except Exception as ex:
        gpu_info = {"available": False, "device": "—", "gmx": None,
                    "detail": "GPU 探测失败：%s" % ex}

    tasks = []
    prod_exts = (".tpr", ".cpt", ".xtc", ".log", ".done", ".gro")
    for rep in range(1, reps + 1):
        w = mdlayout.rep_dir(md, rep)
        # 该重复是否还在做预平衡（NVT/NPT），以及做到多少 ps
        eq = _equil_progress(w, meta, dt_ps)
        eq_running = eq is not None
        for c in conds:
            slug, label = c.get("slug", "?"), (c.get("tag") or c.get("label", ""))
            cc = condmod.normalize(c, prod_ns)
            task_ns = float(cc.get("duration_ns") or prod_ns)
            total_steps = max(int(round(task_ns * 1000.0 / dt_ps)), 1)
            remd_meta = meta.get("remd") or {}
            if remd_meta.get("enabled"):
                nested = mdlayout.run_dir(md, rep, slug)
                tdirs = sorted(
                    os.path.join(nested, d) for d in os.listdir(nested)
                    if d.startswith("T") and os.path.isdir(os.path.join(nested, d))
                ) if os.path.isdir(nested) else []
                configured = max(int(remd_meta.get("replicas") or 16), 2)
                cond_label = (cc.get("display") or f"{label or slug}")
                if not tdirs:
                    # REMD 组还没开始建温度目录：不要回退去读旧的非 REMD
                    # npt.log（同一 rep 的旧产物会被误显示成当前进度）。
                    tasks.append({
                        "rep": rep, "slug": slug, "label": label or slug,
                        "dir": nested, "prefix": os.path.join(nested, "T*", "prod"),
                        "ref_p": c.get("ref_p"), "kind": cc.get("kind"),
                        "force_pN": cc.get("force_pN"),
                        "cond": cond_label + "（REMD %d 副本 · 未开始）" % configured,
                        "state": "pending", "ns": 0.0, "total_ns": task_ns,
                        "pct": 0.0, "speed": None, "speed_src": None,
                        "equil": None, "eta_h": None, "eta_text": "—",
                        "remd": True, "remd_temps": 0,
                        "remd_replicas": configured,
                        "remd_prepared": 0, "remd_temperature_K": [],
                    })
                    continue

                steps = [last_step(os.path.join(d, "prod.log")) or 0
                         for d in tdirs]
                minstep = min(steps) if steps else 0
                all_done = all(s >= total_steps for s in steps)
                marker = os.path.exists(os.path.join(nested, "remd.done"))
                prod_started = any(
                    os.path.exists(os.path.join(d, "prod.cpt")) or
                    os.path.exists(os.path.join(d, "prod.log"))
                    for d in tdirs)
                equil = None
                if all_done or marker:
                    state, ns = "done", task_ns
                elif prod_started:
                    state, ns = "running", minstep * dt_ps / 1000.0
                else:
                    # 逐温度 NVT/NPT 预平衡阶段：界面要显示真实进度，
                    # 否则 16 个温度串行跑完前会一直像"卡住"。
                    state, ns = "equilibration", 0.0
                    equil = _remd_equil_progress(tdirs, remd_meta, dt_ps)
                speed = None
                speed_src = None
                if state == "running":
                    for d in tdirs:
                        sp = log_checkpoint_speed(os.path.join(d, "prod.log"), dt_ps)
                        if sp and sp > 0:
                            speed, speed_src = sp, "checkpoint"
                            break
                eta_h = eta_text = None
                if speed and task_ns > ns:
                    eta_h = round((task_ns - ns) / speed * 24.0, 1)
                    eta_text = human_dur((task_ns - ns) / speed * 86400.0)
                tasks.append({
                    "rep": rep, "slug": slug, "label": label or slug,
                    "dir": nested, "prefix": os.path.join(nested, "T*", "prod"),
                    "ref_p": c.get("ref_p"), "kind": cc.get("kind"),
                    "force_pN": cc.get("force_pN"),
                    "cond": (cond_label + "（REMD %d 副本 · 已准备 %d/%d 温度）"
                             % (configured, len(tdirs), configured)),
                    "state": state, "ns": round(ns, 3), "total_ns": task_ns,
                    "pct": round(100.0 * ns / task_ns, 2) if task_ns else 0.0,
                    "speed": round(speed, 1) if speed else None,
                    "speed_src": speed_src, "equil": equil,
                    "eta_h": eta_h, "eta_text": eta_text or "—",
                    "remd": True, "remd_temps": configured,
                    "remd_replicas": configured,
                    "remd_prepared": len(tdirs),
                    "remd_temperature_K": [
                        float(os.path.basename(d)[1:].replace("p", "."))
                        for d in tdirs],
                })
                continue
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
                    with open(done_path, encoding="utf-8", errors="replace") as f:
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
                # 有 mdrun 在跑、但生产文件还没出现 -> 一定是在做预平衡。
                # 这条兜底不依赖文件时间，最可靠。
                state = "equilibration" if (eq_running or procs) else "not_started"
                step = 0

            ns = step * dt_ps / 1000.0
            key = f"{rep}:{slug}"
            speed = None
            speed_src = None
            ckpt_speed = log_checkpoint_speed(log, dt_ps) if (state == "running" and with_speed) else None
            log_speed = log_performance(log) if (state == "running" and with_speed) else None
            if with_speed:
                if state == "running":
                    # 1) 最可靠：日志里相邻 checkpoint 的步数/时间差。
                    if ckpt_speed and ckpt_speed > 0:
                        speed, speed_src = ckpt_speed, "checkpoint"
                    # 2) mdrun 正常结束时会写 Performance。
                    if not speed and log_speed:
                        speed, speed_src = log_speed, "performance"
                    # 3) 界面持续轮询时，用两次采样的步数差（启动瞬间也能很快出数）。
                    prev = cache.get(key)
                    if not speed and prev:
                        dt = now - float(prev[0])
                        dstep = step - float(prev[1])
                        if dt >= 20 and dstep > 0:
                            speed = dstep * dt_ps / 1000.0 / (dt / 86400.0)   # ns/day
                            speed_src = "sample"
                        elif len(prev) > 2 and float(prev[2]) > 0:
                            # 暂停 / 本次采样还没攒够新步数时，沿用上次测到的速度。
                            # 否则一按暂停，"预计剩余"立刻变成"—"，没法看。
                            speed = float(prev[2])
                            speed_src = "cached"
                    # prev[2] 记住最近一次测到的速度，供上面兜底
                    cache[key] = [now, step, round(speed, 4) if speed else 0.0]
                elif key in cache:
                    cache.pop(key, None)     # 任务已完成/还没开始：清掉，别污染下一次统计

            tasks.append({
                "rep": rep, "slug": slug, "label": label or slug,
                "dir": workdir, "prefix": prefix,
                "ref_p": c.get("ref_p"),
                "kind": cc.get("kind"),
                "force_pN": cc.get("force_pN"),
                "cond": cc.get("display") or f"{label or slug}",
                "state": state, "ns": round(ns, 3), "total_ns": task_ns,
                "pct": round(100.0 * ns / task_ns, 2) if task_ns else 0.0,
                "speed": round(speed, 1) if speed else None,
                "speed_src": speed_src,
                "equil": eq if state == "equilibration" else None,
                "eta_h": round((task_ns - ns) / speed * 24.0, 1) if speed else None,
                "eta_text": (human_dur((task_ns - ns) / speed * 86400.0)
                             if (speed and state == "running") else "—"),
            })

    if with_speed:
        save_cache(cache_path, cache)

    paused = bool(procs) and all(s.startswith("T") for _, s in procs)
    sched = scheduler_active(root)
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
    total_ns_all = sum(float(t.get("total_ns") or prod_ns) for t in tasks)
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

    # 全流程估算：建模/EM + 预平衡 + 生产。生产阶段会自动用实测速度修正。
    remain_ns = max(0.0, total_ns_all - total_ns_done)
    speed_sum = sum(speeds)
    flow = _flow_estimate(root, meta, tasks, started_at,
                          bool(gpu_info.get("available")), now)
    if flow:
        remain_s = flow["total_s"]
        bd = flow["breakdown"]
        parts = []
        if bd.get("system_s", 0) >= 0.5:
            parts.append("建模/EM %s" % human_dur(bd["system_s"]))
        if bd.get("equil_s", 0) >= 0.5:
            parts.append("预平衡 %s" % human_dur(bd["equil_s"]))
        if bd.get("prod_s", 0) >= 0.5:
            parts.append("生产 %s" % human_dur(bd["prod_s"]))
        breakdown_text = " + ".join(parts) if parts else "已完成"
        early = [p for p in parts if not p.startswith("生产 ")]
        breakdown_short = "含 " + " + ".join(early) if early else ""
        estimate_phase = flow["phase"]
        estimate_note = flow["note"]
        estimate_breakdown = bd
    else:
        remain_s = None
        breakdown_text = breakdown_short = "—"
        estimate_phase, estimate_note, estimate_breakdown = "", "", {}
    eta_ts = (int(now + remain_s)
              if (remain_s and engine in ("running", "paused")) else None)

    runtime_meta = dict(meta.get("runtime") or {})
    return {
        "root": root, "engine": engine, "launchd": sched,
        "scheduler": sched,
        "config_stale": bool(stale_reasons),
        "config_stale_reasons": stale_reasons,
        "config_replicas": cfg_reps,
        "config_path_checked": cfg_path,
        "exec_env": runtime_meta.get("exec_env") or "native",
        "exec_platform": ("wsl" if (runtime_meta.get("exec_env") == "wsl")
                          else "native"),
        "gmx_path": runtime_meta.get("gmx_path") or "",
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
            "config_stale": bool(stale_reasons),
            "config_replicas": cfg_reps,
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
            "remain_system_s": (estimate_breakdown.get("system_s")
                                if estimate_breakdown else None),
            "remain_equil_s": (estimate_breakdown.get("equil_s")
                               if estimate_breakdown else None),
            "remain_prod_s": (estimate_breakdown.get("prod_s")
                              if estimate_breakdown else None),
            "estimate_phase": estimate_phase,
            "estimate_note": estimate_note,
            "estimate_breakdown": estimate_breakdown,
            "estimate_breakdown_text": breakdown_text,
            "estimate_breakdown_short": breakdown_short,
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
        seg = f"预计剩余: {s['remain_text']}"
        if s.get("estimate_breakdown_text") not in (None, "", "—"):
            seg += f"（{s['estimate_breakdown_text']}）"
        line.append(seg)
        if st["engine"] == "running" and s.get("eta_text", "—") != "—":
            line.append(f"约 {s['eta_text']} 完成")
    elif st["engine"] == "running":
        line.append("预计剩余: 正在估算…")
    if line:
        print("  " + "    ".join(line))
    if s.get("estimate_note"):
        print("  " + s["estimate_note"])
    if s.get("config_stale"):
        print("  ⚠ 当前配置尚未同步到运行批次：" + "；".join(st.get("config_stale_reasons") or []))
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
            print("提示: 引擎已停止但仍有未完成轨迹 -> 运行  python tools/cli.py daemon start  续跑")
        else:
            print("提示: 尚未开始 -> 运行  python tools/cli.py daemon start  开跑")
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
