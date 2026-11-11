# -*- coding: utf-8 -*-
"""REMD 温度阶梯、交换日志解析与 MPI 能力检测。

本模块只做纯计算/解析，不启动 GROMACS；调度逻辑在 tools/mdruns.py。
"""
import math
import re
import subprocess

from mdplatform import hidden_subprocess_kwargs


class RemdError(RuntimeError):
    pass


def temperature_ladder(tmin, tmax, n, kind="geometric"):
    """返回 n 个温度（保留两位小数、严格递增、去重）。"""
    n = int(n)
    if n < 2:
        raise RemdError("温度副本数必须 ≥ 2")
    tmin, tmax = float(tmin), float(tmax)
    if tmax <= tmin:
        raise RemdError("最高温度必须大于最低温度")
    if str(kind).lower().startswith("lin"):
        temps = [tmin + i * (tmax - tmin) / (n - 1) for i in range(n)]
    else:
        ratio = (tmax / tmin) ** (1.0 / (n - 1))
        temps = [tmin * ratio ** i for i in range(n)]
    out = []
    for t in temps:
        v = round(float(t), 2)
        if out and v <= out[-1]:
            v = round(out[-1] + 0.01, 2)
        out.append(v)
    if out[-1] > round(tmax, 2) + 0.01:
        out[-1] = round(tmax, 2)
    if len(set(out)) != n:
        raise RemdError("温度阶梯在两位小数下出现重复，请减少副本数或扩大温度范围")
    return out


def ladder_gaps(temps):
    return [round(float(temps[i + 1]) - float(temps[i]), 4)
            for i in range(len(temps) - 1)]


def exchange_steps(exchange_ps, dt_ps, nstcalcenergy=100):
    """把交换间隔换算成步数，并检查必须是整数且能被 nstcalcenergy 整除。"""
    steps = float(exchange_ps) / float(dt_ps)
    if abs(steps - round(steps)) > 1e-6:
        raise RemdError(
            f"交换间隔 {exchange_ps} ps / 步长 {dt_ps} ps = {steps:.3f} 步，不是整数")
    steps = int(round(steps))
    if steps % int(nstcalcenergy) != 0:
        raise RemdError(
            f"交换步数 {steps} 不能被 nstcalcenergy={nstcalcenergy} 整除")
    return steps


def mpi_support(gmx):
    """检测 gmx 是否带外部 MPI（-multidir 的前提）。

    返回 (supported, detail)。thread_mpi / built-in 都不支持多模拟。
    """
    try:
        p = subprocess.run([gmx, "--version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20,
                           **hidden_subprocess_kwargs())
    except Exception as ex:
        return False, "无法运行 gmx --version：%s" % ex
    text = (p.stdout or "") + (p.stderr or "")
    lib = ""
    for line in text.splitlines():
        if "MPI library:" in line:
            lib = line.split("MPI library:", 1)[1].strip()
            break
    low = lib.lower()
    if not lib:
        return False, "gmx --version 没有报告 MPI 库"
    if "thread_mpi" in low or "built in" in low or "built-in" in low:
        return False, ("当前 GROMACS 是内置 thread_mpi（%s），不支持 -multidir。"
                       "REMD 需要外部 MPI 版 GROMACS（Linux/macOS: OpenMPI/MPICH；"
                       "Windows: MS-MPI）。" % lib)
    return True, lib


# GROMACS 的日志里没有直接的"接受/尝试"表；可靠的是日志末尾的
# Empirical Transition Matrix（行=副本，列=温度，对角=未移动概率）。
# "Accepted Exchanges:" 那行是副本/顺序信息，不能当成接受次数。
_EVENT_RE = re.compile(r"Replica exchange at step\s+(\d+)", re.I)
_REPL_ROW_RE = re.compile(r"^Repl\s+(.+)$")


def parse_exchange_log(text):
    """从一份 mdrun .log 里抽取交换事件与经验转移矩阵。

    返回 dict：events（交换步数）、acceptance（1-平均对角）、diag、matrix。
    矩阵缺失时 acceptance 为 None，调用方应显示“日志未记录”。
    """
    events = 0
    rows = []
    in_matrix = False
    header_seen = False
    for line in (text or "").splitlines():
        if _EVENT_RE.search(line):
            events += 1
        low = line.lower()
        if "empirical transition matrix" in low:
            in_matrix = True
            rows = []
            header_seen = False
            continue
        if in_matrix:
            stripped = line.strip()
            if not header_seen and stripped.startswith("Repl") and "." not in stripped:
                header_seen = True       # 列标题 1 2 3 4，不是数据行
                continue
            m = _REPL_ROW_RE.match(stripped)
            if m:
                vals = []
                for tok in m.group(1).split():
                    try:
                        vals.append(float(tok))
                    except ValueError:
                        pass
                if vals:
                    rows.append(vals)
            elif rows and line.strip() and not line.strip().startswith(("#", ";")):
                in_matrix = False
    matrix = []
    if rows:
        n = len(rows)
        for r in rows:
            # 每行末尾通常带一个行号；概率列数应等于副本数
            vals = r[:-1] if len(r) == n + 1 else r
            if len(vals) == n:
                matrix.append(vals)
        if len(matrix) != n:
            matrix = []
    acceptance = None
    diag = []
    if matrix:
        diag = [float(matrix[i][i]) for i in range(len(matrix))]
        acceptance = 1.0 - sum(diag) / len(diag)
    return {"events": events, "acceptance": acceptance, "diag": diag,
            "matrix": matrix,
            "source": "Empirical Transition Matrix" if matrix else
                      ("prod.log 交换事件行" if events else "日志未记录")}


def summarize_exchange(log_paths, temps=None):
    """合并多个温度副本的日志，给出全局接受率与每个温度的转移矩阵。"""
    total_events = 0
    accs = []
    per_temp = {}
    for t, path in zip(temps or [], log_paths):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        r = parse_exchange_log(text)
        total_events += r["events"]
        per_temp[str(t)] = r
        if r["acceptance"] is not None:
            accs.append(r["acceptance"])
    return {
        "events": total_events,
        "acceptance": (sum(accs) / len(accs)) if accs else None,
        "per_temperature": per_temp,
        "source": ("Empirical Transition Matrix" if accs else
                   ("prod.log 交换事件行" if total_events else "日志未记录")),
    }
