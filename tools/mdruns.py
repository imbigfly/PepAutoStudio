#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
跨平台 MD 调度器（macOS / WSL2-Linux 共用）。

替代原来 04_md/ 下那几个平台绑定的 bash 脚本：

    launch.sh       -> mdruns.py start / dispatch
    run_replica.sh  -> dispatch 内部的 _run_one()
    daemon.sh       -> start|stop|status（后台托管见 mdplatform.procman）
    pause.sh/resume -> pause / resume（见 mdplatform.procsig）
    stop.sh         -> stop

04_md/*.sh 保留为转发壳，老命令照旧能用。

用法:
    python tools/mdruns.py start            # 后台启动（脱离终端，推荐）
    python tools/mdruns.py start --foreground
    python tools/mdruns.py status [--json]
    python tools/mdruns.py stop | pause | resume
    python tools/mdruns.py one --rep 1 --slug p1     # 只跑一条（调试用）
"""
import argparse
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

from mdplatform import load_profile, physical_cores, logical_cores  # noqa: E402
from mdplatform import hidden_subprocess_kwargs             # noqa: E402
from mdplatform import gmx as gmxmod                        # noqa: E402
from mdplatform import procman, procsig                     # noqa: E402
import mdlayout                                             # noqa: E402
import conditions as condmod                                # noqa: E402
import remd as remdmod                                      # noqa: E402
import pullindex                                             # noqa: E402

STEP_RE = re.compile(r"^\s+(\d+)\s+([\d.]+)\s*$")
START_BANNER = "=== ITIM2 MD 调度启动  %s ==="
DONE_BANNER = "=== 全部轨迹完成  %s ==="
LOCK_NAME = ".nvt_lock"
LOCK_WAIT_S = 4 * 3600


# ------------------------------------------------------------------ 小工具
def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Log(object):
    """同时打屏 + 追加写 logs/launch.out。

    时间锚点（调度启动/全部完成）必须写成固定格式，mdstatus.py 靠它算
    "已运行 / 预计剩余"，格式改了这个功能就断。
    """

    def __init__(self, root, echo=True):
        self.path = os.path.join(root, "logs", "launch.out")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.echo = echo
        self._lock = threading.Lock()
        self._same = None          # stdout 是否已经指向本日志文件（见 _stdout_is_log）

    def _stdout_is_log(self):
        """stdout 已经是这个日志文件本身吗？

        后台托管（launchd / setsid）启动时会把 stdout 重定向到 logs/launch.out，
        而 Log 自己又要往同一个文件写一份 —— 不判断就会每行写两遍，日志全是重影。
        用 inode 比较来判断，最省事也最准。
        """
        if self._same is None:
            try:
                a, b = os.fstat(1), os.stat(self.path)
                self._same = (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
            except OSError:
                self._same = False
        return self._same

    def __call__(self, msg=""):
        line = str(msg)
        if not self._stdout_is_log():
            with self._lock:
                try:
                    with open(self.path, "a", encoding="utf-8") as f:
                        f.write(line + "\n")
                except OSError:
                    pass
        if self.echo:
            print(line, flush=True)

    def banner(self, fmt, ts=None):
        self(fmt % (ts or _now()))


def read_nsteps(mdp_path):
    """从 mdp 里取 nsteps；取不到或非法返回 0。"""
    try:
        with open(mdp_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.split(";")[0].split("#")[0].strip()
                if s.startswith("nsteps"):
                    val = s.split("=", 1)[1].strip()
                    n = int(float(val))
                    return n if n > 0 else 0
    except Exception:
        pass
    return 0


def last_step(log_path):
    """从 mdrun 日志里取最后一个已完成的步数。"""
    if not os.path.exists(log_path):
        return 0
    step = 0
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = STEP_RE.match(line)
                if m:
                    step = int(m.group(1))
    except OSError:
        return 0
    return step


def read_done(path):
    """读 .done 标记。返回 (有标记, 步数)；旧式空文件 -> (True, 0)。"""
    if not os.path.exists(path):
        return False, None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = (f.read() or "").strip()
    except OSError:
        return True, 0
    return True, int(raw) if raw.isdigit() else 0


# ------------------------------------------------------------------ 上下文
class Ctx(object):
    def __init__(self, root):
        self.root = os.path.realpath(root)
        self.md = os.path.join(self.root, "04_md")
        self.sys = os.path.join(self.root, "03_system")
        self.mdp = os.path.join(self.md, "mdp")
        with open(os.path.join(self.md, "run_meta.json"), encoding="utf-8") as f:
            self.meta = json.load(f)
        self.profile = load_profile(self.meta.get("runtime"))
        self.conds = [c["slug"] for c in (self.meta.get("conditions") or [])]
        # 条件字典：旧 run_meta 只有 ref_p，normalize() 会自动补成 hydrostatic。
        self.cond = {c["slug"]: condmod.normalize(
                         c, self.meta.get("prod_ns", 100.0))
                     for c in (self.meta.get("conditions") or [])}
        self.refp = {c["slug"]: c.get("ref_p")
                     for c in (self.meta.get("conditions") or [])}
        self.labels = {c["slug"]: c.get("tag") or c.get("label", c["slug"])
                       for c in (self.meta.get("conditions") or [])}
        self.reps = max(int(self.meta.get("replicas") or 1), 1)
        self.dt = float(self.meta.get("dt_ps") or 0.002)
        self.ntomp = int(self.meta.get("nthreads") or 4)
        self.system = dict(self.meta.get("system") or {})
        self.remd = dict(self.meta.get("remd") or {})
        self.copies = max(int(self.system.get("copies", 1) or 1), 1)
        self.system_meta = {}
        try:
            with open(os.path.join(self.sys, "system_meta.json"),
                      encoding="utf-8") as f:
                self.system_meta = json.load(f)
        except Exception:
            self.system_meta = {}
        # 界面「断点续跑」开关。默认 1（旧版 run_meta 里没有这个键也按开启处理）
        self.resume = int(self.meta.get("resume", 1) or 0)
        self.project_name = str(self.meta.get("project_name") or "")
        # REMD（-multidir）必须用外部 MPI 构建：有 MPI 构建就优先选它，
        # 没有则回退普通构建（由 remd.mpi_support 给出明确报错）。
        _want_mpi = bool(self.remd.get("enabled"))
        self.gmx = gmxmod.gmx_bin(self.root, self.profile.gmx_path,
                                  mpi=_want_mpi)
        # macOS arm64 上跑 osx-64 的 gmx_mpi 需要 Rosetta；其余平台为空。
        self.gmx_prefix = []
        if sys.platform == "darwin" and platform.machine() == "arm64":
            try:
                gmxdir = os.path.dirname(os.path.abspath(self.gmx))
                cands = [self.gmx] + glob.glob(
                    os.path.join(gmxdir, "bin.*", os.path.basename(self.gmx)))
                for p in cands:
                    out = subprocess.run(["file", p], capture_output=True,
                                         text=True, timeout=10).stdout
                    if "x86_64" in out:
                        self.gmx_prefix = ["/usr/bin/arch", "-x86_64"]
                        break
            except Exception:
                pass
        self.env = dict(os.environ)
        from mdplatform import mamba_prefix
        self.env["MAMBA_ROOT_PREFIX"] = mamba_prefix(self.root)
        self.env = gmxmod.env_with_gmx(self.root, self.env, self.profile.gmx_path,
                                       mpi=_want_mpi)
        # 项目自带力场（amber99sb-ildn-idp.ff）不在每个 GROMACS 环境里；
        # 用 GMXLIB 指向 tools/forcefields，grompp 才能解析相对 include。
        from mdplatform import fflib
        fflib = fflib()
        if os.path.isdir(fflib):
            old = self.env.get("GMXLIB")
            self.env["GMXLIB"] = fflib + ((":" + old) if old else "")

    def reps_list(self):
        return list(range(1, self.reps + 1))


# ------------------------------------------------------------------ 加锁
class RepLock(object):
    """每个重复一把锁：保证 NVT/NPT 预平衡只被一个进程做。

    两个压强条件如果同时在同一个 rep 目录里跑 NVT，就会抢同一份 nvt.log，
    GROMACS 直接报 "Failed to lock: nvt.log. Already running simulation?"。
    加了锁之后，后到的那个会等前面的把预平衡做完（有 .done 标记，等到了就秒过）。
    """

    def __init__(self, path, log, timeout_s=LOCK_WAIT_S):
        self.path = path
        self.log = log
        self.timeout = timeout_s
        self.fd = None

    def _pid_alive(self, pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def acquire(self):
        t0 = time.time()
        warned = False
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.write(self.fd, str(os.getpid()).encode())
                return True
            except FileExistsError:
                # 陈旧锁：持有者已经不在了 -> 抢过来
                try:
                    with open(self.path, encoding="utf-8", errors="replace") as f:
                        holder = int((f.read() or "0").strip() or 0)
                except (OSError, ValueError):
                    holder = 0
                if holder and not self._pid_alive(holder):
                    self.log("        [lock] 发现陈旧锁（pid=%d 已不存在），接管" % holder)
                    try:
                        os.remove(self.path)
                    except OSError:
                        pass
                    continue
                if time.time() - t0 > self.timeout:
                    raise RuntimeError("等待 %s 上的预平衡锁超时（%.0f 分钟）"
                                       % (self.path, self.timeout / 60.0))
                if not warned:
                    self.log("        [lock] 同一条重复正被另一个条件占用，等它做完预平衡…")
                    warned = True
                time.sleep(10)

    def release(self):
        try:
            if self.fd is not None:
                os.close(self.fd)
        except OSError:
            pass
        self.fd = None
        try:
            os.remove(self.path)
        except OSError:
            pass

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


# ------------------------------------------------------------------ mdrun
def _run_proc(argv, cwd, env, log, echo=True):
    """跑一个子进程，输出实时回显并落日志。"""
    if echo:
        log("$ " + " ".join(argv))
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             **hidden_subprocess_kwargs(),
                             text=True, encoding="utf-8", errors="replace",
                             bufsize=1)
    except OSError as ex:
        raise RuntimeError("启动失败：%s（%s）" % (" ".join(argv), ex))
    for line in p.stdout:
        line = line.rstrip()
        if line:
            log("    " + line)
    p.wait()
    return p.returncode


def grompp(ctx, workdir, mdp, out, struct, ref=None, traj=None, log=None, index=None):
    argv = list(getattr(ctx, "gmx_prefix", []) or []) + [
        ctx.gmx, "grompp", "-f", mdp, "-c", struct]
    if ref:
        argv += ["-r", ref]
    if traj:
        argv += ["-t", traj]
    if index:
        argv += ["-n", index]
    argv += ["-p", os.path.join(ctx.sys, "topol.top"), "-o", out, "-maxwarn", "2"]
    rc = _run_proc(argv, workdir, ctx.env, log)
    if rc != 0 or not os.path.exists(os.path.join(workdir, out)):
        raise RuntimeError("grompp 失败（%s -> %s）" % (os.path.basename(mdp), out))
    return rc


def md_run(ctx, workdir, name, mdp_path, log, ntomp, flags):
    """跑一段带断点续跑的 mdrun。跑满返回 True，被打断返回 False。

    "已完成"两层保护（沿用 bash 版踩坑后的结论）:
      1) 用显式标记文件 <name>.done，并记下"上次跑满的步数"。
         不用比较 .gro/.tpr 时间戳——每次重启都会重跑 grompp 重写 .tpr，
         时间戳法会把已完成的阶段误判成未完成。
      2) 标记只在"日志里实际跑满 nsteps"时才写。mdrun 被信号打断时也会
         正常收尾并返回 0，只看退出码就会给没跑完的轨迹盖上完成章，
         以后再也续不上（这是修过的 bug，别退回去）。
    """
    total = read_nsteps(mdp_path)
    has_done, done_steps = read_done(os.path.join(workdir, name + ".done"))
    if has_done:
        if not done_steps:
            log("[skip  ] %s 已完成（旧式标记，不延长）" % name)
            return True
        if not total or total <= done_steps:
            log("[skip  ] %s 已完成（%d/%d 步）" % (name, done_steps, total or -1))
            return True
        log("[extend] %s 已跑 %d 步，目标提高到 %d 步 -> 从检查点继续"
            % (name, done_steps, total))

    argv = list(getattr(ctx, "gmx_prefix", []) or []) + [
        ctx.gmx, "mdrun", "-deffnm", name]
    cpt = os.path.join(workdir, name + ".cpt")
    if not getattr(ctx, "resume", 1):
        # 界面把「断点续跑」关掉了 -> 丢弃本段的检查点与完成标记，从头重跑。
        # 注意：已经完全跑满的段在上面就 return 了，不会走到这里，所以不会白重做。
        dropped = []
        for suffix in (".cpt", ".done"):
            p = os.path.join(workdir, name + suffix)
            if os.path.exists(p):
                try:
                    os.remove(p)
                    dropped.append(name + suffix)
                except OSError as ex:
                    log("[warn  ] 删除 %s 失败：%s" % (os.path.basename(p), ex))
        if dropped:
            log("[fresh ] 断点续跑已关闭 -> 丢弃 %s，本段从头重跑" % "、".join(dropped))
    elif os.path.exists(cpt) and os.path.getsize(cpt) > 0:
        argv += ["-cpi", name + ".cpt"]
        log("[resume] %s 从检查点续跑" % name)
    argv += ["-ntomp", str(ntomp), "-cpt", "5"]
    if "mpi" not in os.path.basename(ctx.gmx).lower():
        argv += ["-ntmpi", "1"]
    argv += list(flags)
    log("[run   ] %s 开始  %s" % (name, _now()))
    _run_proc(argv, workdir, ctx.env, log)

    step = last_step(os.path.join(workdir, name + ".log"))
    if total and step >= total:
        with open(os.path.join(workdir, name + ".done"), "w",
                  encoding="utf-8") as f:
            f.write("%d\n" % total)
        log("[done  ] %s  %s   已跑满 %d/%d 步" % (name, _now(), step, total))
        return True
    log("[pause ] %s 中断, 停在第 %d/%d 步（检查点已存, 下次自动续跑）  %s"
        % (name, step, total or 0, _now()))
    return False


# ------------------------------------------------------------------ 单条轨迹
def ensure_equilibration(ctx, rep, log, ntomp, flags):
    """NVT -> NPT。每个重复只做一次（靠 .done + 锁）。"""
    w = mdlayout.rep_dir(ctx.md, rep)
    os.makedirs(w, exist_ok=True)
    seed_base = int(ctx.meta.get("seed_base") or 42)
    manual = int(ctx.meta.get("manual_seed") or 0)
    seed = seed_base if manual else seed_base + rep - 1

    with RepLock(os.path.join(w, LOCK_NAME), log):
        # ---- NVT ----
        src = os.path.join(ctx.mdp, "nvt.mdp")
        dst = os.path.join(w, "nvt.mdp")
        with open(src, encoding="utf-8", errors="replace") as f:
            text = f.read()
        # gen_seed 决定初始速度；逐条递增才能保证重复之间彼此独立
        text = re.sub(r"^gen_seed.*$", "gen_seed            = %d" % seed,
                      text, count=1, flags=re.M)
        with open(dst, "w", encoding="utf-8") as f:
            f.write(text)
        log("--- rep%d NVT 预平衡（seed=%d）" % (rep, seed))
        grompp(ctx, w, "nvt.mdp", "nvt.tpr",
               os.path.join(ctx.sys, "em.gro"),
               ref=os.path.join(ctx.sys, "em.gro"), log=log)
        if not md_run(ctx, w, "nvt", dst, log, ntomp, flags):
            return False

        # ---- NPT ----
        npt_src = os.path.join(ctx.mdp, "npt.mdp")
        npt_dst = os.path.join(w, "npt.mdp")
        with open(npt_src, encoding="utf-8", errors="replace") as f:
            npt_text = f.read()
        with open(npt_dst, "w", encoding="utf-8") as f:
            f.write(npt_text)
        log("--- rep%d NPT 预平衡" % rep)
        grompp(ctx, w, "npt.mdp", "npt.tpr", "nvt.gro",
               ref="nvt.gro", traj="nvt.cpt", log=log)
        if not md_run(ctx, w, "npt", npt_dst, log, ntomp, flags):
            return False
    return True


def run_one(ctx, rep, slug, log, ntomp, flags):
    """跑完 (rep, slug) 这一条生产轨迹。"""
    if not ensure_equilibration(ctx, rep, log, ntomp, flags):
        return False

    d = mdlayout.run_dir(ctx.md, rep, slug)
    os.makedirs(d, exist_ok=True)
    c = ctx.cond.get(slug) or condmod.normalize({"ref_p": ctx.refp.get(slug)},
                                                ctx.meta.get("prod_ns", 100.0))
    log("--- rep%d / %s（%s） 生产模拟" % (rep, slug, c.get("display", slug)))
    tmpl = os.path.join(ctx.mdp, "prod_template.mdp")
    with open(tmpl, encoding="utf-8", errors="replace") as f:
        text = f.read()
    text = condmod.apply_to_mdp(text, c, ctx.meta.get("prod_ns", 100.0))

    index = None
    if c.get("kind") == "constant_force":
        # 先按命名组生成/校验索引，再把 mdp 里的组名替换成实际名称。
        info = pullindex.ensure_pull_index(
            ctx.root, ctx.gmx, os.path.join(ctx.sys, "em.gro"), c,
            env=ctx.env, log=log)
        text = text.replace("pull-group1-name    = PullA",
                            "pull-group1-name    = %s" % info["group1"])
        text = text.replace("pull-group2-name    = PullB",
                            "pull-group2-name    = %s" % info["group2"])
        index = info["path"]
        log("        [pull] %s，force=%.4g pN，geometry=%s"
            % (info["selection"], c.get("force_pN", 0.0), c.get("geometry", "axial")))

    mdp_dst = os.path.join(d, "prod.mdp")
    with open(mdp_dst, "w", encoding="utf-8") as f:
        f.write(text)
    grompp(ctx, d, "prod.mdp", "prod.tpr",
           os.path.join(ctx.md, "rep%d" % rep, "npt.gro"),
           traj=os.path.join(ctx.md, "rep%d" % rep, "npt.cpt"), log=log,
           index=index)
    return md_run(ctx, d, "prod", mdp_dst, log, ntomp, flags)


# ------------------------------------------------------------------ REMD
def temp_tag(t):
    """298.15 -> T298p15；380 -> T380（文件名安全、可排序）。"""
    return "T" + ("%g" % float(t)).replace(".", "p")


def _replace_nsteps(text, ps, dt):
    n = max(1, int(round(float(ps) / float(dt))))
    return re.sub(r"^nsteps\s*=.*$", "nsteps              = %d" % n,
                  text, count=1, flags=re.M)


def _replace_temperature(text, temp, seed=None, refp=None):
    text = re.sub(r"__TEMPERATURE__", "%g" % float(temp), text)
    if seed is not None:
        text = re.sub(r"^gen_seed.*$",
                      "gen_seed            = %d" % int(seed),
                      text, count=1, flags=re.M)
    if refp is not None:
        text = text.replace("__REFP__", "%g" % float(refp))
    return text


def _read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _group_done(base, dirs, name="prod"):
    """所有温度目录都跑满才算完成；返回 (done, steps, total)。"""
    total = read_nsteps(os.path.join(base, dirs[0], name + ".mdp"))
    steps = [last_step(os.path.join(base, d, name + ".log")) for d in dirs]
    if not total:
        return False, steps, total
    return all(s >= total for s in steps), steps, total


def run_remd_group(ctx, rep, slug, log, ntomp, flags):
    """跑一个 REMD 组：逐温度平衡 -> 一次 mdrun -multidir。

    注意：这需要带外部 MPI 的 GROMACS；nompi 构建会在 mpi_support() 被拦住。
    """
    ok, detail = remdmod.mpi_support(ctx.gmx)
    if not ok:
        log("[失败] REMD 无法启动：" + detail)
        return False
    rmeta = ctx.remd
    temps = remdmod.temperature_ladder(
        rmeta.get("tmin", 298.15), rmeta.get("tmax", 380.0),
        rmeta.get("replicas", 8), rmeta.get("ladder", "geometric"))
    steps = remdmod.exchange_steps(rmeta.get("exchange_ps", 2.0), ctx.dt)
    base = mdlayout.run_dir(ctx.md, rep, slug)
    os.makedirs(base, exist_ok=True)
    dirs = [temp_tag(t) for t in temps]

    # 已经完整跑完的 REMD 组直接跳过（重复 dispatch / 续跑时很关键）
    if os.path.exists(os.path.join(base, "remd.done")) and all(
            os.path.isdir(os.path.join(base, d)) for d in dirs):
        done, _, total = _group_done(base, dirs)
        if done:
            log("[skip  ] rep%d/%s 的 REMD 组已完成（%d 副本）" % (rep, slug, len(dirs)))
            return True

    # 从非 REMD 切到 REMD 时，slug 根目录下的旧 prod.* 不能继续参与分析；
    # 移到 _pre_remd/ 保留证据，不删除。
    stale = [os.path.join(base, "prod" + ext)
             for ext in (".tpr", ".cpt", ".xtc", ".log", ".edr", ".gro", ".done", ".mdp")]
    stale = [p for p in stale if os.path.exists(p)]
    if stale:
        pre = os.path.join(base, "_pre_remd")
        os.makedirs(pre, exist_ok=True)
        for p in stale:
            try:
                os.replace(p, os.path.join(pre, os.path.basename(p)))
            except OSError:
                pass
        log("[归档] slug 根目录下的旧非 REMD 轨迹已移到 _pre_remd/（%d 个文件）"
            % len(stale))
    seed_base = int(ctx.meta.get("seed_base") or 42)
    cond = ctx.cond.get(slug) or condmod.normalize(
        {"ref_p": ctx.refp.get(slug)}, ctx.meta.get("prod_ns", 100.0))
    if cond.get("kind") == "constant_force":
        log("[失败] REMD 暂不支持与恒力(pull)条件叠加；请改用静水压/单轴条件。")
        return False

    nvt_ps = float(rmeta.get("equil_nvt_ps", 50.0) or 0.0)
    npt_ps = float(rmeta.get("equil_npt_ps", 50.0) or 0.0)
    log("--- rep%d / %s（%s） REMD：%d 副本 %s K，交换每 %.2f ps（%d 步）"
        % (rep, slug, cond.get("display", slug), len(temps),
           "–".join("%g" % t for t in (temps[0], temps[-1])),
           float(rmeta.get("exchange_ps", 2.0)), steps))

    for i, (t, d) in enumerate(zip(temps, dirs)):
        w = os.path.join(base, d)
        os.makedirs(w, exist_ok=True)
        seed = seed_base + rep * 100 + i
        # --- 逐温度 NVT ---
        if nvt_ps > 0:
            text = _replace_temperature(_read_text(os.path.join(ctx.mdp, "nvt.mdp")),
                                        t, seed=seed)
            text = _replace_nsteps(text, nvt_ps, ctx.dt)
            with open(os.path.join(w, "nvt.mdp"), "w", encoding="utf-8") as f:
                f.write(text)
            grompp(ctx, w, "nvt.mdp", "nvt.tpr",
                   os.path.join(ctx.sys, "em.gro"),
                   ref=os.path.join(ctx.sys, "em.gro"), log=log)
            if not md_run(ctx, w, "nvt", os.path.join(w, "nvt.mdp"),
                          log, ntomp, flags):
                return False
        # --- 逐温度 NPT ---
        src_gro = os.path.join(w, "nvt.gro") if nvt_ps > 0 else os.path.join(ctx.sys, "em.gro")
        src_cpt = os.path.join(w, "nvt.cpt") if nvt_ps > 0 else None
        if npt_ps > 0:
            text = _replace_temperature(_read_text(os.path.join(ctx.mdp, "npt.mdp")), t)
            text = _replace_nsteps(text, npt_ps, ctx.dt)
            with open(os.path.join(w, "npt.mdp"), "w", encoding="utf-8") as f:
                f.write(text)
            grompp(ctx, w, "npt.mdp", "npt.tpr", src_gro,
                   ref=src_gro, traj=src_cpt, log=log)
            if not md_run(ctx, w, "npt", os.path.join(w, "npt.mdp"),
                          log, ntomp, flags):
                return False
            src_gro = os.path.join(w, "npt.gro")
            src_cpt = os.path.join(w, "npt.cpt")
        # --- 逐温度生产 tpr（不启动 mdrun）---
        text = _replace_temperature(_read_text(os.path.join(ctx.mdp, "prod_template.mdp")),
                                    t, seed=seed,
                                    refp=ctx.refp.get(slug))
        text = condmod.apply_to_mdp(text, cond, ctx.meta.get("prod_ns", 100.0))
        with open(os.path.join(w, "prod.mdp"), "w", encoding="utf-8") as f:
            f.write(text)
        grompp(ctx, w, "prod.mdp", "prod.tpr", src_gro,
               traj=src_cpt, log=log)

    # --- 续跑策略：只有所有温度都有 prod.cpt 才整体续跑；否则整组从 npt.gro 重启
    have_cpt = [os.path.exists(os.path.join(base, d, "prod.cpt")) for d in dirs]
    resume = all(have_cpt) and bool(ctx.resume)
    if any(have_cpt) and not resume:
        log("[fresh ] REMD 组成绩不一致（部分副本有检查点），整组从各温度 npt.gro 重启")
        for d in dirs:
            for suf in (".cpt", ".done", ".xtc", ".edr", ".log", ".gro"):
                p = os.path.join(base, d, "prod" + suf)
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
    # MPI 版必须由 mpirun 启动，每个 rank 对应一个温度目录；
    # macOS arm64 跑 osx-64 二进制时还要套 arch -x86_64（见 Ctx.gmx_prefix）。
    # Windows 原生用 MS-MPI：mpiexec.exe 在 C:\Program Files\Microsoft MPI\Bin
    # （不在 gmx 旁边），所以先在 gmx 同目录找，再查 PATH。
    launcher = None
    if "mpi" in os.path.basename(ctx.gmx).lower():
        for name in ("mpirun", "mpiexec"):
            p = os.path.join(os.path.dirname(os.path.abspath(ctx.gmx)), name)
            if os.path.exists(p):
                launcher = p
                break
        if launcher is None:
            exe = ("mpiexec.exe", "mpiexec") if os.name == "nt" else \
                ("mpiexec", "mpirun")
            for name in exe:
                p = shutil.which(name)
                if p:
                    launcher = p
                    break
    mdrun_tail = ["mdrun", "-multidir"] + dirs + [
        "-deffnm", "prod", "-replex", str(steps), "-ntomp", str(ntomp), "-cpt", "5"]
    if launcher:
        launch_args = [launcher]
        # 16 副本 × 1 线程在 8 核上需要超订；OpenMPI 用 --oversubscribe。
        try:
            ver = subprocess.run([launcher, "--version"], capture_output=True,
                                 text=True, timeout=15,
                                 **hidden_subprocess_kwargs()).stdout
            # 受限登录会话的 cpuset 可能只有 2 个 CPU；槽位数应按可用 CPU
            # （sched_getaffinity）判断，而不是 /proc/cpuinfo 的物理核数。
            if "Open MPI" in ver and len(dirs) > logical_cores():
                launch_args.append("--oversubscribe")
        except Exception:
            pass
        argv = (list(getattr(ctx, "gmx_prefix", []) or [])
                + launch_args + ["-np", str(len(dirs)), ctx.gmx] + mdrun_tail)
    else:
        argv = (list(getattr(ctx, "gmx_prefix", []) or [])
                + [ctx.gmx] + mdrun_tail)
    if resume:
        argv += ["-cpi", "prod.cpt"]
        log("[resume] REMD 组从各副本检查点续跑")
    argv += list(flags)
    log("[run   ] REMD 组开始 %s（%d 副本 × %g ns）"
        % (_now(), len(dirs), float(ctx.meta.get("prod_ns") or 0)))
    _run_proc(argv, base, ctx.env, log)

    done, steps_now, total = _group_done(base, dirs)
    if done:
        with open(os.path.join(base, "remd.done"), "w", encoding="utf-8") as f:
            f.write("%d\n" % total)
        log("[done  ] REMD 组 %s：%d 副本均跑满 %d 步" % (_now(), len(dirs), total))
        return True
    log("[pause ] REMD 组未全部跑满：%s / %d 步" % (steps_now, total or 0))
    return False


# ------------------------------------------------------------------ 体系就绪
def system_ready(ctx):
    def sig(name):
        p = os.path.join(ctx.sys, name)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                return (f.read() or "").strip()
        except OSError:
            return ""
    return (os.path.getsize(os.path.join(ctx.sys, "em.gro"))
            if os.path.exists(os.path.join(ctx.sys, "em.gro")) else 0) and \
        sig(".system_sig") == str(ctx.meta.get("system_sig", "")) and \
        sig(".em_sig") == str(ctx.meta.get("em_sig", ""))


def _config_yaml_path(ctx):
    """run_meta 里的 config.yaml 路径（v2.0 起是相对路径）→ 绝对路径。"""
    cfg = str((ctx.meta or {}).get("config_yaml") or "08_gui/config.yaml")
    p = cfg if os.path.isabs(cfg) else os.path.join(
        ctx.root, *cfg.split("/"))
    if os.path.isfile(p):
        return p
    for cand in (os.path.join(ctx.root, "08_gui", "config.yaml"),
                 os.path.join(ctx.root, "config.yaml")):
        if os.path.isfile(cand):
            return cand
    return p


def ensure_system(ctx, log):
    if system_ready(ctx):
        return True
    # v1.x 这里 shell 出 bash 04_md/build_system.sh；Windows 原生没有 bash，
    # v2.0 直接调 build_system.py（env/gmx 定位都在 Ctx 里备好了）。
    log("--- 体系需要构建/更新，开始重建体系 ---")
    rc = subprocess.run([sys.executable, os.path.join(_HERE, "build_system.py"),
                         "--config", _config_yaml_path(ctx), "--root", ctx.root],
                        cwd=ctx.root, env=ctx.env,
                        **hidden_subprocess_kwargs()).returncode
    if rc != 0:
        log("【失败】体系构建未通过（退出码 %d），已中止" % rc)
        return False
    log("--- 体系就绪 ---")
    return True


def _run_stream(argv, cwd, env, log, indent="        "):
    """跑一个收尾子命令，并把输出逐行写进调度日志。"""
    e = dict(env or {})
    e["PYTHONUNBUFFERED"] = "1"
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=e, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True,
                             **hidden_subprocess_kwargs(),
                             encoding="utf-8", errors="replace", bufsize=1)
    except Exception as ex:
        log("[auto  ] 启动失败：%s" % ex)
        return 1
    try:
        if p.stdout:
            for line in p.stdout:
                line = line.rstrip()
                if line:
                    log(indent + line)
    finally:
        rc = p.wait()
    return rc


def _figures_step(ctx):
    """自动出图步骤（等价 make_figures.sh，不再依赖 bash/config.sh）。

    图工具/分辨率读 analysis.json 的 fig 段（mdconfig 从界面参数写进去）。
    返回 ((argv, env_extra) 或 None, 说明文字)：不出图/未接入的工具返回
    None 跳过，口径与 shell 版一致。
    """
    fig = {}
    try:
        with open(os.path.join(ctx.md, "analysis.json"),
                  encoding="utf-8") as f:
            fig = (json.load(f) or {}).get("fig") or {}
    except Exception:
        pass
    tool = str(fig.get("tool") or "PyMOL")
    if tool == "不出图":
        return None, "界面设为「不出图」，跳过"
    if tool != "PyMOL":
        return None, "工具「%s」未接入自动流程（目前只实现 PyMOL），跳过" % tool
    # gui.engine 以 -m 方式跑，需要 08_gui 在 sys.path（代码层，不是工作区）
    from mdplatform import code_root
    argv = [sys.executable, "-m", "gui.engine",
            "--config", _config_yaml_path(ctx), "--root", ctx.root,
            "--only", "figures"]
    env = {"PYTHONPATH": os.path.join(code_root(), "08_gui")}
    return (argv, env), ""


def finalize(ctx, log):
    """全部生产轨迹完成后的自动收尾：出图 -> 分析 -> 报告。

    这一段放在调度器里做，不依赖图形界面是否还开着。任何一步失败都只记录
    日志，不回滚已经完成的模拟数据；下次运行 finalize 会继续补做。
    """
    log("[auto  ] 全部轨迹完成，开始自动收尾（出图 → 分析 → 报告）…")
    fig, note = _figures_step(ctx)
    steps = []
    if fig is None:
        if note:
            log("[auto  ] 自动出图：%s" % note)
    else:
        steps.append(("自动出图", fig[0], fig[1]))
    steps += [
        ("自动分析", [sys.executable, os.path.join(_HERE, "mdanalysis.py"),
                      "--root", ctx.root], None),
        ("CD 实验口径", [sys.executable, os.path.join(_HERE, "cd_experiment.py"),
                          "--root", ctx.root, "--from-run-meta"], None),
        ("生产段 QC", [sys.executable, os.path.join(_HERE, "qc_production.py"),
                        "--root", ctx.root], None),
        ("力扫描判定", [sys.executable, os.path.join(_HERE, "forcescan.py"),
                        "--root", ctx.root], None),
        ("批次清单", [sys.executable, os.path.join(_HERE, "runstore.py"),
                      "--root", ctx.root, "manifest"], None),
        ("自动报告", [sys.executable, os.path.join(_HERE, "mdreport.py"),
                      "--root", ctx.root], None),
    ]
    ok_all = True
    for title, argv, extra_env in steps:
        log("[auto  ] %s 开始…" % title)
        e = dict(ctx.env)
        if extra_env:
            for k, v in extra_env.items():
                e[k] = v + (os.pathsep + e[k] if e.get(k) else "")
        rc = _run_stream(argv, ctx.root, env=e, log=log)
        if rc == 0:
            log("[auto  ] %s 完成" % title)
        else:
            ok_all = False
            log("[auto  ] %s 失败（退出码 %d），继续后面的步骤" % (title, rc))
    if ok_all:
        log("[auto  ] 收尾完成：05_analysis/data、06_figures、07_report 已更新")
    else:
        log("[auto  ] 收尾有失败项，请查看上面的 [auto] 日志；模拟数据未受影响")
    return ok_all


# ------------------------------------------------------------------ 调度
def _scheduler_procs(root):
    """找到正在跑的 mdruns.py 进程（排除自己）。"""
    me = os.getpid()
    out = []
    try:
        text = subprocess.run(["ps", "-Ao", "pid=,command="],
                              capture_output=True, text=True,
                              **hidden_subprocess_kwargs(),
                              encoding="utf-8", errors="replace",
                              timeout=10).stdout
    except Exception:
        return out
    needle = os.path.join("tools", "mdruns.py")
    real_root = os.path.normcase(os.path.realpath(root))
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        pid, _, cmd = line.partition(" ")
        if (needle in cmd and "dispatch" in cmd and pid.isdigit()
                and int(pid) != me and real_root in os.path.normcase(cmd)):
            out.append(int(pid))
    return out


def dispatch(root, echo=True):
    """调度主循环。"""
    # Windows 原生：没有 caffeinate 前缀可用，调度器自己声明"工作期间勿睡眠"。
    from mdplatform import procman as _procman
    _procman.apply_keepawake()
    log = Log(root, echo=echo)
    ctx = Ctx(root)
    if not ctx.conds:
        log("【失败】run_meta.json 里没有压强条件")
        return 1
    if not os.path.exists(os.path.join(ctx.mdp, "nvt.mdp")):
        log("【失败】找不到 04_md/mdp/nvt.mdp。请先在界面点「开始运行」生成 mdp。")
        return 1

    gpu_ok, gpu_detail = gmxmod.has_gpu(root, ctx.profile, gmx=ctx.gmx, env=ctx.env)
    if ctx.profile.want_gpu and not gpu_ok:
        log("【失败】界面要求强制 GPU，但检测不通过：%s" % gpu_detail)
        return 1
    if ctx.profile.forbid_gpu:
        gpu_ok = False
    flags = gmxmod.mdrun_flags(ctx.profile, gpu_ok)
    remd_on = bool(ctx.remd.get("enabled"))
    if remd_on:
        ok, detail = remdmod.mpi_support(ctx.gmx)
        if not ok:
            log("【失败】REMD 需要带外部 MPI 的 GROMACS：%s" % detail)
            log("       当前构建不能执行 -multidir；请安装 MPI 版运行环境，或关闭 REMD。")
            return 1
        nrep = max(2, int(ctx.remd.get("replicas") or 8))
        ntomp = int(ctx.remd.get("ntomp") or 0) or max(1, physical_cores() // nrep)
        concurrent = max(1, int(ctx.remd.get("concurrent") or 1))
        plan = {"parallel": concurrent, "ntomp": ntomp, "gpu": gpu_ok}
        if gpu_ok:
            log("【提醒】REMD 与 GPU 卸载同时使用时，请确认每副本的 GPU 分配；"
                "默认建议 REMD 走 CPU。")
    else:
        plan = ctx.profile.plan(len(ctx.conds) * ctx.reps, gpu_ok,
                                meta_parallel=int(ctx.meta.get("parallel") or 0),
                                meta_ntomp=int(ctx.meta.get("nthreads") or 0))
        ntomp = plan["ntomp"]

    log.banner(START_BANNER)
    if ctx.project_name:
        log("项目: %s" % ctx.project_name)
    log("平台: %s" % ctx.profile.system_cn)
    rt_meta = dict(ctx.meta.get("runtime") or {})
    if (rt_meta.get("exec_env") or "").strip().lower() == "wsl":
        log("执行环境: WSL2（%s）  引擎环境: %s"
            % (rt_meta.get("wsl_distro") or "自动",
               rt_meta.get("wsl_env_prefix") or "自动"))
    else:
        log("执行环境: 本机（%s）" % ctx.profile.system_cn)
    log("GROMACS: %s" % ctx.gmx)
    log("设备: %s -> %s" % (ctx.profile.device, "GPU 加速" if plan["gpu"] else "纯 CPU"))
    log("GPU 探测: %s" % gpu_detail)
    if flags:
        log("mdrun GPU 参数: %s" % " ".join(flags))
    if remd_on:
        log("REMD: %d 副本 × %d 条件 × %d 重复 = %d 组"
            % (int(ctx.remd.get("replicas") or 8), len(ctx.conds),
               ctx.reps, len(ctx.conds) * ctx.reps))
        log("并发组: %d   每副本线程: %d" % (plan["parallel"], ntomp))
    else:
        log("轨迹: %d 重复 x %d 压强 = %d 条"
            % (ctx.reps, len(ctx.conds), ctx.reps * len(ctx.conds)))
        log("并发: %d   每轨线程: %d" % (plan["parallel"], ntomp))
    if ctx.copies > 1:
        log("多拷贝: %d 条链/体系" % ctx.copies)
    log("")

    if not ensure_system(ctx, log):
        return 1

    # 任务顺序：按"条件"在外、"重复"在内 —— 这样并发的一对总是不同 rep，
    # 天然避开同一个 rep 里两个条件抢 nvt.log 的坑（那个坑让 4 条只跑了 1 条）。
    tasks = [(rep, slug) for slug in ctx.conds for rep in ctx.reps_list()]
    sem = threading.Semaphore(plan["parallel"])
    state = {"abort": False, "failed": 0}
    lock = threading.Lock()
    threads = []

    def worker(rep, slug):
        sem.acquire()
        if state["abort"]:
            sem.release()
            return
        t0 = time.time()
        try:
            if remd_on:
                ok = run_remd_group(ctx, rep, slug, log, ntomp, flags)
            else:
                ok = run_one(ctx, rep, slug, log, ntomp, flags)
        except Exception as ex:
            log("[error] rep%d/%s 异常：%s" % (rep, slug, ex))
            ok = False
        finally:
            sem.release()
        with lock:
            if ok:
                log("[ok    ] rep%d/%s 完成  用时 %s"
                    % (rep, slug, time.strftime("%H:%M:%S", time.gmtime(time.time() - t0))))
            else:
                state["failed"] += 1
                state["abort"] = True
                log("[stop  ] rep%d/%s 未跑完 -> 不再派发新任务。"
                    "重新 start 会从检查点续跑。" % (rep, slug))

    for rep, slug in tasks:
        if state["abort"]:
            log("[skip  ] rep%d/%s 已取消派发" % (rep, slug))
            continue
        th = threading.Thread(target=worker, args=(rep, slug), daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join()

    if state["failed"] == 0:
        log.banner(DONE_BANNER)
        finalize(ctx, log)
        return 0
    log("=== 本轮结束（有未完成轨迹）  %s ===" % _now())
    return 1


# ------------------------------------------------------------------ 命令
def cmd_start(root, foreground=False):
    mgr = procman.get_manager(root)
    if mgr.is_active():
        print("【已拒绝】调度器已在运行（%s）。" % mgr.kind)
        print("  查看进度: python tools/mdruns.py status")
        print("  强制重启: python tools/mdruns.py stop 然后 start")
        return 1
    if procsig.mdrun_procs(root):
        print("【已拒绝】检测到已有 gmx mdrun 在跑，避免写坏同一批文件。")
        for pid, st in procsig.mdrun_procs(root):
            print("    pid=%s stat=%s" % (pid, st))
        return 1
    try:
        ctx = Ctx(root)
        if ctx.remd.get("enabled"):
            ok, detail = remdmod.mpi_support(ctx.gmx)
            if not ok:
                print("【已拒绝】REMD 需要带外部 MPI 的 GROMACS。")
                print("  " + detail)
                print("  请安装 MPI 版运行环境，或在界面里关闭 REMD。")
                return 1
    except Exception:
        pass
    # --root 必须显式传给后台进程：安装布局下代码目录 != 工作区，
    # 后台进程 main() 在缺 --root 时会回落到 _HERE/..（安装目录），
    # 于是去读 <安装目录>/04_md/run_meta.json 并 FileNotFoundError。
    argv = [sys.executable, os.path.join(_HERE, "mdruns.py"),
            "--root", root, "dispatch"]
    if foreground:
        return dispatch(root, echo=True)
    keep = procman.keepawake_prefix()
    if keep:
        argv = keep + argv
    try:
        msg = mgr.start(argv, cwd=root)
    except Exception as ex:
        print("【启动失败】%s" % ex)
        return 2
    print(msg)
    print("  查看进度: python tools/mdruns.py status")
    return 0


def cmd_stop(root):
    log = Log(root, echo=False)
    # 顺序很关键（反了可能丢掉最多 5 分钟进度）:
    #   1) 先冻结调度进程 —— 否则 mdrun 一退出，调度器会立刻拉起下一条轨迹
    #   2) 再给 mdrun 发 TERM，让它把检查点写完整、干净退出
    #   3) 最后摘掉托管，回收残余子进程
    for pid in _scheduler_procs(root):
        try:
            os.kill(pid, 19)                 # SIGSTOP
            print("已冻结调度进程 pid=%d" % pid)
        except OSError as ex:
            print("冻结 pid=%d 失败：%s" % (pid, ex))
    _wait_mdrun_done(log, root)
    mgr = procman.get_manager(root)
    try:
        mgr.stop()
        print("已停止后台托管（%s）" % mgr.kind)
    except Exception as ex:
        print("(停止托管失败：%s)" % ex)
    for pid in _scheduler_procs(root):
        try:
            os.kill(pid, 18)                 # SIGCONT
            os.kill(pid, 15)                 # SIGTERM
            print("已结束调度进程 pid=%d" % pid)
        except OSError:
            pass
    if procsig.mdrun_procs(root):
        print("注意: 仍有 mdrun 存活，等几秒后再看一次 status")
    else:
        print("全部计算进程已停止。检查点已保存，可用 start 续跑")
    return 0


def _wait_mdrun_done(log, root, timeout=30):
    pids = [p for p, _ in procsig.mdrun_procs(root)]
    if not pids:
        print("没有正在运行的 mdrun")
        return
    ok, bad = procsig.terminate(pids)
    print("已发送停止信号: %s（等待写检查点…）" % ", ".join(ok))
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not procsig.mdrun_procs(root):
            break
        time.sleep(1)
    left = procsig.mdrun_procs(root)
    if left:
        print("仍有 %d 个 mdrun 未退出" % len(left))


def cmd_pause(root):
    ok, bad = procsig.pause(root=root)
    for p in ok:
        print("已暂停 pid=%s" % p)
    for b in bad:
        print("  %s" % b)
    if ok:
        print("用  python tools/mdruns.py resume  继续")
    return 0


def cmd_resume(root):
    ok, bad = procsig.resume(root=root)
    for p in ok:
        print("已继续 pid=%s" % p)
    for b in bad:
        print("  %s" % b)
    return 0


def cmd_status(root, as_json=False, args=()):
    argv = [sys.executable, os.path.join(_HERE, "mdstatus.py"), "--root", root] + list(args)
    if as_json:
        argv.append("--json")
    return subprocess.run(argv, cwd=root,
                          **hidden_subprocess_kwargs()).returncode


def cmd_one(root, rep, slug):
    log = Log(root, echo=True)
    ctx = Ctx(root)
    gpu_ok, detail = gmxmod.has_gpu(root, ctx.profile, gmx=ctx.gmx, env=ctx.env)
    if ctx.profile.forbid_gpu:
        gpu_ok = False
    flags = gmxmod.mdrun_flags(ctx.profile, gpu_ok)
    plan = ctx.profile.plan(1, gpu_ok,
                            meta_parallel=int(ctx.meta.get("parallel") or 0),
                            meta_ntomp=int(ctx.meta.get("nthreads") or 0))
    log("GROMACS: %s" % ctx.gmx)
    log("设备: %s（%s）" % ("GPU 加速" if plan["gpu"] else "纯 CPU", detail))
    ok = run_one(ctx, int(rep), slug, log, plan["ntomp"], flags)
    return 0 if ok else 1


def cmd_finalize(root):
    """手动补跑自动收尾（出图 -> 分析 -> 报告）。"""
    log = Log(root, echo=True)
    return 0 if finalize(Ctx(root), log) else 1


def main():
    ap = argparse.ArgumentParser(description="肽省心 跨平台 MD 调度器")
    ap.add_argument("--root", default=None)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("start", help="启动调度（后台）")
    p.add_argument("--foreground", action="store_true")
    sub.add_parser("dispatch", help="调度主循环（后台进程用）")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("pause")
    sub.add_parser("resume")
    p = sub.add_parser("one")
    p.add_argument("--rep", required=True)
    p.add_argument("--slug", required=True)
    sub.add_parser("finalize", help="全部跑完后补做：出图 -> 分析 -> 报告")

    a = ap.parse_args()
    root = a.root or os.path.realpath(os.path.join(_HERE, ".."))
    if a.cmd in (None, "status"):
        extra = ["--json"] if getattr(a, "json", False) else []
        return cmd_status(root, as_json=getattr(a, "json", False), args=extra)
    if a.cmd == "start":
        return cmd_start(root, foreground=a.foreground)
    if a.cmd == "dispatch":
        return dispatch(root, echo=True)
    if a.cmd == "stop":
        return cmd_stop(root)
    if a.cmd == "pause":
        return cmd_pause(root)
    if a.cmd == "resume":
        return cmd_resume(root)
    if a.cmd == "one":
        return cmd_one(root, a.rep, a.slug)
    if a.cmd == "finalize":
        return cmd_finalize(root)
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
