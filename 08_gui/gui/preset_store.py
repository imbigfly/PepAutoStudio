# -*- coding: utf-8 -*-
"""预设存储层：内置模板（只读） + 用户完整快照（presets.yaml）。

设计要点
--------
* 内置预设仍由 schema.PRESETS 定义，保持原来的“只覆盖列出项”语义；
* 用户预设保存为完整快照，套用结果与保存时完全一致；
* 用户文件只存用户预设，升级不会覆盖内置定义；
* 写入采用“临时文件 + os.replace”，写前保留 presets.yaml.bak；
* 文件损坏时改名备份并回退内置预设，不静默覆盖原文件。
"""
from __future__ import annotations

import copy
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

import yaml

from . import schema
from . import runtime

CURRENT_VERSION = 1
BAD_NAME_CHARS = set('\\/:*?"<>|\r\n\t')
_TOP_KEYS = {
    "name", "description", "mode", "created_at", "updated_at",
    "schema_version", "params", "pressure_conditions", "dist_pairs",
}
_DERIVED_KEYS = {"project.workdir", "seq.net_charge",
                 # 执行环境是"这台机器怎么跑"，不是科学参数：
                 # 预设跨机器复用时不能把 WSL 发行版/环境路径带过去。
                 "runtime.exec_env", "runtime.wsl_distro",
                 "runtime.wsl_env_root", "runtime.wsl_env_prefix",
                 "runtime.wsl_gmx_path", "runtime.wsl_python",
                 "runtime.wsl_micromamba", "runtime.wsl_mamba_root"}


class PresetError(ValueError):
    """预设操作失败（可直接展示给用户）。"""


@dataclass
class Preset:
    name: str
    description: str = ""
    builtin: bool = False
    mode: str = "snapshot"                  # overlay / snapshot
    overrides: Dict[str, Any] = field(default_factory=dict)
    params: Dict[str, Any] = field(default_factory=dict)
    pressure_conditions: Optional[List[dict]] = None
    dist_pairs: Optional[List[dict]] = None
    created_at: str = ""
    updated_at: str = ""
    schema_version: int = CURRENT_VERSION
    extra: Dict[str, Any] = field(default_factory=dict)
    top_extra: Dict[str, Any] = field(default_factory=dict)
    missing_fields: int = 0
    warnings: List[str] = field(default_factory=list)
    readonly_reason: str = ""

    @property
    def is_overlay(self) -> bool:
        return self.mode == "overlay"

    @property
    def mode_label(self) -> str:
        return "内置模板（只覆盖列出项）" if self.is_overlay else "完整快照（全部参数固定）"

    def to_yaml_dict(self) -> dict:
        """用户快照的落盘格式（不写内置标记，也不写派生字段）。"""
        params = copy.deepcopy(self.params)
        params.update(copy.deepcopy(self.extra))
        for key in _DERIVED_KEYS:
            params.pop(key, None)
        out = copy.deepcopy(self.top_extra)
        out.update({
            "name": self.name,
            "description": self.description,
            "mode": "snapshot",
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "schema_version": CURRENT_VERSION,
            "params": params,
            "pressure_conditions": copy.deepcopy(
                self.pressure_conditions or schema.DEFAULT_PRESSURE_ROWS),
            "dist_pairs": copy.deepcopy(self.dist_pairs or schema.DEFAULT_DIST_ROWS),
        })
        return out


# ------------------------------------------------------------------ 路径与缓存
_STORE_PATH: Optional[str] = None
_CACHE: Dict[str, Any] = {
    "path": None,
    "mtime": None,
    "presets": [],
    "raw_invalid": [],
    "warnings": [],
    "unsupported": False,
}


def default_store_path() -> str:
    return runtime.presets_path()


def set_store_path(path: Optional[str]):
    """测试或迁移时指定预设文件；传 None 恢复默认位置。"""
    global _STORE_PATH
    _STORE_PATH = os.path.abspath(path) if path else None
    reset_cache()


def store_path() -> str:
    return _STORE_PATH or default_store_path()


def reset_cache():
    _CACHE.update({
        "path": None, "mtime": None, "presets": [], "raw_invalid": [],
        "warnings": [], "unsupported": False,
    })


