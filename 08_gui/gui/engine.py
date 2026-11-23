# -*- coding: utf-8 -*-
"""
肽省心 分子模拟执行引擎

设计要点：界面只负责生成 config.yaml，真正干活的是本模块。
好处：图形界面崩溃不影响已开跑的任务；也能纯命令行复现。

用法：
    python -m gui.engine --config config.yaml
    python -m gui.engine --config config.yaml --only em,nvt
    python -m gui.engine --config config.yaml --dry-run
"""
import argparse, json, os, re, shutil, subprocess, sys, threading, time, math
from .config_io import load, to_engine, tc_grps as _tc_grps
from . import runtime
from mdplatform import hidden_subprocess_kwargs


# ------------------------------------------------------------------ 工具
def find_gmx(root=None):
    """定位 gmx。

    优先用 tools/gmxpick.py 直接挑"架构正确的那份真实二进制"
    （envs/md/bin.ARM_NEON_ASIMD/gmx）。envs/md/bin/gmx 只是个 bash 包装
    脚本，靠 `uname -m` 猜 SIMD 目录，从 Finder 启动的 app 里会猜错成
    x86 的 bin.SSE2，然后 exec 一个不存在的文件。
    """
    p = os.environ.get("ITIM2_GMX")
    if p:
        return p
    _code = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, os.path.join(_code, "tools"))
    try:
        import gmxpick
        return gmxpick.gmx_bin(root)
    except Exception:
        pass
    p = shutil.which("gmx")
    if not p:
        raise RuntimeError(
            "找不到 gmx 命令。请先激活项目环境，或设置环境变量 ITIM2_GMX 指向 gmx 可执行文件。")
    return p


class Logger:
    def __init__(self, sink=None):
        self.sink = sink

    def __call__(self, msg, level="INFO"):
        line = f"[{time.strftime('%H:%M:%S')}] {level:5s} {msg}"
        if self.sink:
            self.sink(line)
        else:
            print(line, flush=True)


class PipelineError(Exception):
    pass


# ------------------------------------------------------------------ 小工具
def _ss_code(ss_method) -> str:
    """把界面上的中文选项翻译成 analyze.py 认得的代码。"""
    s = str(ss_method or "")
    if "三类" in s or "dssp3" in s.lower():
        return "dssp3"
    return "dssp8"


