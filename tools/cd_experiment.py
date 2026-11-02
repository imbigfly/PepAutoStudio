# -*- coding: utf-8 -*-
"""CD 实验数据导入与口径登记。

本模块不实现 CD 反卷积，也不会把 CD 拟合出的 β 百分比与 DSSP 百分比相减。
它做三件事：
  1. 读取用户提供的 CD 谱（波长 / 信号）并校验；
  2. 读取用户提供的拟合元数据（浓度、缓冲液、温度、光程、参考集、聚集状态）；
  3. 写出结构化 JSON，供报告做“区间/趋势对照”和口径说明。
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from typing import Dict, List, Optional, Tuple

import numpy as np

from scientific_models import ExperimentCDRecord


class CDDataError(RuntimeError):
    pass


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()
    except OSError:
        return ""


def resolve_path(root: str, path: str) -> str:
    p = os.path.expandvars(os.path.expanduser(str(path or "").strip()))
    if not p:
        return ""
    if not os.path.isabs(p):
        p = os.path.join(root, p)
    return os.path.realpath(p)


def _read_numeric_csv(path: str) -> Tuple[np.ndarray, np.ndarray, str, str]:
    """读 CD CSV；支持表头命名和两列无表头。返回波长、信号、列名、单位。"""
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = list(csv.reader(f))
    except OSError as ex:
        raise CDDataError("CD 谱读取失败：%s" % ex)
    rows = [r for r in rows if r and any(str(x).strip() for x in r)]
    if not rows:
        raise CDDataError("CD 谱为空")
    header = [str(x).strip() for x in rows[0]]
    numeric_header = sum(1 for x in header if _float(x) is not None)
    has_header = numeric_header < max(1, len(header))
    wl_name, sig_name, unit = "wavelength_nm", "signal", "unknown"
    data = rows[1:] if has_header else rows
    if has_header:
        lower = [h.lower() for h in header]
        iw = next((i for i, h in enumerate(lower) if "wavelength" in h or "波长" in h or h in ("nm", "wl")), None)
        isig = next((i for i, h in enumerate(lower) if "signal" in h or "ellipticity" in h or "信号" in h or h in ("mdeg", "cd")), None)
        if iw is None or isig is None:
            if len(header) >= 2:
                iw, isig = 0, 1
            else:
                raise CDDataError("CD 谱至少需要两列：波长、信号")
        wl_name, sig_name = header[iw], header[isig]
        joined = " ".join(header).lower()
        if "mdeg" in joined or "毫度" in joined:
            unit = "mdeg"
        elif "delta" in joined or "Δε" in joined or "epsilon" in joined:
            unit = "delta_epsilon"
    else:
        iw, isig = 0, 1
    wl, sig = [], []
    for r in data:
        if len(r) <= max(iw, isig):
            continue
        a, b = _float(r[iw]), _float(r[isig])
        if a is None or b is None:
            continue
        wl.append(a)
        sig.append(b)
    if len(wl) < 3:
        raise CDDataError("CD 谱有效数据点少于 3 个")
    x, y = np.asarray(wl, dtype=float), np.asarray(sig, dtype=float)
    order = np.argsort(x)
    return x[order], y[order], f"{wl_name} / {sig_name}", unit


def _float(x):
    try:
        v = float(str(x).strip())
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _read_metadata(path: str) -> Dict:
    if not path:
        return {}
    try:
        if path.lower().endswith((".json",)):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise CDDataError("CD 元数据 JSON 顶层必须是对象")
            return data
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            reader = csv.reader(f)
            out = {}
            for row in reader:
                if len(row) >= 2 and str(row[0]).strip():
                    out[str(row[0]).strip()] = str(row[1]).strip()
            return out
    except OSError as ex:
        raise CDDataError("CD 元数据读取失败：%s" % ex)
    except json.JSONDecodeError as ex:
        raise CDDataError("CD 元数据 JSON 格式错误：%s" % ex)


def _pick_float(meta: Dict, *keys):
    for k in keys:
        if k in meta and meta[k] not in (None, ""):
            v = _float(meta[k])
            if v is not None:
                return v
    return None


def _pick_str(meta: Dict, *keys):
    for k in keys:
        if k in meta and meta[k] not in (None, ""):
            return str(meta[k])
    return ""


def _ss_percent(meta: Dict) -> Dict[str, float]:
    raw = meta.get("secondary_structure_pct") or meta.get("secondary_structure") or {}
    out = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            f = _float(v)
            if f is not None:
                out[str(k)] = f
    for k in ("beta_sheet_pct", "beta_percent", "beta_pct"):
        f = _float(meta.get(k))
        if f is not None and "beta_sheet" not in out:
            out["beta_sheet"] = f
    if "beta_sheet" not in out:
        for k, v in out.items():
            if str(k).lower() in ("beta", "e", "β-折叠", "β折叠"):
                out["beta_sheet"] = v
                break
    return out


def import_cd(root: str, spectrum_path: str, metadata_path: str = "",
              notes: str = "") -> Dict:
    root = os.path.realpath(root)
    sp = resolve_path(root, spectrum_path)
    mp = resolve_path(root, metadata_path)
    if not sp or not os.path.exists(sp):
        raise CDDataError("CD 谱文件不存在：%r" % spectrum_path)
    if mp and not os.path.exists(mp):
        raise CDDataError("CD 元数据文件不存在：%r" % metadata_path)
    wl, sig, columns, inferred_unit = _read_numeric_csv(sp)
    meta = _read_metadata(mp) if mp else {}
    ss = _ss_percent(meta)
    rec = ExperimentCDRecord(
        spectrum_path=sp,
        spectrum_sha256=_sha256(sp),
        n_points=int(len(wl)),
        wavelength_min_nm=float(wl.min()),
        wavelength_max_nm=float(wl.max()),
        signal_min=float(sig.min()),
        signal_max=float(sig.max()),
        signal_unit=_pick_str(meta, "signal_unit", "unit") or inferred_unit,
        concentration_mM=_pick_float(meta, "concentration_mM", "concentration", "浓度_mM"),
        buffer=_pick_str(meta, "buffer", "缓冲液"),
        temperature_K=_pick_float(meta, "temperature_K", "temperature", "温度_K"),
        pathlength_mm=_pick_float(meta, "pathlength_mm", "pathlength", "光程_mm"),
        aggregation=_pick_str(meta, "aggregation", "aggregation_state", "聚集状态") or "unknown",
        fit_method=_pick_str(meta, "fit_method", "deconvolution_method", "拟合方法"),
        reference_set=_pick_str(meta, "reference_set", "reference_protein_set", "参考集"),
        secondary_structure_pct=ss,
        beta_pct=ss.get("beta_sheet"),
        beta_error_pct=_pick_float(meta, "beta_error_pct", "beta_sheet_error_pct",
                                   "beta_percent_error"),
        notes=notes or _pick_str(meta, "notes", "备注"),
    )
    required = {
        "浓度": rec.concentration_mM,
        "缓冲液": rec.buffer,
        "温度": rec.temperature_K,
        "光程": rec.pathlength_mm,
        "拟合方法": rec.fit_method,
        "参考集": rec.reference_set,
        "聚集状态": rec.aggregation if rec.aggregation != "unknown" else "",
    }
    rec.missing_metadata = [k for k, v in required.items() if v in (None, "")]
    if rec.signal_unit == "unknown":
        rec.warnings.append("未声明 CD 信号单位（mdeg / Δε），报告中只能做形状与峰位对照。")
    if rec.missing_metadata:
        rec.warnings.append("CD 元数据缺少：" + "、".join(rec.missing_metadata) +
                            "。缺失项不会用默认值代替。")
    if rec.aggregation.lower() in ("unknown", "未知", ""):
        rec.warnings.append("未确认样品是否聚集；CD 的 β 信号可能来自分子间折叠，不能直接归因于单肽。")
    rec_dict = rec.to_dict()
    rec_dict["columns"] = columns
    rec_dict["imported_at"] = __import__("time").strftime("%Y-%m-%d %H:%M:%S")
    rec_dict["method_note"] = (
        "本记录只保存用户给出的实验口径和拟合结果，不自行反卷积；"
        "CD 百分比与 DSSP 百分比是不同测量，不能相减。")
    return rec_dict


def write_record(root: str, record: Dict, out: str = "") -> str:
    data = os.path.join(root, "05_analysis", "data")
    os.makedirs(data, exist_ok=True)
    p = out or os.path.join(data, "cd_experiment.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return p


def collect_for_root(root: str, run_meta: Optional[Dict] = None) -> Optional[str]:
    """按 run_meta 里的 experiment_cd 配置导入并写出 JSON；未配置则返回 None。"""
    root = os.path.realpath(root)
    if run_meta is None:
        try:
            with open(os.path.join(root, "04_md", "run_meta.json"), encoding="utf-8") as f:
                run_meta = json.load(f)
        except Exception:
            run_meta = {}
    cfg = (run_meta or {}).get("experiment_cd") or {}
    if not cfg.get("enabled") or not cfg.get("spectrum_path"):
        return None
    rec = import_cd(root, cfg.get("spectrum_path"), cfg.get("metadata_path") or "",
                    cfg.get("notes") or "")
    return write_record(root, rec)


def template() -> Dict:
    return {
        "concentration_mM": 20.0,
        "buffer": "20 mM sodium phosphate, pH 7.4",
        "temperature_K": 298.15,
        "pathlength_mm": 0.1,
        "aggregation": "not_detected",
        "fit_method": "用户原报告的 CD 反卷积方法（请填写软件/版本/参数）",
        "reference_set": "请填写参考蛋白集",
        "signal_unit": "mdeg",
        "beta_sheet_pct": 16.7,
        "beta_error_pct": None,
        "secondary_structure_pct": {"helix": None, "beta_sheet": 16.7, "coil": None},
        "notes": "示例模板；未知项保留 null，不要用猜测值填充。",
    }


def main():
    ap = argparse.ArgumentParser(description="导入 CD 实验谱与口径元数据")
    ap.add_argument("--root", required=True)
    ap.add_argument("--spectrum", default="", help="CD CSV（两列：波长、信号）")
    ap.add_argument("--metadata", default="", help="JSON 或 key,value CSV")
    ap.add_argument("--out", default="")
    ap.add_argument("--notes", default="")
    ap.add_argument("--from-run-meta", action="store_true", help="读取 04_md/run_meta.json 的 experiment_cd")
    ap.add_argument("--write-template", default="", help="写出元数据模板 JSON 后退出")
    a = ap.parse_args()
    root = os.path.realpath(a.root)
    if a.write_template:
        os.makedirs(os.path.dirname(os.path.abspath(a.write_template)), exist_ok=True)
        with open(a.write_template, "w", encoding="utf-8") as f:
            json.dump(template(), f, ensure_ascii=False, indent=2)
        print(a.write_template)
        return 0
    try:
        if a.from_run_meta:
            p = collect_for_root(root)
            if not p:
                print("[cd_experiment] run_meta.json 未启用 CD 实验数据，跳过")
                return 0
        else:
            rec = import_cd(root, a.spectrum, a.metadata, a.notes)
            p = write_record(root, rec, a.out)
    except CDDataError as ex:
        print("[cd_experiment] %s" % ex, file=sys.stderr)
        return 2
    print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
