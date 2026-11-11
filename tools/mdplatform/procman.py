# -*- coding: utf-8 -*-
"""
后台托管：把调度器从终端里"脱离"出去，关掉终端/关掉界面都不影响计算。

    macOS         -> launchd（沿用 v1.x 的 .plist 方案）
    Linux/WSL     -> setsid 脱离终端（WSL 里没有 launchd）
    Windows 原生  -> DETACHED_PROCESS 脱离控制台 + pidfile + psutil 校验
                     （v2.0 新增：不再依赖 WSL2，原生后台跑计算）

三平台的"验活"逻辑一致：写 pidfile 后必须确认进程真的活着（僵尸/秒退都
要识别出来），并用命令行关键词防 pid 复用——以前"写完 pid 就报已启动"，
调度器秒退后界面永远停在"待运行"，这个坑踩过一次。
"""
import os
import signal
import subprocess
import time

from . import MACOS, WINDOWS, system_kind

LABEL = "com.itim2.md"

try:
    import psutil
except ImportError:                                   # pragma: no cover
    psutil = None


def pidfile_name():
    """按执行环境区分 pidfile。

    Windows 原生与 WSL 是两个 PID 命名空间：共用 mdrun_scheduler.pid 时，
    WSL 里的 stop() 可能把同号的无关进程当成调度器。分开命名后，
    原生和 WSL 的 daemon 各自验活、各自停止，不会误杀。
    """
    if os.environ.get("PEPEASE_EXEC_ENV", "").strip().lower() == "wsl":
        return "mdrun_scheduler.wsl.pid"
    return "mdrun_scheduler.pid"


def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def keepawake_prefix():
    """防休眠前缀命令。

    跑 7 天的任务如果被系统睡死，检查点不写、时间全白费。
    macOS 用 caffeinate；Linux/WSL 不加前缀（WSL 里 inhibit 会因权限失败）；
    Windows 原生没有前缀命令，改由调度器进程自己调 apply_keepawake()。
    注意：所有方式都挡不住"合盖休眠"，那要靠电源设置。
    """
    kind = system_kind()
    if kind == MACOS:
        return ["caffeinate", "-i"]
    if kind == "linux":
        # 曾经想用 systemd-inhibit 防休眠，但在 WSL 里普通用户没有 polkit 权限，
        # 它必然以 "Failed to inhibit: Access denied" 退出（退出码 1），
        # 而它是命令前缀 —— 一旦失败，整个调度器就起不来。
        # 所以 Linux/WSL 一律不加前缀：睡眠交给 Windows 电源设置 /
        # 服务器侧的 systemd 策略（systemctl mask sleep.target）去管。
        return []
    return []


def apply_keepawake():
    """调度器进程内的防休眠（Windows 原生专用，其余平台 no-op）。

    Windows 没有 caffeinate 这类前缀命令，等效 API 是
    SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)：
    声明"本线程工作期间系统不要睡眠"。调度器启动时调用一次即可，
    进程退出后自动失效，无需清理。
    """
    if system_kind() != WINDOWS or os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    except Exception:
        pass                                          # 防休眠失败不应阻断计算