def _pairs_json(pairs) -> str:
    """原子对表 -> analyze.py 的 --pairs-json 参数（JSON 字符串）。"""
    clean = []
    for p in (pairs or []):
        try:
            clean.append({
                "name":  str(p.get("name") or f"{p['res1']}-{p['res2']}"),
                "res1":  int(p["res1"]), "atom1": str(p["atom1"]).strip(),
                "res2":  int(p["res2"]), "atom2": str(p["atom2"]).strip(),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return json.dumps(clean, ensure_ascii=False)


# ------------------------------------------------------------------ 主流程
class Pipeline:
    def __init__(self, cfg_engine, log=None, progress=None):
        self.c = cfg_engine
        self.log = log or Logger()
        self.progress = progress or (lambda *a, **k: None)
        self.gmx = None
        self.root = os.path.abspath(self.c["project"]["workdir"])
        # 项目名称是真实生效的参数：出图标题、报告标题都会用它（见 run_figures）
        self.proj = str((self.c.get("project") or {}).get("name") or "").strip()
        self.dirs = {}

    # ---- 目录 ----
    def _dirs(self):
        d = {
            "struct": os.path.join(self.root, "02_structure"),
            "system": os.path.join(self.root, "03_system"),
            "md":     os.path.join(self.root, "04_md"),
            "analysis": os.path.join(self.root, "05_analysis"),
            "fig":    os.path.join(self.root, "06_figures"),
            "report": os.path.join(self.root, "07_report"),
            "logs":   os.path.join(self.root, "logs"),
        }
        for p in d.values():
            os.makedirs(p, exist_ok=True)
        self.dirs = d
        return d

    # ---- 命令执行 ----
    def run(self, args, cwd, step="", stdin=None, allow_fail=False):
        self.log(f"$ {' '.join(args)}")
        out_lines = []
        proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE if stdin else None,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1,
                                **hidden_subprocess_kwargs())
        if stdin:
            proc.stdin.write(stdin); proc.stdin.close()
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            out_lines.append(line)
            if line.strip():
                self.log("    " + line, "GMX")
            self._scan_progress(line, step)
        proc.wait()
        if proc.returncode != 0 and not allow_fail:
            tail = "\n".join(out_lines[-25:])
            raise PipelineError(f"命令失败（{step}）：{' '.join(args[:3])} …\n{tail}")
        return "\n".join(out_lines)

    def _scan_progress(self, line, step):
        m = re.match(r"\s*(\d+)\s+([\d.]+)\s*$", line)
        if m and step:
            self.progress(step, int(m.group(1)), float(m.group(2)))

    # ---- 1. 结构准备 ----
    def prepare_structure(self):
        tools = os.path.join(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))), "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        try:
            from structure_source import prepare_structure as prepare_source
            from structure_source import StructureSourceError
        except Exception as ex:
            raise PipelineError("无法加载初始结构管理模块：%s" % ex)
        try:
            out, rec = prepare_source(
                self.root, self.c, force=False,
                log=lambda msg: self.log(msg))
        except StructureSourceError as ex:
            raise PipelineError("初始结构准备失败：\n%s" % ex)
        self.log("结构来源：%s；pLDDT=%s；初始 DSSP=%s" % (
            rec.get("source_type"), rec.get("plddt_mean"),
            rec.get("initial_dssp") or "未计算"))
        return out

    # ---- 2. 体系构建 ----
    def build_system(self, pdb):
        d = self.dirs["system"]
        top = os.path.join(d, "topol.top")
        if os.path.exists(top) and self.c["project"]["resume"]:
            self.log("拓扑已存在，跳过体系构建")
            return top
        ff = self.c["forcefield"]["ff"]
        water = self.c["forcefield"]["water"]
        self.run([self.gmx, "pdb2gmx", "-f", os.path.abspath(pdb),
                  "-o", "pep.gro", "-p", "topol.top", "-i", "posre.itp",
                  "-ff", ff, "-water", water] + (["-ignh"] if self.c["forcefield"]["ignh"] else []),
                 cwd=d, step="pdb2gmx", stdin="\n" * 20)

        b = self.c["box"]
        self.run([self.gmx, "editconf", "-f", "pep.gro", "-o", "box.gro",
                  "-c" if b["center"] else "-noc",
                  "-d", str(b["distance"]), "-bt", b["type"]], cwd=d, step="editconf")

        self.run([self.gmx, "solvate", "-cp", "box.gro", "-cs", "spc216.gro",
                  "-o", "solv.gro", "-p", "topol.top"], cwd=d, step="solvate")

        ion = self.c["ions"]
        src = "solv.gro"
        if ion["conc"] > 0 or ion["neutralize"]:
            self.run([self.gmx, "grompp", "-f", self.mdp("em"), "-c", "solv.gro",
                      "-p", "topol.top", "-o", "ions.tpr", "-maxwarn", "2"],
                     cwd=d, step="grompp_ions")
            args = [self.gmx, "genion", "-s", "ions.tpr", "-o", "ionized.gro",
                    "-p", "topol.top", "-pname", ion["pname"], "-nname", ion["nname"]]
            if ion["neutralize"]:
                args.append("-neutral")
            if ion["conc"] > 0:
                args += ["-conc", str(ion["conc"])]
            self.run(args, cwd=d, step="genion", stdin="SOL\n")
            src = "ionized.gro"
        else:
            shutil.copy(os.path.join(d, "solv.gro"), os.path.join(d, "ionized.gro"))
        self.log("体系构建完成")
        return top

    # ---- mdp 生成 ----
    def mdp(self, kind, ref_p=None, outdir=None):
        c = self.c
        # 默认写到 04_md/mdp；多条重复并行时必须各写各的，
        # 否则它们会互相覆盖同一个 mdp 文件（种子会串）。
        base = outdir or self.dirs.get("md") or os.path.join(self.root, "04_md")
        d = os.path.join(base, "mdp")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{kind}.mdp")
        common = c["common"]
        # 控温组必须与体系里真实存在的组一致：有离子才是 Water_and_ions，
        # 纯水体系只有 Water。写死会让 grompp 报 Group ... was not found。
        _tc = _tc_grps(c)
        lines = []
        if kind == "em":
            _integ = str(c['em'].get('integrator') or 'steep').strip() or 'steep'
            lines += [f"integrator = {_integ}", f"emtol = {c['em']['emtol']}",
                      f"emstep = {c['em']['emstep']}", f"nsteps = {c['em']['nsteps']}"]
        elif kind == "nvt":
            lines += ["integrator = md", f"dt = {common['dt']}",
                      f"nsteps = {int(c['equil']['nvt_time']/common['dt'])}",
                      "continuation = no", "gen_vel = yes",
                      f"gen_temp = {c['equil']['temperature']}", "gen_seed = -1",
                      f"tcoupl = {c['equil']['tcoupl']}",
                      f"tc-grps = {_tc}",
                      f"tau_t = {c['equil']['tau_t']} {c['equil']['tau_t']}",
                      f"ref_t = {c['equil']['temperature']} {c['equil']['temperature']}",
                      "pcoupl = no"]
        elif kind == "npt":
            lines += ["integrator = md", f"dt = {common['dt']}",
                      f"nsteps = {int(c['equil']['npt_time']/common['dt'])}",
                      "continuation = yes", "gen_vel = no",
                      f"tcoupl = {c['equil']['tcoupl']}",
                      f"tc-grps = {_tc}",
                      f"tau_t = {c['equil']['tau_t']} {c['equil']['tau_t']}",
                      f"ref_t = {c['equil']['temperature']} {c['equil']['temperature']}",
                      f"pcoupl = {c['equil']['pcoupl']}", "pcoupltype = isotropic",
                      f"tau_p = {c['equil']['tau_p']}", f"ref_p = {c['equil']['ref_p']}",
                      f"compressibility = {c['equil']['compress']}"]
        else:  # prod
            lines += ["integrator = md", f"dt = {common['dt']}",
                      f"nsteps = {int(c['prod']['time_ns']*1000/common['dt'])}",
                      "continuation = yes", "gen_vel = no",
                      f"tcoupl = {c['equil']['tcoupl']}",
                      f"tc-grps = {_tc}",
                      f"tau_t = {c['equil']['tau_t']} {c['equil']['tau_t']}",
                      f"ref_t = {c['equil']['temperature']} {c['equil']['temperature']}",
                      f"pcoupl = {c['prod']['pcoupl']}", "pcoupltype = isotropic",
                      f"tau_p = {c['prod']['tau_p']}", f"ref_p = {ref_p}",
                      f"compressibility = {c['equil']['compress']}"]
        lines += [
            f"constraints = {common['constraints']}", "constraint-algorithm = lincs",
            "cutoff-scheme = Verlet", f"nstlist = {common['nstlist']}",
            f"coulombtype = {common['coulombtype']}",
            f"rcoulomb = {common['rcoulomb']}", f"rvdw = {common['rvdw']}",
            f"DispCorr = {common['dispcorr']}", f"pbc = {common['pbc']}",
        ]
        if kind != "em":
            nst_x = max(1, int(c["prod"]["nstxout_ps"] / common["dt"]))
            nst_e = max(1, int(c["prod"]["nstenergy_ps"] / common["dt"]))
            lines += [f"nstxout-compressed = {nst_x}", f"nstenergy = {nst_e}",
                      f"nstlog = {c['prod']['nstlog']}"]
        with open(path, "w", encoding="utf-8") as f:
            f.write("; 由 肽省心 自动生成\n" + "\n".join(lines) + "\n")
        return path

    def dir_abs(self, *parts):
        return os.path.join(self.root, *parts)

    # ---- 3. EM ----
    def run_em(self):
        d = self.dirs["system"]
        if os.path.exists(os.path.join(d, "em.gro")) and self.c["project"]["resume"]:
            self.log("能量最小化已完成，跳过"); return
        self.log("开始能量最小化")
        self.run([self.gmx, "grompp", "-f", self.mdp("em"), "-c", "ionized.gro",
                  "-p", "topol.top", "-o", "em.tpr", "-maxwarn", "2"], cwd=d, step="em")
        em_argv = [self.gmx, "mdrun", "-deffnm", "em"]
        # MPI 构建不接受 -ntmpi（thread-MPI / 单 rank 才用）；REMD 环境会走这里。
        if "mpi" not in os.path.basename(self.gmx).lower():
            em_argv += ["-ntmpi", "1"]
        em_argv += ["-ntomp", str(self.c["run"]["nthreads"])]
        self.run(em_argv, cwd=d, step="em")
        self.log("能量最小化完成")

    # ---- 4/5. 平衡 + 生产 ----
    def _tool(self, name):
        """tools/ 下脚本的绝对路径；不存在返回 None。"""
        p = os.path.join(runtime.tools_dir(), name)
        return p if os.path.exists(p) else None

    def _iter_runs(self):
        """所有生产轨迹（新旧布局都认）-> [{rep, slug, tag, dir, xtc, tpr}]"""
        tools = runtime.tools_dir()
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import mdlayout
        out = []
        for r in mdlayout.iter_runs(self.dirs["md"]):
            out.append({"rep": "rep%d" % r["rep"], "slug": r["slug"],
                        "tag": mdlayout.tag_of(r), "dir": r["dir"],
                        "xtc": r["prefix"] + ".xtc", "tpr": r["prefix"] + ".tpr"})
        return out

    def run_md(self, only_replica=None):
        """生产模拟交给 tools/mdruns.py（跨平台调度器）。

        旧实现自己在 04_md/rep<N>/ 下写 prod_<tag>.xtc 的旧布局，会和调度器的
        新布局（04_md/rep<N>/<slug>/prod.*）打架，还带着"同一条重复的两个压强
        条件抢同一份 nvt.log"的并行 bug。所以这里只做转发，不再自己跑。
        """
        mdruns = self._tool("mdruns.py")
        if not mdruns:
            self.log("未找到 tools/mdruns.py，无法运行生产模拟", "ERROR")
            return
        if only_replica:
            conds = [c for c in self.c["pressure_conditions"]
                     if str(c.get("tag", "")).strip()]
            for c in conds:
                slug = "p" + ("%g" % float(c["ref_p"])).replace(".", "p").replace("-", "m")
                self.run([sys.executable, mdruns, "one", "--rep", str(only_replica),
                          "--slug", slug], cwd=self.root, step="md", allow_fail=True)
        else:
            self.run([sys.executable, mdruns, "dispatch"],
                     cwd=self.root, step="md", allow_fail=True)


    # ---- 6. 分析 ----
    def run_analysis(self):
        """分析交给 tools/mdanalysis.py —— 唯一实现，产物写 05_analysis/data/。"""
        script = self._tool("mdanalysis.py")
        if not script:
            self.log("未找到 tools/mdanalysis.py，跳过分析", "WARN")
            return
        self.run([sys.executable, script, "--root", self.root],
                 cwd=self.root, step="analysis", allow_fail=True)
        self.log("分析完成")


    # ---- 7. 出图 ----
    def _pymol(self):
        p = shutil.which("pymol")
        if p:
            return p
        if self.gmx:
            # gmx 在 <env>/bin.<SIMD>/gmx，同一环境下的 pymol：
            # Linux/macOS 在 <env>/bin/pymol，Windows conda 包在 <env>/Scripts/pymol.exe
            env = os.path.dirname(os.path.dirname(os.path.abspath(self.gmx)))
            for rel in (("bin", "pymol"), ("bin", "pymol.exe"),
                        ("Scripts", "pymol.exe"), ("Scripts", "pymol")):
                cand = os.path.join(env, *rel)
                if os.path.exists(cand):
                    return cand
        return None

    def _render(self, pml, pdb, png, title, dpi):
        pymol = self._pymol()
        if not pymol:
            self.log("找不到 pymol 可执行文件，跳过出图", "WARN")
            return False
        self.run([pymol, "-cq", pml, "--", pdb, png, title, str(dpi)],
                 cwd=os.path.dirname(png), step="figures", allow_fail=True)
        return os.path.exists(png)

    def run_figures(self):
        tool = str((self.c.get("figure") or {}).get("tool") or "PyMOL")
        dpi = int((self.c.get("figure") or {}).get("dpi") or 300)
        if tool == "不出图":
            self.log("出图工具设为「不出图」，跳过"); return
        if tool != "PyMOL":
            self.log(f"出图工具「{tool}」没有接入自动流程，目前只实现了 PyMOL；"
                     f"已跳过。可手动用 06_figures/make_figures.pml 出图。", "WARN")
            return
        pml = os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "..",
            "06_figures", "make_figures.pml"))
        if not os.path.exists(pml):
            self.log(f"未找到出图脚本：{pml}", "WARN"); return

        outdir, sysdir = self.dirs["fig"], self.dirs["system"]
        jobs = [r for r in self._iter_runs()
                if os.path.exists(r["xtc"]) and os.path.exists(r["tpr"])]

        if not jobs:
            gro = os.path.join(sysdir, "npt.gro")
            tpr = os.path.join(sysdir, "npt.tpr")
            if os.path.exists(gro) and os.path.exists(tpr):
                self.log("还没有生产轨迹，先用平衡末帧出图")
                pdb = os.path.join(outdir, "equilibrated_last.pdb")
                self.run([self.gmx, "trjconv", "-s", tpr, "-f", gro, "-o", pdb,
                          "-pbc", "mol", "-center"],
                         cwd=outdir, step="figures", stdin="1\n1\n", allow_fail=True)
                if os.path.exists(pdb):
                    self._render(pml, pdb, os.path.join(outdir, "equilibrated_last.png"),
                                 (self.proj + " · 平衡末帧") if self.proj else "平衡末帧", dpi)
            else:
                self.log("没有可用于出图的结构（既无生产轨迹，也无平衡末帧）", "WARN")
            return

        made = 0
        for r in jobs:
            base, tpr, xtc = r["tag"], r["tpr"], r["xtc"]
            pdb = os.path.join(outdir, base + "_last.pdb")
            self.log(f"出图 {base}（末帧 → PNG，{dpi} dpi）")
            # -dump -1 = 最后一帧；两个 "1" 分别是 -center 与输出组选择（Protein）
            self.run([self.gmx, "trjconv", "-s", tpr, "-f", xtc, "-o", pdb,
                      "-pbc", "mol", "-center", "-dump", "-1"],
                     cwd=outdir, step="figures", stdin="1\n1\n", allow_fail=True)
            if os.path.exists(pdb):
                if self._render(pml, pdb, os.path.join(outdir, base + ".png"),
                                (self.proj + " · " + base) if self.proj else base, dpi):
                    made += 1
        self.log(f"出图完成，共 {made} 张 → {outdir}")

    # ---- 总入口 ----
    def run_all(self, only=None, only_replica=None):
        self.gmx = find_gmx(self.root)
        self.log(f"使用 GROMACS：{self.gmx}")
        self.log(f"工作目录：{self.root}")
        self._dirs()
        steps = only or ["struct", "system", "em", "md", "analysis", "figures"]
        t0 = time.time()
        if "struct" in steps:
            pdb = self.prepare_structure()
        else:
            pdb = os.path.join(self.dirs["struct"], "peptide.pdb")
        if "system" in steps:
            self.build_system(pdb)
        if "em" in steps:
            self.run_em()
        if "md" in steps:
            self.run_md(only_replica)
        if "analysis" in steps:
            self.run_analysis()
        if "figures" in steps:
            self.run_figures()
        self.log(f"全部完成，用时 {(time.time()-t0)/3600:.2f} 小时")


