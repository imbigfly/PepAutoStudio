# -*- coding: utf-8 -*-
"""
后台托管：把调度器从终端里"脱离"出去，关掉终端/关掉界面都不影响计算。

    macOS  -> launchd（沿用原来的 .plist 方案）
    Linux/WSL -> setsid + nohup（WSL 里没有 launchd）

Windows 原生不在支持范围：我们是在 WSL 里跑计算，Windows 侧只放一个启动
快捷方式调 wsl.exe。所以这里遇到 Windows 会明确报错，而不是静默失败。
"""
import os
import signal
import subprocess
import time

from . import MACOS, WINDOWS, system_kind

LABEL = "com.itim2.md"


def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def keepawake_prefix():
    """防休眠前缀命令。

    跑 7 天的任务如果被系统睡死，检查点不写、时间全白费。
    macOS 用 caffeinate；Linux/WSL 不加前缀（WSL 里 inhibit 会因权限失败）。
    注意：两者都挡不住"合盖休眠"，那要靠电源设置。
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
        return os.path.join(self.root, "logs", "mdrun_scheduler.pid")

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
        try:
            with open(self.pidfile, encoding="utf-8", errors="replace") as f:
                pid = int((f.read() or "0").strip())
        except Exception:
            return None
        if pid <= 0:
            return None
        try:
            os.kill(pid, 0)
        except OSError:
            return None
        # 僵尸进程对 kill(pid,0) 是"可见"的，必须单独判掉，
        # 否则调度器早死了界面还显示在运行。
        try:
            with open("/proc/%d/stat" % pid, encoding="utf-8",
                      errors="replace") as f:
                state = f.read().rsplit(")", 1)[1].split()[0]
            if state == "Z":
                return None
        except (OSError, IndexError):
            pass
        # 防 pid 复用：确认这个 pid 真的是 mdruns.py
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
            if "mdruns.py" not in cmd:
                return None
        except OSError:
            pass
        return pid

    def is_active(self):
        return self._pid() is not None

    def stop(self):
        pid = self._pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        try:
            os.remove(self.pidfile)
        except OSError:
            pass


def _shell_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def get_manager(root, label=LABEL):
    kind = system_kind()
    if kind == MACOS:
        return LaunchdManager(root, label)
    if kind == WINDOWS:
        raise RuntimeError(
            "Windows 原生不跑调度器。请在 WSL 里跑（Windows 侧只放一个启动快捷方式）。")
    return SetsidManager(root, label)