def last_warnings() -> List[str]:
    return list(_CACHE.get("warnings") or [])


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clean_name(name: Any) -> str:
    text = str(name or "").strip()
    if not text:
        raise PresetError("预设名称不能为空。")
    if len(text) > 40:
        raise PresetError("预设名称最多 40 个字。")
    bad = sorted(set(text) & BAD_NAME_CHARS)
    if bad:
        raise PresetError("预设名称不能包含这些字符：" + " ".join(bad))
    return text


def validate_name(name: Any) -> str:
    """校验并返回去除首尾空白后的预设名称。"""
    return _clean_name(name)


def _builtin_names() -> set:
    return set(schema.PRESETS.keys())


def unique_name(base: str, taken: Optional[set] = None) -> str:
    """在已有名称后追加 2、3…，返回一个不重名的新名称。"""
    base = _clean_name(base)
    taken = set(taken or set())
    if base not in taken:
        return base
    for i in range(2, 1000):
        candidate = f"{base} {i}"
        if candidate not in taken:
            return candidate
    raise PresetError("同名预设太多，请换一个名称。")


# ------------------------------------------------------------------ 内置/解析
def _builtin_presets() -> List[Preset]:
    out = []
    for name, data in schema.PRESETS.items():
        out.append(Preset(
            name=name,
            description=str(data.get("desc") or ""),
            builtin=True,
            mode="overlay",
            overrides=copy.deepcopy(data.get("overrides") or {}),
            pressure_conditions=(
                copy.deepcopy(data.get("pressure_rows"))
                if data.get("pressure_rows") is not None else None),
            dist_pairs=(
                copy.deepcopy(data.get("dist_rows"))
                if data.get("dist_rows") is not None else None),
            schema_version=CURRENT_VERSION,
        ))
    return out


def _snapshot_from_cfg(name: str, description: str, cfg: dict,
                       created_at: str = "", updated_at: str = "") -> Preset:
    known = {f.key for f in schema.all_fields()}
    params = {}
    for f in schema.all_fields():
        if f.key in _DERIVED_KEYS:
            continue
        params[f.key] = copy.deepcopy(cfg.get(f.key, f.default))
    extra = {k: copy.deepcopy(v) for k, v in (cfg or {}).items()
             if k not in known and k not in ("pressure_conditions", "dist_pairs")}
    now = _now()
    return Preset(
        name=_clean_name(name),
        description=str(description or ""),
        builtin=False,
        mode="snapshot",
        params=params,
        extra=extra,
        pressure_conditions=copy.deepcopy(
            (cfg or {}).get("pressure_conditions") or schema.DEFAULT_PRESSURE_ROWS),
        dist_pairs=copy.deepcopy(
            (cfg or {}).get("dist_pairs") or schema.DEFAULT_DIST_ROWS),
        created_at=created_at or now,
        updated_at=updated_at or now,
        schema_version=CURRENT_VERSION,
    )


def _preset_from_entry(entry: dict) -> Preset:
    if not isinstance(entry, dict):
        raise PresetError("预设条目不是字典。")
    name = _clean_name(entry.get("name"))
    mode = str(entry.get("mode") or "snapshot").strip().lower()
    if mode != "snapshot":
        raise PresetError(f"「{name}」不是完整快照格式（mode={mode}）；"
                          "请在界面里重新保存一次。")
    raw_params = entry.get("params")
    if not isinstance(raw_params, dict):
        raise PresetError(f"「{name}」缺少 params。")

    known = {f.key for f in schema.all_fields()}
    params = {}
    missing = 0
    for f in schema.all_fields():
        if f.key in _DERIVED_KEYS:
            continue
        if f.key in raw_params:
            params[f.key] = copy.deepcopy(raw_params[f.key])
        else:
            params[f.key] = copy.deepcopy(f.default)
            missing += 1
    extra = {k: copy.deepcopy(v) for k, v in raw_params.items() if k not in known}
    top_extra = {k: copy.deepcopy(v) for k, v in entry.items() if k not in _TOP_KEYS}

    conditions = entry.get("pressure_conditions")
    if conditions is None:
        conditions = copy.deepcopy(schema.DEFAULT_PRESSURE_ROWS)
    if not isinstance(conditions, list):
        raise PresetError(f"「{name}」的 pressure_conditions 不是列表。")
    dist = entry.get("dist_pairs")
    if dist is None:
        dist = copy.deepcopy(schema.DEFAULT_DIST_ROWS)
    if not isinstance(dist, list):
        raise PresetError(f"「{name}」的 dist_pairs 不是列表。")

    warnings = []
    if missing:
        warnings.append(f"缺失 {missing} 项参数，已按当前版本默认值补齐。")
    return Preset(
        name=name,
        description=str(entry.get("description") or ""),
        builtin=False,
        mode="snapshot",
        params=params,
        extra=extra,
        top_extra=top_extra,
        pressure_conditions=copy.deepcopy(conditions),
        dist_pairs=copy.deepcopy(dist),
        created_at=str(entry.get("created_at") or _now()),
        updated_at=str(entry.get("updated_at") or entry.get("created_at") or _now()),
        schema_version=int(entry.get("schema_version") or CURRENT_VERSION),
        missing_fields=missing,
        warnings=warnings,
    )