class Manager(object):
    kind = "?"

    def __init__(self, root, label=LABEL):
        self.root = root
        self.label = label
        self.log_path = os.path.join(root, "logs", "launch.out")

    def start(self, argv, cwd=None):        # pragma: no cover - 抽象
        raise NotImplementedError

    def is_active(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError


class LaunchdManager(Manager):
    """macOS：写一份 .plist 交给 launchd，再用 kickstart 精确启动一次。

    为什么不用 `launchctl submit`：submit 提交的任务退出后会被 launchd
    反复自动拉起（实测退出 10 秒后又起一次），跑完还会不停重跑。
    .plist 里显式写 KeepAlive=false / RunAtLoad=false 才可控。
    """
    kind = "launchd"

    @property
    def plist(self):
        return os.path.expanduser("~/Library/LaunchAgents/%s.plist" % self.label)

    def _write_plist(self, argv):
        cmd = "exec " + " ".join(_shell_quote(a) for a in argv) \
              + " >> " + _shell_quote(self.log_path) + " 2>&1"
        body = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>%s</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>-c</string>
    <string>%s</string>
  </array>
  <key>RunAtLoad</key>
  <false/>
  <key>KeepAlive</key>
  <false/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
</dict>
</plist>
""" % (self.label, _xml_escape(cmd))
        os.makedirs(os.path.dirname(self.plist), exist_ok=True)
        with open(self.plist, "w", encoding="utf-8") as f:
            f.write(body)

    def _domain(self):
        return "gui/%d" % os.getuid()

    def start(self, argv, cwd=None):
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        self._write_plist(argv)
        subprocess.run(["launchctl", "bootout", "%s/%s" % (self._domain(), self.label)],
                       capture_output=True)
        time.sleep(1)
        p = subprocess.run(["launchctl", "bootstrap", self._domain(), self.plist],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if p.returncode != 0:
            raise RuntimeError("launchctl bootstrap 失败：%s %s"
                               % (p.stdout.strip(), p.stderr.strip()))
        subprocess.run(["launchctl", "kickstart", "%s/%s" % (self._domain(), self.label)],
                       capture_output=True)
        time.sleep(2)
        return "已通过 launchd 启动：%s\n  日志：%s" % (self.label, self.log_path)

    def _pid(self):
        try:
            out = subprocess.run(["launchctl", "list"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace",
                                 timeout=10).stdout
        except Exception:
            return None
        for line in out.splitlines():
            cols = line.split()
            if len(cols) >= 3 and cols[2] == self.label:
                return None if cols[0] in ("-", "") else cols[0]
        return None

    def is_active(self):
        return self._pid() is not None

    def stop(self):
        subprocess.run(["launchctl", "bootout", "%s/%s" % (self._domain(), self.label)],
                       capture_output=True)


class SetsidManager(Manager):
    """Linux / WSL：setsid 开一个新会话，彻底脱离终端与父进程。"""
    kind = "setsid"

    @property
    def pidfile(self):
        return os.path.join(self.root, "logs", pidfile_name())

    def start(self, argv, cwd=None):
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        cmd = "exec " + " ".join(_shell_quote(a) for a in argv)
        with open(self.log_path, "a", encoding="utf-8") as logf:
            logf.write("\n--- setsid 启动 %s ---\n" % time.strftime("%F %T"))
            logf.flush()
            p = subprocess.Popen(["bash", "-c", cmd],
                                 stdout=logf, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL,
                                 cwd=cwd or self.root,
                                 start_new_session=True)     # == setsid
        with open(self.pidfile, "w", encoding="utf-8") as f:
            f.write(str(p.pid))

        # 关键：启动后必须确认它真的活着。
        # 以前写完 pid 就报"已启动"，即使子进程立刻退出（zombie 也能通过
        # kill(pid,0) 检测），界面就会永远停在"待运行"。
        time.sleep(1.2)
        rc = p.poll()
        if rc is not None:
            tail = ""
            try:
                with open(self.log_path, encoding="utf-8", errors="replace") as f:
                    tail = "".join(f.readlines()[-25:]).strip()
            except OSError:
                pass
            try:
                os.remove(self.pidfile)
            except OSError:
                pass
            raise RuntimeError(
                "后台调度启动后立即退出（退出码 %s）。日志 %s：\n%s"
                % (rc, self.log_path, tail or "(空)"))
        return "已通过 setsid 脱离终端启动（pid=%d）\n  日志：%s" % (p.pid, self.log_path)

    def _pid(self):
        return _alive_pid(self.pidfile, "mdruns.py")

    def is_active(self):
        return self._pid() is not None

    def stop(self):
        pid = self._pid()
        if pid:
            _stop_pid(pid)
        try:
            os.remove(self.pidfile)
        except OSError:
            pass


def _shell_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def _alive_pid(pidfile, needle):
    """从 pidfile 读 pid 并确认它真的活着，且命令行含 needle（防 pid 复用）。

    三平台统一实现（psutil）：替代 v1.x SetsidManager 里 /proc 专用的
    僵尸判断与 cmdline 匹配。psutil 缺失时退化为仅存活检查。
    返回 pid 或 None。
    """
    try:
        with open(pidfile, encoding="utf-8") as f:
            pid = int((f.read() or "0").strip())
    except Exception:
        return None
    if pid <= 0:
        return None
    if psutil is None:
        try:
            os.kill(pid, 0)
            return pid
        except OSError:
            return None
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return None
        if needle:
            try:
                cmd = " ".join(proc.cmdline())
                if needle not in cmd:
                    return None
            except psutil.AccessDenied:
                pass                                   # 无权限读 cmdline：以存活为准
        return pid
    except psutil.NoSuchProcess:
        return None
    except psutil.AccessDenied:
        return pid                                     # 进程在，只是读不了详情


def _stop_pid(pid):
    """礼貌终止一个进程（调度器本身）。gmx 子进程的停止由 procsig 负责。"""
    if psutil is not None:
        try:
            psutil.Process(pid).terminate()
            return
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            pass
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


class WindowsManager(Manager):
    """Windows 原生：DETACHED_PROCESS 脱离控制台，pidfile + psutil 验活。

    v2.0 前计算只能在 WSL2 里跑（这里直接抛错）；现在 Windows 是一等公民。
    注意 argv 必须是可直接执行的列表（不含 bash），cmd_start 传进来的正是
    [python.exe, mdruns.py, dispatch]，天然满足。
    """
    kind = "detached"

    @property
    def pidfile(self):
        return os.path.join(self.root, "logs", pidfile_name())

    def start(self, argv, cwd=None):
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        flags = 0
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags |= subprocess.DETACHED_PROCESS
        if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
            flags |= subprocess.CREATE_NEW_PROCESS_GROUP
        with open(self.log_path, "a", encoding="utf-8", errors="replace") as logf:
            logf.write("\n--- detached 启动 %s ---\n" % time.strftime("%F %T"))
            logf.flush()
            p = subprocess.Popen(argv, cwd=cwd or self.root,
                                 stdout=logf, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL,
                                 creationflags=flags, close_fds=True)
        with open(self.pidfile, "w", encoding="utf-8") as f:
            f.write(str(p.pid))

        # 与 SetsidManager 相同的验活纪律：启动后必须确认真的活着。
        time.sleep(1.2)
        rc = p.poll()
        if rc is not None:
            tail = ""
            try:
                with open(self.log_path, encoding="utf-8", errors="replace") as f:
                    tail = "".join(f.readlines()[-25:]).strip()
            except OSError:
                pass
            try:
                os.remove(self.pidfile)
            except OSError:
                pass
            raise RuntimeError(
                "后台调度启动后立即退出（退出码 %s）。日志 %s：\n%s"
                % (rc, self.log_path, tail or "(空)"))
        return "已在后台脱离启动（pid=%d）\n  日志：%s" % (p.pid, self.log_path)

    def _pid(self):
        return _alive_pid(self.pidfile, "mdruns.py")

    def is_active(self):
        return self._pid() is not None

    def stop(self):
        pid = self._pid()
        if pid:
            _stop_pid(pid)
        try:
            os.remove(self.pidfile)
        except OSError:
            pass


def get_manager(root, label=LABEL):
    kind = system_kind()
    if kind == MACOS:
        return LaunchdManager(root, label)
    if kind == WINDOWS:
        return WindowsManager(root, label)
    return SetsidManager(root, label)