# ------------------------------------------------------------------ CLI
def main():
    ap = argparse.ArgumentParser(description="肽省心 分子模拟执行引擎")
    ap.add_argument("--config", required=True, help="config.yaml 路径")
    ap.add_argument("--only", default="", help="只跑指定阶段，逗号分隔：struct,system,em,md,analysis")
    ap.add_argument("--root", default="",
                    help="覆盖 config.yaml 里的工作目录（调度器用它把出图固定到项目根）")
    ap.add_argument("--replica", type=int, default=0,
                    help="只跑指定编号的重复（供并行调度内部使用）")
    ap.add_argument("--dry-run", action="store_true", help="只打印将要执行的内容")
    a = ap.parse_args()

    cfg = load(a.config)
    eng = to_engine(cfg)
    if a.root:
        eng["project"]["workdir"] = os.path.realpath(a.root)
    if a.dry_run:
        print("=== 引擎配置 ===")
        import json
        print(json.dumps(eng, ensure_ascii=False, indent=2))
        return
    only = [s.strip() for s in a.only.split(",") if s.strip()] or None
    try:
        pl = Pipeline(eng)
        pl.cfg_path = os.path.abspath(a.config)
        pl.run_all(only, only_replica=(a.replica or None))
    except PipelineError as e:
        print("\n[ERROR]", e, file=sys.stderr); sys.exit(1)
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr); sys.exit(130)


if __name__ == "__main__":
    main()