# ------------------------------------------------------------------ 读写
def _backup_bad(path: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bad = f"{path}.bad-{stamp}"
    try:
        os.replace(path, bad)
    except OSError:
        try:
            shutil.copy2(path, bad)
        except OSError:
            pass
    return bad


def _load_user_presets() -> List[Preset]:
    path = store_path()
    if not os.path.exists(path):
        _CACHE.update({"path": path, "mtime": None, "presets": [],
                       "raw_invalid": [], "warnings": [], "unsupported": False})
        return []
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        mtime = None
    if (_CACHE.get("path") == path and _CACHE.get("mtime") == mtime
            and not _CACHE.get("warnings")):
        return list(_CACHE.get("presets") or [])

    warnings = []
    raw_invalid = []
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except Exception as e:
        bad = _backup_bad(path)
        warnings.append(f"预设文件无法读取，已备份为 {bad}：{e}")
        _CACHE.update({"path": path, "mtime": None, "presets": [],
                       "raw_invalid": [], "warnings": warnings,
                       "unsupported": False})
        return []

    if not isinstance(data, dict):
        bad = _backup_bad(path)
        warnings.append(f"预设文件格式不对，已备份为 {bad}。")
        _CACHE.update({"path": path, "mtime": None, "presets": [],
                       "raw_invalid": [], "warnings": warnings,
                       "unsupported": False})
        return []

    try:
        version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    if version > CURRENT_VERSION:
        warnings.append(
            f"预设文件版本 {version} 高于当前程序支持的 {CURRENT_VERSION}；"
            "为避免损坏，本次不读取、不写入用户预设。请升级程序后再操作。")
        _CACHE.update({"path": path, "mtime": mtime, "presets": [],
                       "raw_invalid": [], "warnings": warnings,
                       "unsupported": True})
        return []

    entries = data.get("presets") or []
    if not isinstance(entries, list):
        bad = _backup_bad(path)
        warnings.append(f"预设列表格式不对，已备份为 {bad}。")
        _CACHE.update({"path": path, "mtime": None, "presets": [],
                       "raw_invalid": [], "warnings": warnings,
                       "unsupported": False})
        return []

    out = []
    seen = set(_builtin_names())
    for idx, entry in enumerate(entries, start=1):
        try:
            p = _preset_from_entry(entry)
        except Exception as e:
            warnings.append(f"第 {idx} 个预设无法识别，已原样保留：{e}")
            raw_invalid.append(copy.deepcopy(entry))
            continue
        if p.name in seen:
            warnings.append(f"第 {idx} 个预设「{p.name}」重名，已原样保留、本次跳过。")
            raw_invalid.append(copy.deepcopy(entry))
            continue
        seen.add(p.name)
        out.append(p)

    _CACHE.update({"path": path, "mtime": mtime, "presets": out,
                   "raw_invalid": raw_invalid, "warnings": warnings,
                   "unsupported": False})
    return list(out)


def _atomic_write(path: str, data: dict, backup: bool = False):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    if backup and os.path.exists(path):
        try:
            shutil.copy2(path, path + ".bak")
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(prefix=".itim2-presets-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _save_user_presets(presets: List[Preset], raw_invalid: Optional[List[dict]] = None):
    if _CACHE.get("unsupported"):
        raise PresetError("预设文件由更高版本创建，当前程序不能写入。请先升级程序。")
    raw = _CACHE.get("raw_invalid") or [] if raw_invalid is None else raw_invalid
    data = {
        "version": CURRENT_VERSION,
        "presets": [p.to_yaml_dict() for p in presets] + copy.deepcopy(raw),
    }
    _atomic_write(store_path(), data, backup=True)
    reset_cache()


# ------------------------------------------------------------------ 查询
def list_presets() -> List[Preset]:
    return _builtin_presets() + _load_user_presets()


def get(name: str) -> Optional[Preset]:
    text = str(name or "").strip()
    for p in list_presets():
        if p.name == text:
            return p
    return None


def all_names() -> List[str]:
    return [p.name for p in list_presets()]


def is_builtin(name: str) -> bool:
    return str(name or "").strip() in _builtin_names()


def resolve(preset: Preset, current_cfg: Optional[dict]) -> dict:
    current = copy.deepcopy(current_cfg or {})
    if preset.is_overlay:
        cfg = copy.deepcopy(current)
        cfg.update(copy.deepcopy(preset.overrides or {}))
        if preset.pressure_conditions is not None:
            cfg["pressure_conditions"] = copy.deepcopy(preset.pressure_conditions)
        if preset.dist_pairs is not None:
            cfg["dist_pairs"] = copy.deepcopy(preset.dist_pairs)
    else:
        cfg = copy.deepcopy(schema.default_config())
        cfg.update(copy.deepcopy(preset.params or {}))
        cfg.update(copy.deepcopy(preset.extra or {}))
        cfg["pressure_conditions"] = copy.deepcopy(
            preset.pressure_conditions or schema.DEFAULT_PRESSURE_ROWS)
        cfg["dist_pairs"] = copy.deepcopy(
            preset.dist_pairs or schema.DEFAULT_DIST_ROWS)

    for f in schema.all_fields():
        cfg.setdefault(f.key, copy.deepcopy(f.default))
    root = str(current.get("project.workdir") or "").strip()
    if not root:
        root = runtime.project_root()
    cfg["project.workdir"] = root
    try:
        from . import config_io
        cfg["seq.net_charge"] = config_io.net_charge(
            cfg.get("seq.sequence"),
            config_io.TERMINI_MAP.get(cfg.get("ff.termini"), "charged"))
    except Exception:
        pass
    return cfg


# ------------------------------------------------------------------ 用户操作
def _users() -> List[Preset]:
    return _load_user_presets()


def save_from_config(name: str, description: str, cfg: dict,
                     overwrite: bool = False) -> Preset:
    name = _clean_name(name)
    users = _users()
    if name in _builtin_names():
        raise PresetError(f"「{name}」是内置预设名称，请换一个名称。")
    existing = next((p for p in users if p.name == name), None)
    if existing and not overwrite:
        raise PresetError(f"已经有一个名为「{name}」的预设。")
    created = existing.created_at if existing else ""
    p = _snapshot_from_cfg(name, description, cfg, created_at=created)
    if existing:
        users = [p if x.name == name else x for x in users]
    else:
        users.append(p)
    _save_user_presets(users)
    return p


def update(name: str, cfg: dict, description: Optional[str] = None) -> Preset:
    if is_builtin(name):
        raise PresetError("内置预设不能直接修改；请先复制为「我的预设」。")
    users = _users()
    old = next((p for p in users if p.name == name), None)
    if old is None:
        raise PresetError(f"找不到预设「{name}」。")
    p = _snapshot_from_cfg(name, old.description if description is None else description,
                           cfg, created_at=old.created_at)
    users = [p if x.name == name else x for x in users]
    _save_user_presets(users)
    return p


def rename(old_name: str, new_name: str) -> Preset:
    if is_builtin(old_name):
        raise PresetError("内置预设不能改名。")
    users = _users()
    old = next((p for p in users if p.name == old_name), None)
    if old is None:
        raise PresetError(f"找不到预设「{old_name}」。")
    new_name = _clean_name(new_name)
    taken = set(_builtin_names()) | {p.name for p in users if p.name != old_name}
    if new_name in taken:
        raise PresetError(f"已经有一个名为「{new_name}」的预设。")
    old.name = new_name
    old.updated_at = _now()
    _save_user_presets(users)
    return old


def duplicate(name: str, new_name: str,
              current_cfg: Optional[dict] = None) -> Preset:
    src = get(name)
    if src is None:
        raise PresetError(f"找不到预设「{name}」。")
    new_name = _clean_name(new_name)
    taken = set(all_names())
    if new_name in taken:
        raise PresetError(f"已经有一个名为「{new_name}」的预设。")
    if src.is_overlay:
        cfg = resolve(src, current_cfg)
    else:
        cfg = resolve(src, None)
    p = _snapshot_from_cfg(new_name, src.description, cfg)
    users = _users()
    users.append(p)
    _save_user_presets(users)
    return p


def delete(name: str):
    if is_builtin(name):
        raise PresetError("内置预设不能删除。")
    users = _users()
    left = [p for p in users if p.name != name]
    if len(left) == len(users):
        raise PresetError(f"找不到预设「{name}」。")
    _save_user_presets(left)


def put_preset(preset: Preset, overwrite: bool = False) -> Preset:
    if preset.builtin:
        raise PresetError("不能把内置预设写入用户预设文件。")
    if preset.mode != "snapshot":
        raise PresetError("用户预设必须是完整快照。")
    name = _clean_name(preset.name)
    if name in _builtin_names():
        raise PresetError(f"「{name}」是内置预设名称，请换一个名称。")
    users = _users()
    old = next((p for p in users if p.name == name), None)
    if old and not overwrite:
        raise PresetError(f"已经有一个名为「{name}」的预设。")
    now = _now()
    preset.name = name
    preset.created_at = old.created_at if old else (preset.created_at or now)
    preset.updated_at = now
    preset.schema_version = CURRENT_VERSION
    if old:
        users = [preset if p.name == name else p for p in users]
    else:
        users.append(preset)
    _save_user_presets(users)
    return preset


# ------------------------------------------------------------------ 导入导出
def read_yaml(path: str) -> List[Preset]:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if isinstance(data, dict) and "presets" not in data and "name" in data:
        data = {"version": CURRENT_VERSION, "presets": [data]}
    if not isinstance(data, dict):
        raise PresetError("文件不是有效的预设 YAML。")
    try:
        version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    if version > CURRENT_VERSION:
        raise PresetError(f"文件版本 {version} 高于当前支持版本 {CURRENT_VERSION}。")
    entries = data.get("presets") or []
    if not isinstance(entries, list):
        raise PresetError("文件里的 presets 不是列表。")
    out = []
    errors = []
    seen = set()
    for idx, entry in enumerate(entries, start=1):
        try:
            p = _preset_from_entry(entry)
        except Exception as e:
            errors.append(f"第 {idx} 项：{e}")
            continue
        if p.name in seen:
            errors.append(f"第 {idx} 项：名称「{p.name}」在文件内重复。")
            continue
        seen.add(p.name)
        out.append(p)
    if errors and not out:
        raise PresetError("预设文件里没有可导入的有效项：\n" + "\n".join(errors[:8]))
    return out


def export_yaml(names: Optional[List[str]], path: str,
                current_cfg: Optional[dict] = None):
    selected = list(names or [])
    if not selected:
        selected = all_names()
    items = []
    for name in selected:
        p = get(name)
        if p is None:
            continue
        if p.is_overlay:
            cfg = resolve(p, current_cfg)
            p = _snapshot_from_cfg(p.name, p.description, cfg,
                                   created_at=p.created_at, updated_at=p.updated_at)
        items.append(p.to_yaml_dict())
    if not items:
        raise PresetError("没有可导出的预设。")
    _atomic_write(path, {"version": CURRENT_VERSION, "presets": items}, backup=False)


def import_yaml(path: str, conflict: str = "rename",
                current_cfg: Optional[dict] = None) -> List[Preset]:
    """非交互导入；界面会优先使用 read_yaml + put_preset 做逐项冲突确认。"""
    items = read_yaml(path)
    imported = []
    for p in items:
        existing = get(p.name)
        if existing and conflict == "skip":
            continue
        if existing:
            if conflict == "overwrite" and not existing.builtin:
                imported.append(put_preset(p, overwrite=True))
            else:
                p.name = unique_name(p.name, set(all_names()))
                imported.append(put_preset(p, overwrite=False))
        else:
            imported.append(put_preset(p, overwrite=False))
    return imported
