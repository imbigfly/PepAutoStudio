# -*- coding: utf-8 -*-
"""科学记录的数据模型（与具体界面/文件格式解耦）。

这些 dataclass 只负责“把一条科学事实写全”，不做推断：
  * 结构从哪里来、序列是否真的匹配、pLDDT 是多少；
  * CD 实验用了什么拟合口径，不能和 DSSP 百分比直接相减；
  * 一次运行实际跑了多久、几条重复、用了哪个 git commit；
  * 力扫描里每个事件的起止时间以及是否删失。

返回统一用 ``to_dict()``，便于直接写入 JSON 和 Markdown 报告。
"""
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class StructureSourceRecord:
    """初始结构的可追溯记录。"""
    source_type: str                         # extended / alphafold / upload
    source_path: str
    output_path: str
    sha256: str
    sequence: str
    first_resid: int
    chain: str = "A"
    n_residues: int = 0
    role: str = "production"                 # production / diagnostic
    plddt_mean: Optional[float] = None
    plddt_min: Optional[float] = None
    plddt_max: Optional[float] = None
    plddt_source: str = "unknown"
    missing_residues: List[int] = field(default_factory=list)
    coordinate_remap: str = ""
    protonation: str = ""
    termini: str = ""
    initial_dssp: Dict[str, float] = field(default_factory=dict)
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ExperimentCDRecord:
    """CD 实验数据的口径记录。

    这里保存用户给出的拟合结果，不自行做 CD 反卷积；没有给出的字段保留为空。
    """
    spectrum_path: str = ""
    spectrum_sha256: str = ""
    n_points: int = 0
    wavelength_min_nm: Optional[float] = None
    wavelength_max_nm: Optional[float] = None
    signal_min: Optional[float] = None
    signal_max: Optional[float] = None
    signal_unit: str = "unknown"
    concentration_mM: Optional[float] = None
    buffer: str = ""
    temperature_K: Optional[float] = None
    pathlength_mm: Optional[float] = None
    aggregation: str = "unknown"
    fit_method: str = ""
    reference_set: str = ""
    secondary_structure_pct: Dict[str, float] = field(default_factory=dict)
    beta_pct: Optional[float] = None
    beta_error_pct: Optional[float] = None
    missing_metadata: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RunManifestRecord:
    """批次清单的 schema 2 结构。"""
    schema_version: int = 2
    run_id: str = ""
    label: str = ""
    created_at: str = ""
    git_commit: str = ""
    git_dirty: bool = False
    python: str = ""
    gromacs: str = ""
    platform: str = ""
    host: str = ""
    structure: Dict[str, Any] = field(default_factory=dict)
    experiment_cd: Dict[str, Any] = field(default_factory=dict)
    artifacts: Dict[str, Any] = field(default_factory=dict)
    config_sha256: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ForceEvent:
    """一次可检验的力诱导构象事件。"""
    event_type: str
    start_ns: Optional[float]
    end_ns: Optional[float] = None
    duration_ns: Optional[float] = None
    sustained: bool = False
    censored: bool = False
    threshold: Optional[float] = None
    initial: Optional[float] = None
    unit: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ForceFit:
    """Bell / DHS 拟合结果；参数不确定度必须与点估计一起保存。"""
    model: str
    event_type: str
    go: bool
    reason: str
    n_force_levels: int = 0
    n_events: int = 0
    parameters: Dict[str, Optional[float]] = field(default_factory=dict)
    ci95: Dict[str, List[Optional[float]]] = field(default_factory=dict)
    fit_quality: Dict[str, Optional[float]] = field(default_factory=dict)
    extrapolation_range: Dict[str, float] = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def as_jsonable(value: Any) -> Any:
    """递归去掉 numpy 标量等不可直接 JSON 序列化的对象。"""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, dict):
        return {str(k): as_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [as_jsonable(v) for v in value]
    if hasattr(value, "item") and callable(value.item):
        try:
            return value.item()
        except Exception:
            pass
    return value
