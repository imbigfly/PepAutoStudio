#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
从 config.yaml 构建可跑的 MD 体系（界面第 ①②③ 页对应的真实动作）。

流程:
  1) 按序列建模（PyMOL fab）           -> 02_structure/peptide.pdb
  2) pdb2gmx 生成拓扑（力场/水模型/端基/补氢） -> 03_system/pep.gro, topol.top
  3) editconf 加盒（形状/边界距离/居中）  -> 03_system/box.gro
  4) solvate 加水                        -> 03_system/solv.gro
  5) genion 加盐（浓度/离子种类/中和）    -> 03_system/ionized.gro
  6) 能量最小化（算法/emtol/emstep/步数） -> 03_system/em.gro

两条指纹（写进 03_system/.system_sig 与 .em_sig）:
  - 体系指纹变了（序列/力场/盒子/离子…）  -> 重建 03_system，并**归档**旧的 04_md/rep*
  - 只改 EM 参数                          -> 只重跑能量最小化（不白费溶剂化时间）

用法:
  python tools/build_system.py --config 08_gui/config.yaml --root <项目根> [--force]
  python tools/build_system.py ... --only-structure     # 只建模，不跑 MD 前的准备
"""
import argparse, fnmatch, glob, hashlib, json, os, re, shutil, subprocess, sys, time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "08_gui"))
try:
    from gui.config_io import to_engine
except Exception:
    to_engine = None

# 体系/EM 指纹从 tools/signatures.py 统一导入（以前这里另写一份，导致与
# mdconfig 的指纹永远不相等，进而每次开跑都误判"需要重建"并归档掉已有轨迹）。
sys.path.insert(0, _HERE)                            # noqa: E402
from signatures import system_signature, em_signature   # noqa: E402,F401
from mdplatform import hidden_subprocess_kwargs          # noqa: E402
import gmxpick      # noqa: E402  见 tools/gmxpick.py：绕开会误判 SIMD 目录的 bin/gmx 包装脚本


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class BuildError(Exception):
    pass


# ------------------------------------------------------------------ 环境
class Gmx:
    def __init__(self, root, nthreads=4):
        self.root = root
        from mdplatform import mamba_prefix
        self.env = dict(os.environ)
        self.env["MAMBA_ROOT_PREFIX"] = mamba_prefix(root)
        self.env = gmxpick.env_with_gmx(root, self.env)
        from mdplatform import fflib
        fflib = fflib()
        if os.path.isdir(fflib):
            old = self.env.get("GMXLIB")
            self.env["GMXLIB"] = fflib + ((":" + old) if old else "")
        self.nt = nthreads

    def cmd(self, *args):
        # 直接用真实二进制，别走 envs/md/bin/gmx 那个按 uname 猜 SIMD 目录的包装脚本
        return [gmxpick.gmx_bin(self.root)] + [str(a) for a in args]

    @property
    def is_mpi(self):
        """外部 MPI 构建不能加 -ntmpi（那是 thread-MPI 专有参数）。"""
        return "mpi" in os.path.basename(self.cmd()[0]).lower()

    def run(self, args, cwd, stdin="", allow_fail=False, quiet=False):
        p = subprocess.run(self.cmd(*args), cwd=cwd, input=stdin,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=self.env,
                           **hidden_subprocess_kwargs())
        out = (p.stdout or "") + (p.stderr or "")
        if not quiet:
            for ln in out.splitlines():
                if ln.strip():
                    log("    " + ln)
        if p.returncode != 0 and not allow_fail:
            raise BuildError(f"gmx {args[0]} 失败（退出码 {p.returncode}）：\n"
                             + "\n".join(out.splitlines()[-18:]))
        return p.returncode, out


# ------------------------------------------------------------------ 端基
def parse_terminus_menu(out):
    """从 pdb2gmx -ter 的输出里解析两个端基菜单。
    返回 (n_menu, c_menu)；菜单是 [(序号, 标签), ...]。没菜单返回 (None, None)。
    """
    n_menu = c_menu = None
    cur = None
    for ln in out.splitlines():
        s = ln.strip()
        if s.startswith("Select start terminus"):
            cur = "n"; n_menu = []
            continue
        if s.startswith("Select end terminus"):
            cur = "c"; c_menu = []
            continue
        if cur and s and s[0].isdigit() and ":" in s:
            idx, lab = s.split(":", 1)
            try:
                i = int(idx.strip())
            except ValueError:
                cur = None
                continue
            (n_menu if cur == "n" else c_menu).append((i, lab.strip()))
            continue
        if cur and s.startswith(("Start terminus", "End terminus", "Checking")):
            cur = None
    return n_menu, c_menu


def pick_index(menu, want):
    """按标签挑序号。want: 'charged' / 'neutral'，side: 'n' / 'c'。"""
    for i, lab in menu:
        base = lab.split("(")[0].strip().upper()
        if want == "n_charged" and base in ("NH3+", "NH3"):
            return i
        if want == "n_neutral" and base == "NH2":
            return i
        if want == "c_charged" and base.endswith("COO-"):
            return i
        if want == "c_neutral" and base == "COOH":
            return i
    return None


def _read(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def _count_ions(topol, *names):
    """从 topol.top 的 [ molecules ] 段里数离子分子个数。"""
    want = {str(n).upper() for n in names if n}
    total, in_mol = 0, False
    try:
        with open(topol, encoding="utf-8", errors="ignore") as f:
            for line in f:
                t = line.strip()
                if t.startswith("["):
                    in_mol = t.replace(" ", "").lower() == "[molecules]"
                    continue
                if not in_mol or not t or t.startswith(";"):
                    continue
                parts = t.split()
                if len(parts) >= 2 and parts[0].upper() in want:
                    try:
                        total += int(parts[1])
                    except ValueError:
                        pass
    except OSError:
        return 0
    return total


def _write(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


# ------------------------------------------------------------------ 主流程
class Builder:
    def __init__(self, root, cfg_engine, force=False):
        self.root = os.path.realpath(root)
        self.e = cfg_engine
        self.force = force
        self.sys = os.path.join(self.root, "03_system")
        self.struct = os.path.join(self.root, "02_structure")
        self.md = os.path.join(self.root, "04_md")
        self.mdp = os.path.join(self.md, "mdp")
        self.g = Gmx(self.root, nthreads=int(cfg_engine["run"]["nthreads"]))
        # 与 mdconfig 选定的指纹路径写法保持一致；老 run_meta 没有这个键时，
        # 按当前进程所在环境推断（WSL 里用 wsl，其余 native）。
        self.sig_style = ""
        try:
            with open(os.path.join(self.md, "run_meta.json"),
                      encoding="utf-8") as f:
                st = (json.load(f) or {}).get("signature_style")
            if st in ("native", "wsl"):
                self.sig_style = st
        except Exception:
            pass
        if not self.sig_style:
            from mdplatform import execenv
            self.sig_style = "wsl" if execenv.inside_wsl() else "native"
        for d in (self.sys, self.struct, self.md, self.mdp):
            os.makedirs(d, exist_ok=True)

    # ---- 归档 ----
    def archive_old_runs(self, why):
        reps = [d for d in os.listdir(self.md)
                if d.startswith("rep") and os.path.isdir(os.path.join(self.md, d))]
        ts = time.strftime("%Y%m%d_%H%M%S")
        dst = os.path.join(self.md, f"_archive_{ts}")
        moved = []
        if reps:
            os.makedirs(dst, exist_ok=True)
            for d in reps:
                shutil.move(os.path.join(self.md, d), os.path.join(dst, d))
                moved.append(d)
        # 旧体系的分析数据/图/报告同样已失效，跟着轨迹一起移入归档，
        # 避免重建后、重算前结果页仍展示旧体系的结果。
        def _move_matching(sub, patterns, keep=()):
            src = os.path.join(self.root, sub)
            if not os.path.isdir(src):
                return 0
            n = 0
            for name in os.listdir(src):
                if name in keep or name.startswith("_archive") or name == ".gitkeep":
                    continue
                p = os.path.join(src, name)
                if not any(fnmatch.fnmatch(name, pat) for pat in patterns):
                    continue
                dpath = os.path.join(dst, sub, name)
                os.makedirs(os.path.dirname(dpath), exist_ok=True)
                try:
                    shutil.move(p, dpath)
                    n += 1
                except Exception:
                    pass
            return n

        n_data = _move_matching("05_analysis/data", ("*",))
        n_fig = _move_matching("06_figures", ("*.png", "*.pdb", "*_electrostatics.pml", "#*#"),
                               keep=("make_figures.pml", "extract_frames.sh"))
        n_rep = _move_matching("07_report", ("*.md", "diagnostic_plan.json"))
        if not moved and not (n_data or n_fig or n_rep):
            return None
        os.makedirs(dst, exist_ok=True)
        note = os.path.join(dst, "README.txt")
        _write(note, f"这些轨迹/分析结果是在体系参数变化前跑的，已自动归档。\n原因：{why}\n"
                     f"若要恢复：把对应文件移回原目录即可（脚本会按 .done 标记续跑/跳过）。\n")
        log(f"[归档] {len(moved)} 个旧轨迹目录 + {n_data} 个分析文件 / {n_fig} 个图 / "
            f"{n_rep} 个报告 -> {dst}（{why}）")
        return dst

    # ---- 1. 建模 ----
    def build_structure(self):
        try:
            from structure_source import prepare_structure, StructureSourceError
        except Exception as ex:
            raise BuildError("无法加载初始结构管理模块：%s" % ex)
        try:
            pdb, rec = prepare_structure(self.root, self.e, force=self.force, log=log)
        except StructureSourceError as ex:
            raise BuildError("初始结构准备失败：\n%s" % ex)
        log("[建模] %s -> %s（%d 字节；pLDDT=%s；初始 DSSP=%s）" % (
            rec.get("source_type"), pdb, os.path.getsize(pdb),
            rec.get("plddt_mean"), rec.get("initial_dssp") or "未计算"))
        return pdb

    # ---- 2. 拓扑 ----
    def make_topology(self, pdb):
        ff = self.e["forcefield"]["ff"]
        water = self.e["forcefield"]["water"]
        ignh = self.e["forcefield"]["ignh"]
        term = self.e["forcefield"]["termini"]      # charged / neutral / capped
        if ff == "amber99sb-ildn-idp":
            try:
                from gui.config_io import _gmx_top_dir
                topdir = _gmx_top_dir()
                if topdir and not os.path.isdir(os.path.join(topdir, ff + ".ff")):
                    raise BuildError(
                        "缺少 IDP 力场目录：%s/%s.ff\n"
                        "请先运行 01_setup/install_forcefields.sh（或重新安装本项目环境）。"
                        % (topdir, ff))
            except BuildError:
                raise
            except Exception:
                pass
        # GROMACS 的 -water 只接受编译时内置的名字；TIP4P-D 先用 tip4p 生成拓扑，
        # 再把 include 换成 tip4p-d.itp（电荷 ±0.58/∓1.16，LJ 用 TIP4P/2005）。
        water_arg = "tip4p" if water == "tip4p-d" else water
        args = ["pdb2gmx", "-f", os.path.abspath(pdb), "-o", "pep.gro",
                "-p", "topol.top", "-i", "posre.itp", "-ff", ff,
                "-water", water_arg, "-nobackup"]
        if ignh:
            args.append("-ignh")

        if term == "capped":
            raise BuildError(
                "「封端 ACE / NME」在当前 GROMACS 的 pdb2gmx 里无法自动完成：\n"
                "ACE/NME 需要出现在输入结构里才能被识别。请在界面「端基处理」里\n"
                "改选「带电端基」或「中性端基」。")

        if term == "charged":
            # 默认就是带电端基（NH3+/COO-）；先探测该力场认不认 -ter 菜单
            rc, out = self.g.run(args + ["-ter"], self.sys, stdin="0\n0\n",
                                 allow_fail=True, quiet=True)
            n_menu, c_menu = parse_terminus_menu(out)
            if n_menu:
                i_n = pick_index(n_menu, "n_charged")
                i_c = pick_index(c_menu, "c_charged")
                if i_n is None or i_c is None:
                    raise BuildError("无法在该力场的端基菜单里找到 NH3+/COO-")
                rc, out = self.g.run(args + ["-ter"], self.sys,
                                     stdin=f"{i_n}\n{i_c}\n", quiet=True)
            log(f"[拓扑] 端基 = 带电（NH3+ / COO-）"
                + ("（该力场 -ter 无菜单，用默认端基）" if not n_menu else ""))
        else:  # neutral
            rc, out = self.g.run(args + ["-ter"], self.sys, stdin="0\n0\n",
                                 allow_fail=True, quiet=True)
            n_menu, c_menu = parse_terminus_menu(out)
            if not n_menu:
                raise BuildError(
                    f"力场 {ff} 没有端基菜单（`pdb2gmx -ter` 不询问），无法改成中性端基。\n"
                    "经核查，本机 GROMACS 的全部力场目录里都没有 `[ termini ]` 定义，"
                    "所以「中性端基」在当前环境下任何力场都跑不通。\n"
                    "请在界面「端基处理」里改回「带电端基 NH3+ / COO-」（pH 7 下也是正确的）。")
            i_n = pick_index(n_menu, "n_neutral")
            i_c = pick_index(c_menu, "c_neutral")
            if i_n is None or i_c is None:
                raise BuildError(f"力场 {ff} 的端基菜单里没有 NH2 / COOH 选项")
            rc, out = self.g.run(args + ["-ter"], self.sys, stdin=f"{i_n}\n{i_c}\n")
            log(f"[拓扑] 端基 = 中性（NH2 / COOH），菜单序号 {i_n}/{i_c}")

        if rc != 0:
            raise BuildError(f"pdb2gmx 失败（退出码 {rc}）：\n"
                             + "\n".join(out.splitlines()[-18:]))
        if water == "tip4p-d":
            top_path = os.path.join(self.sys, "topol.top")
            with open(top_path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            new = re.sub(r'([^\s"]*/)?tip4p\.itp', r'\1tip4p-d.itp', text)
            if new == text:
                raise BuildError(
                    "已选择 TIP4P-D，但 topol.top 里找不到 tip4p.itp include；"
                    "无法替换为 tip4p-d.itp。")
            with open(top_path, "w", encoding="utf-8") as f:
                f.write(new)
            log("[拓扑] 水模型 include 已替换为 tip4p-d.itp（TIP4P-D）")
        # 校验产物
        gro = os.path.join(self.sys, "pep.gro")
        top = os.path.join(self.sys, "topol.top")
        if not (os.path.exists(gro) and os.path.exists(top)):
            raise BuildError("pdb2gmx 没有产出 pep.gro / topol.top")
        nterm = cterm = None
        for ln in open(top, encoding="utf-8"):
            if ln.startswith("; residue") and "rtp" in ln:
                parts = ln.split()
                if len(parts) >= 5:
                    if nterm is None:
                        nterm = parts[4]
                    cterm = parts[4]
        n_atoms = sum(1 for _ in open(gro, encoding="utf-8")) - 2
        log(f"[拓扑] 完成：{n_atoms} 个原子，N 端 {nterm} / C 端 {cterm}")
        return top

    # ---- 2.5 多拷贝装配 ----
    def apply_copies(self):
        """把单体 pep.gro 复制成 N 份，并把 topol.top 的蛋白计数改成 N。

        拓扑仍由单体 pdb2gmx 生成，只改 [molecules] 计数；这样避免多链
        pdb2gmx 的端基菜单需要 2N 行 stdin 的坑。返回复杂体系 .gro 路径。
        """
        sys_cfg = (self.e.get("system") or {})
        copies = max(1, int(sys_cfg.get("copies", 1) or 1))
        if copies <= 1:
            return os.path.join(self.sys, "pep.gro")
        try:
            from assemble_copies import assemble, AssemblyError
        except Exception as ex:
            raise BuildError("无法加载多拷贝装配模块：%s" % ex)
        out_gro = os.path.join(self.sys, "complex.gro")
        out_pdb = os.path.join(self.struct, "complex.pdb")
        try:
            rec = assemble(
                os.path.join(self.sys, "pep.gro"), out_gro, out_pdb,
                copies=copies,
                arrangement=str(sys_cfg.get("arrangement") or "random"),
                seed=int(sys_cfg.get("assembly_seed", 2026) or 2026),
                min_sep_nm=float(sys_cfg.get("min_sep_nm", 0.45) or 0.45),
                sheet_spacing_nm=float(sys_cfg.get("sheet_spacing_nm", 0.48) or 0.48),
                target_conc_mM=float(sys_cfg.get("target_conc_mM", 0.0) or 0.0),
                box_distance_nm=float((self.e.get("box") or {}).get("distance", 1.0)),
                log=log)
        except AssemblyError as ex:
            raise BuildError("多拷贝装配失败：\n%s" % ex)
        self.assembly = rec
        self._patch_molecule_count(os.path.join(self.sys, "topol.top"), copies)
        log("[多拷贝] %d 条链，盒子 %.2f nm，等效浓度 %.2f mM；拓扑计数已改为 %d"
            % (copies, rec["box_edge_nm"], rec["effective_conc_mM"], copies))
        return out_gro

    def _patch_molecule_count(self, top, copies):
        with open(top, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        try:
            start = next(i for i, ln in enumerate(lines)
                         if ln.strip().lower().startswith("[ molecules ]"))
        except StopIteration:
            raise BuildError("topol.top 里找不到 [ molecules ] 段")
        changed = False
        for i in range(start + 1, len(lines)):
            ln = lines[i]
            if not ln.strip() or ln.lstrip().startswith(";"):
                continue
            m = re.match(r"^(\s*)(\S+)\s+(\d+)\s*$", ln)
            if not m:
                continue
            name = m.group(2)
            if name.startswith("Protein") or name.startswith("protein"):
                lines[i] = "%s%s     %d" % (m.group(1), name, copies)
                changed = True
                break
        if not changed:
            raise BuildError("topol.top 的 [ molecules ] 里找不到蛋白分子行，"
                             "无法把蛋白计数改成 %d" % copies)
        with open(top, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    # ---- 3~5. 加盒 / 溶剂化 / 加离子 ----
    def build_box(self, source_gro=None):
        b = self.e["box"]
        src = os.path.basename(source_gro) if source_gro else "pep.gro"
        water = self.e["forcefield"]["water"]
        cs = ("tip4p.gro" if water in ("tip4p", "tip4pew", "tip4p-d")
              else "spc216.gro")
        copies = max(1, int((self.e.get("system") or {}).get("copies", 1) or 1))
        if copies > 1:
            edge = float(getattr(self, "assembly", {}).get("box_edge_nm") or 0.0)
            if edge <= 0:
                raise BuildError("多拷贝体系没有装配盒子，无法加盒")
            log(f"[加盒] {b['type']} -> 多拷贝固定立方盒 {edge:.2f} nm（居中）")
            self.g.run(["editconf", "-f", src, "-o", "box.gro", "-c",
                        "-box", "%.4f" % edge, "%.4f" % edge, "%.4f" % edge],
                       self.sys)
        else:
            log(f"[加盒] {b['type']}，边界 {b['distance']} nm，"
                f"{'居中' if b['center'] else '不居中'}")
            self.g.run(["editconf", "-f", src, "-o", "box.gro",
                        "-c" if b["center"] else "-noc",
                        "-d", b["distance"], "-bt", b["type"]], self.sys)

        log("[溶剂化] 加水 (%s)" % cs)
        self.g.run(["solvate", "-cp", "box.gro", "-cs", cs,
                    "-o", "solv.gro", "-p", "topol.top"], self.sys)

        ion = self.e["ions"]
        src = "solv.gro"
        if ion["conc"] > 0 or ion["neutralize"]:
            log(f"[加离子] {ion['pname']}{ion['nname']} "
                f"{ion['conc']} mol/L，中和={ion['neutralize']}")
            self.g.run(["grompp", "-f", os.path.join(self.mdp, "em.mdp"),
                        "-c", "solv.gro", "-p", "topol.top", "-o", "ions.tpr",
                        "-maxwarn", "2"], self.sys, allow_fail=True, quiet=True)
            args = ["genion", "-s", "ions.tpr", "-o", "ionized.gro",
                    "-p", "topol.top", "-pname", ion["pname"], "-nname", ion["nname"]]
            if ion["neutralize"]:
                args.append("-neutral")
            if ion["conc"] > 0:
                args += ["-conc", ion["conc"]]
            self.g.run(args, self.sys, stdin="SOL\n")
            src = "ionized.gro"
        else:
            shutil.copy(os.path.join(self.sys, "solv.gro"),
                        os.path.join(self.sys, "ionized.gro"))
            log("[加离子] 跳过（浓度 0 且不中和）")

        # 核对体系里实际有几个离子。mdconfig 是按"预期有没有离子"来写 mdp 控温组的
        # （有离子 -> Water_and_ions，纯水 -> Water），这两者必须一致，否则 grompp
        # 会在跑到一半时报 "Group ... was not found"，白等一场。
        self.ion_count = _count_ions(os.path.join(self.sys, "topol.top"),
                                     ion["pname"], ion["nname"])
        expect_ions = (ion["conc"] > 0.0 or
                       (ion["neutralize"] and
                        int(self.e["seq"].get("net_charge", 0) or 0) != 0))
        log(f"[核对] 体系实际离子数 = {self.ion_count}；"
            f"按参数预期{'有' if expect_ions else '无'}离子")
        if expect_ions != (self.ion_count > 0):
            log("【警告】预期与实际不一致！mdp 里的控温组会与实际存在的组名对不上，"
                "grompp 将报错 'Group ... was not found'。"
                "请检查「盐浓度 / 中和体系电荷」后重建体系。")

        # 体系参数一变（盒子/离子/力场…），之前跑出来的能量最小化与预平衡产物
        # 全部作废——它们是用旧体系算的。
        # 只删 em.* 而把 nvt/npt 留下，会让「平衡质量检查」读到旧体系的能量文件，
        # 得出一个"看着正常、其实对不上当前体系"的结论。
        for pat in ("em.*", "em_*", "nvt.*", "nvt_*", "npt.*", "npt_*",
                    "ions.*", "mdout.mdp", "#*.gro.*#", "#*.tpr.*#", "#*.top.*#"):
            for p in glob.glob(os.path.join(self.sys, pat)):
                try:
                    os.remove(p)
                    log(f"[清理] 旧体系的产物已删除：{os.path.basename(p)}")
                except OSError:
                    pass
        return src

    # ---- 6. 能量最小化 ----
    def run_em(self):
        e = self.e["em"]
        log(f"[EM] {e['integrator']}，emtol={e['emtol']}，emstep={e['emstep']}，"
            f"nsteps={e['nsteps']}")
        self.g.run(["grompp", "-f", os.path.join(self.mdp, "em.mdp"),
                    "-c", "ionized.gro", "-p", "topol.top", "-o", "em.tpr",
                    "-maxwarn", "2"], self.sys)
        em_args = ["mdrun", "-deffnm", "em"]
        if not self.g.is_mpi:
            em_args += ["-ntmpi", "1"]
        em_args += ["-ntomp", self.g.nt, "-cpt", "5"]
        self.g.run(em_args, self.sys)
        if not os.path.exists(os.path.join(self.sys, "em.gro")):
            raise BuildError("能量最小化没有产出 em.gro")
        log("[EM] 完成 -> 03_system/em.gro")

    # ---- 6.5 分析用蛋白参考结构 + 体系元数据 ----
    def write_protein_ref(self):
        """从 em.tpr/em.gro 抽出纯蛋白 PDB，供逐链分析使用（带链 ID）。"""
        out = os.path.join(self.sys, "protein_ref.pdb")
        try:
            self.g.run(["trjconv", "-s", "em.tpr", "-f", "em.gro",
                        "-o", "protein_ref.pdb"], self.sys,
                       stdin="1\n1\n", allow_fail=True, quiet=True)
        except Exception as ex:
            log("[警告] 生成 protein_ref.pdb 失败：%s" % ex)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            log("[分析参考] 已生成 03_system/protein_ref.pdb")
        else:
            log("[警告] 未能生成 protein_ref.pdb；多拷贝分析会退回单体拓扑，"
                "可能出现原子数不匹配")

    def write_system_meta(self):
        """记录多拷贝体系的关键事实：盒子、等效浓度、每链原子/残基数。"""
        copies = max(1, int((self.e.get("system") or {}).get("copies", 1) or 1))
        box_nm = [0.0, 0.0, 0.0]
        try:
            with open(os.path.join(self.sys, "em.gro"), encoding="utf-8") as f:
                last = f.read().splitlines()[-1].split()
            box_nm = [float(x) for x in last[:3]]
        except Exception:
            pass
        volume = box_nm[0] * box_nm[1] * box_nm[2]
        eff = (1660.539 * copies / volume) if volume > 0 else 0.0
        atoms_per_copy = 0
        try:
            with open(os.path.join(self.sys, "pep.gro"), encoding="utf-8") as f:
                atoms_per_copy = int(f.read().splitlines()[1].strip())
        except Exception:
            pass
        asm = getattr(self, "assembly", {}) or {}
        meta = {
            "schema_version": 1,
            "copies": copies,
            "arrangement": asm.get("arrangement", "random"),
            "assembly_seed": asm.get("seed", None),
            "atoms_per_copy": atoms_per_copy,
            "residues_per_copy": asm.get("residues_per_copy", None),
            "box_nm": [round(v, 4) for v in box_nm],
            "box_volume_nm3": round(volume, 2),
            "effective_conc_mM": round(eff, 4),
            "target_conc_mM": asm.get("target_conc_mM", 0.0),
            "min_observed_sep_nm": asm.get("min_observed_sep_nm"),
            "actual_sheet_spacing_nm": asm.get("actual_sheet_spacing_nm"),
            "assembly_json": ("02_structure/complex.json" if copies > 1 else ""),
        }
        with open(os.path.join(self.sys, "system_meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        if copies > 1:
            log("[体系] %d 条链，盒子 %.2f×%.2f×%.2f nm，等效浓度 %.2f mM"
                % (copies, box_nm[0], box_nm[1], box_nm[2], eff))

    # ---- 总入口 ----
    def build(self, only_structure=False):
        t0 = time.time()
        info_path = os.path.join(self.sys, ".build_info.json")
        try:
            with open(info_path, encoding="utf-8") as f:
                old_info = json.load(f) or {}
        except Exception:
            old_info = {}
        need_sys = self.force or _read(os.path.join(self.sys, ".system_sig")) != system_signature(self.e, self.sig_style)
        need_em = self.force or _read(os.path.join(self.sys, ".em_sig")) != em_signature(self.e)

        if only_structure:
            self.build_structure()
            return 0

        if not need_sys and not need_em:
            log("[跳过] 体系与 EM 参数都没变（指纹一致），03_system 可直接使用")
            return 0

        did_sys = bool(need_sys)
        em_seconds = None
        if need_sys:
            if _read(os.path.join(self.sys, ".system_sig")) is not None:
                self.archive_old_runs("体系参数（序列/力场/盒子/离子）发生变化")
            pdb = self.build_structure()
            self.make_topology(pdb)
            complex_gro = self.apply_copies()
            self.build_box(complex_gro)
            _write(os.path.join(self.sys, ".system_sig"), system_signature(self.e, self.sig_style))
            # 体系变了，EM 必然要重做
            _write(os.path.join(self.sys, ".em_sig"), "")
            need_em = True
        else:
            log("[跳过] 体系未变，只重跑能量最小化")

        if need_em:
            t_em = time.time()
            self.run_em()
            em_seconds = time.time() - t_em
            _write(os.path.join(self.sys, ".em_sig"), em_signature(self.e))
            self.write_protein_ref()
            self.write_system_meta()

        sys_meta = {}
        try:
            with open(os.path.join(self.sys, "system_meta.json"),
                      encoding="utf-8") as f:
                sys_meta = json.load(f)
        except Exception:
            pass
        info = {"system_sig": system_signature(self.e, self.sig_style), "em_sig": em_signature(self.e),
                "signature_style": self.sig_style,
                "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "seq": self.e["seq"]["sequence"], "first_resid": self.e["seq"]["first_resid"],
                "ff": self.e["forcefield"]["ff"], "water": self.e["forcefield"]["water"],
                "termini": self.e["forcefield"]["termini"], "ignh": self.e["forcefield"]["ignh"],
                "box": self.e["box"], "ions": self.e["ions"], "em": self.e["em"],
                "system": sys_meta,
                "ion_count": getattr(self, "ion_count", None)}
        if did_sys:
            info["build_s"] = round(time.time() - t0, 1)
        elif old_info.get("build_s"):
            info["build_s"] = old_info["build_s"]
        if em_seconds is not None:
            info["em_s"] = round(em_seconds, 1)
        elif old_info.get("em_s"):
            info["em_s"] = old_info["em_s"]
        _write(info_path,
               json.dumps(info, ensure_ascii=False, indent=2))
        log("[完成] 体系已就绪：03_system/em.gro")
        return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--force", action="store_true", help="忽略指纹，强制重建")
    ap.add_argument("--only-structure", action="store_true", help="只建模")
    a = ap.parse_args()

    if to_engine is None:
        sys.exit("无法导入 gui.config_io，请确认 08_gui/gui/ 完整")
    import yaml
    with open(a.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    eng = to_engine(cfg)
    eng["project"]["workdir"] = os.path.realpath(a.root)

    if not eng["seq"]["sequence"]:
        sys.exit("[build_system] config.yaml 里 seq.sequence 为空，无法建模")
    try:
        return Builder(a.root, eng, force=a.force).build(only_structure=a.only_structure)
    except BuildError as ex:
        print("\n[错误] " + str(ex), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
