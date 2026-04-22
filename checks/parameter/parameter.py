#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数与不确定度核验模块 - 主入口文件

与原始 param_check.py 功能兼容，使用统一的 LangChain 架构
"""

import json
import re
import time
import hashlib
import math
import importlib
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

# 本地导入
from langchain_app.utils import get_app_config, AppConfig, coerce_app_config
from langchain_app.core import LLMClient, VerificationReport
from langchain_app.core.llm_client import describe_llm_exception
from . import parser_core as _parser_core_module
from . import parser_domain as _parser_domain_module
from . import retrieval as _retrieval_module
from . import semantic as _semantic_module
from . import rules as _rules_module
from . import planner as _planner_module
from . import selector as _selector_module
from . import validator as _validator_module
from . import reporter as _reporter_module
from .parser_core import (
    parse_value_with_unit,
    extract_basis_code,
    norm_code,
    parse_unicode_sci_number,
    _extract_value_token,
    _normalize_unit_text,
    _unit_multiplier_from_text,
    VALUE_TOKEN_PATTERN,
    SUPERSCRIPT_MAP,
    CANONICAL_UNIT_MAP,
    EXACT_UNIT_MULTIPLIERS,
    UNIT_MULTIPLIERS,
    ATOMIC_LENGTH_UNITS,
    PREFERRED_RANGE_VALUE_PATTERNS,
    RANGE_TOOL_VALUE_PATTERNS,
    RANGE_TOOL_VALUE_PATTERNS_SAFE,
)
from .parser_domain import (
    _parse_frequency_range,
    _parse_frequency_point_list,
)
from .retrieval import (
    search_calibration_data,
    select_best_kb_entries,
    filter_kb_entries,
    parse_kb_entry,
)
from .semantic import (
    infer_param_semantics,
    KbCapability,
    select_basis_with_audit,
    semantic_filter_basis_entries,
    _extract_frequency_hz_from_text,
)
from .planner import (
    build_candidate_summaries,
    build_raw_field_summary,
    live_mode_allows_takeover,
    model_dump_compat,
    planner_candidate_limit,
    planner_mode,
    PlannerRequestResult,
    request_planner_decision,
    should_trigger_planner,
    validate_planner_decision,
)
from .rules import FALLBACK_SCORE_RULES
from .rules import SEMANTIC_RULE_REGISTRY, SEMANTIC_TARGET_WHITELIST
from .validator import (
    extract_primary_unit_token,
    verify_range_logic,
    verify_error_logic,
    verify_uncertainty_logic,
)
from .reporter import (
    build_param_table,
    build_batch_summary_table,
    enforce_kb_missing_fail,
    enforce_uncertainty_by_tool,
    enforce_batch_summary_from_table,
    extract_param_names_from_table,
)


LAST_QUERY_ERROR: Optional[str] = None
logger = logging.getLogger(__name__)
_RUNTIME_BINDING_LOCK = Lock()
_RUNTIME_DEPENDENCY_MODULES = {
    "parser_core": _parser_core_module,
    "parser_domain": _parser_domain_module,
    "retrieval": _retrieval_module,
    "semantic": _semantic_module,
    "rules": _rules_module,
    "planner": _planner_module,
    "selector": _selector_module,
    "validator": _validator_module,
    "reporter": _reporter_module,
}
_RUNTIME_BINDING_SYMBOLS = {
    "parser_core": (
        "parse_value_with_unit",
        "extract_basis_code",
        "norm_code",
        "parse_unicode_sci_number",
        "_extract_value_token",
        "_normalize_unit_text",
        "_unit_multiplier_from_text",
        "VALUE_TOKEN_PATTERN",
        "SUPERSCRIPT_MAP",
        "CANONICAL_UNIT_MAP",
        "EXACT_UNIT_MULTIPLIERS",
        "UNIT_MULTIPLIERS",
        "ATOMIC_LENGTH_UNITS",
        "PREFERRED_RANGE_VALUE_PATTERNS",
        "RANGE_TOOL_VALUE_PATTERNS",
        "RANGE_TOOL_VALUE_PATTERNS_SAFE",
    ),
    "parser_domain": (
        "_parse_frequency_range",
        "_parse_frequency_point_list",
    ),
    "retrieval": (
        "search_calibration_data",
        "select_best_kb_entries",
        "filter_kb_entries",
        "parse_kb_entry",
    ),
    "semantic": (
        "infer_param_semantics",
        "KbCapability",
        "select_basis_with_audit",
        "semantic_filter_basis_entries",
        "_extract_frequency_hz_from_text",
    ),
    "rules": (
        "FALLBACK_SCORE_RULES",
        "SEMANTIC_RULE_REGISTRY",
        "SEMANTIC_TARGET_WHITELIST",
    ),
    "planner": (
        "build_candidate_summaries",
        "build_raw_field_summary",
        "live_mode_allows_takeover",
        "model_dump_compat",
        "planner_candidate_limit",
        "planner_mode",
        "request_planner_decision",
        "should_trigger_planner",
        "validate_planner_decision",
    ),
    "validator": (
        "verify_range_logic",
        "verify_error_logic",
        "verify_uncertainty_logic",
    ),
    "reporter": (
        "build_param_table",
        "build_batch_summary_table",
        "enforce_kb_missing_fail",
        "enforce_uncertainty_by_tool",
        "enforce_batch_summary_from_table",
        "extract_param_names_from_table",
    ),
}
_RUNTIME_RELOAD_ORDER = (
    "parser_core",
    "parser_domain",
    "rules",
    "planner",
    "selector",
    "semantic",
    "retrieval",
    "validator",
    "reporter",
)
_RUNTIME_SOURCE_SIGNATURE: Optional[Tuple[Tuple[str, int], ...]] = None
PARAM_RESULT_TABLE_HEADER = [
    "序号",
    "点位",
    "测量点",
    "测试条件",
    "KB编号",
    "KB条目",
    "证书匹配项",
    "范围",
    "证书误差",
    "允许误差",
    "证书U",
    "KB_U",
    "判定",
    "说明",
]

STANDARD_PARAMETER_PARSE_SOURCES = frozenset({"html_table", "html_table_inline"})


@dataclass
class ParamCheckRow:
    basis_code: str
    batch_label: str
    batch_index: int
    row_index: int
    cert_index: int
    param_name: str
    point_key: str
    match_value: str
    point_value: str
    status: str
    reason: str
    kb_code: str
    kb_item: str
    range_text: str
    cert_error: str
    limit_text: str
    cert_u: str
    kb_u: str
    raw_row: Dict[str, str]


@dataclass
class BatchExecutionResult:
    markdown: str
    rows: List[ParamCheckRow] = field(default_factory=list)
    planner_traces: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class PlannerExecutionResult:
    selection_result: Any
    selected_candidate: Optional[Any]
    selected_kb: Optional[KbCapability]
    selection_context: str
    note: str = ""
    trace: Optional[Dict[str, Any]] = None


def _runtime_dependency_paths() -> List[Path]:
    paths: List[Path] = [Path(__file__).resolve()]
    for module in _RUNTIME_DEPENDENCY_MODULES.values():
        file_path = getattr(module, "__file__", None)
        if not file_path:
            continue
        path = Path(file_path).resolve()
        if path not in paths:
            paths.append(path)
    return paths


def _runtime_source_signature() -> Tuple[Tuple[str, int], ...]:
    signature: List[Tuple[str, int]] = []
    for path in _runtime_dependency_paths():
        try:
            signature.append((str(path), path.stat().st_mtime_ns))
        except FileNotFoundError:
            continue
    return tuple(signature)


def _rebind_runtime_symbols() -> None:
    namespace = globals()
    for module_name, symbol_names in _RUNTIME_BINDING_SYMBOLS.items():
        module = _RUNTIME_DEPENDENCY_MODULES[module_name]
        for symbol_name in symbol_names:
            namespace[symbol_name] = getattr(module, symbol_name)


def _refresh_runtime_dependency_bindings(force: bool = False) -> None:
    """
    长驻进程里每次执行前刷新内部依赖绑定，避免出现
    parameter.py 已加载但 selector/validator 仍是旧版本的混合状态。
    """
    global _RUNTIME_SOURCE_SIGNATURE

    current_signature = _runtime_source_signature()
    if not force and current_signature == _RUNTIME_SOURCE_SIGNATURE:
        return

    with _RUNTIME_BINDING_LOCK:
        current_signature = _runtime_source_signature()
        if not force and current_signature == _RUNTIME_SOURCE_SIGNATURE:
            return

        for module_name in _RUNTIME_RELOAD_ORDER:
            module = _RUNTIME_DEPENDENCY_MODULES[module_name]
            _RUNTIME_DEPENDENCY_MODULES[module_name] = importlib.reload(module)

        _rebind_runtime_symbols()
        _RUNTIME_SOURCE_SIGNATURE = _runtime_source_signature()


def _coerce_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        text = value.strip()
        return text or default
    if isinstance(value, (int, float)):
        return str(value)
    return str(value)


def _escape_markdown_table_cell(value: Any) -> str:
    text = _coerce_text(value, "")
    if not text:
        return ""
    text = text.replace("\\", "\\\\")
    text = text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")
    text = text.replace("|", "\\|")
    return text
    if isinstance(value, list):
        parts = [_coerce_text(item) for item in value]
        joined = "; ".join(part for part in parts if part)
        return joined or default
    if isinstance(value, dict):
        for key in ("value", "text", "raw", "content", "data"):
            text = _coerce_text(value.get(key))
            if text:
                return text
        parts = []
        for key in ("type", "value"):
            item = value.get(key)
            if item not in (None, ""):
                parts.append(f"{key}={item}")
        return ", ".join(parts) if parts else default
    text = str(value).strip()
    return text or default


def _normalize_key_for_match(text: Any) -> str:
    return re.sub(r"\s+", "", _coerce_text(text).lower())


def _normalized_fields_for_llm(param: Dict[str, Any]) -> Dict[str, str]:
    normalized = {}
    for key, value in _get_normalized_mapping(param).items():
        text = _coerce_text(value)
        if text:
            normalized[key] = text

    extracted_fields = {
        "measure_value": _extract_param_measure_value(param),
        "reference_value": _extract_param_reference_value(param),
        "error_value": _extract_param_error_value(param),
        "point_value": _extract_param_point_value(param),
        "cert_u": _extract_param_cert_u(param),
    }
    for key, value in extracted_fields.items():
        text = _coerce_text(value)
        if text:
            normalized[key] = text
    return normalized


def _planner_raw_field_source(param: Dict[str, Any]) -> Dict[str, Any]:
    source = _get_detail_mapping(param)
    if source:
        return source
    if not isinstance(param, dict):
        return {}
    return {
        key: value
        for key, value in param.items()
        if not str(key).startswith("__") and not isinstance(value, (dict, list, tuple))
    }


def _planner_trace_output_path(json_file: str, cfg: AppConfig) -> Path:
    return cfg.final_reports_dir / "_planner_traces" / f"Report_{Path(json_file).stem}.json"


def _write_planner_trace_sidecar(
    *,
    json_file: str,
    cfg: AppConfig,
    traces: List[Dict[str, Any]],
) -> Optional[Path]:
    if not traces:
        return None

    output_path = _planner_trace_output_path(json_file, cfg)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "json_file": json_file,
        "planner_mode": planner_mode(cfg),
        "trace_count": len(traces),
        "traces": traces,
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


def _build_planner_trace_id(
    *,
    criterion: str,
    batch_index: int,
    cert_index: int,
    param_name: str,
) -> str:
    raw = "|".join(
        [
            _coerce_text(extract_basis_code(criterion) or criterion or "N/A"),
            str(batch_index),
            str(cert_index),
            _coerce_text(param_name) or "unknown",
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _merge_condition_text(existing: str, planner_condition_text: str) -> str:
    parts: List[str] = []
    seen = set()
    for raw in (existing, planner_condition_text):
        for piece in _coerce_text(raw).split(";"):
            text = _coerce_text(piece)
            if not text:
                continue
            norm = _normalize_key_for_match(text)
            if norm in seen:
                continue
            seen.add(norm)
            parts.append(text)
    return "; ".join(parts)


def _validate_planner_bound_value(target: str, value: str) -> bool:
    text = _coerce_text(value)
    if not text:
        return False
    if target in {"point_value", "condition_value", "signal_condition", "modulation_condition"}:
        return True
    if target == "frequency_condition":
        return _extract_frequency_hz_from_text(text) is not None
    parsed, _ = parse_value_with_unit(text, keep_sign=True)
    if parsed is not None:
        return True
    return _extract_frequency_hz_from_text(text) is not None


def _apply_planner_field_bindings(
    *,
    decision: Any,
    param: Dict[str, Any],
) -> Tuple[bool, str, Dict[str, str], str]:
    raw_source = _planner_raw_field_source(param)
    if not raw_source:
        return False, "planner raw field source unavailable", {}, ""

    bindings = model_dump_compat(decision).get("field_bindings") or {}
    if not bindings:
        return True, "planner field bindings empty", {}, ""

    bound_values: Dict[str, str] = {}
    condition_parts: List[str] = []
    for target, source_header in bindings.items():
        value = _coerce_text(raw_source.get(source_header))
        if not _validate_planner_bound_value(target, value):
            return False, f"planner field binding invalid: {target} <- {source_header}", {}, ""
        bound_values[target] = value
        if target == "condition_value":
            condition_parts.append(f"条件: {value}")
        elif target == "frequency_condition":
            condition_parts.append(f"频率: {value}")
        elif target == "offset_condition":
            condition_parts.append(f"偏置: {value}")
        elif target == "signal_condition":
            condition_parts.append(f"信号: {value}")
        elif target == "modulation_condition":
            condition_parts.append(f"调制: {value}")

    return True, "planner field bindings accepted", bound_values, "; ".join(condition_parts)


def _build_planner_selection_context(
    *,
    original_point_blob: str,
    point_value: str,
    measure_value: str,
    reference_value: str,
    error_value: str,
    planner_condition_text: str,
) -> str:
    return " ".join(
        part
        for part in [
            f"点位:{point_value}" if point_value and point_value != "N/A" else "",
            f"测量值:{measure_value}" if measure_value else "",
            f"标准值:{reference_value}" if reference_value else "",
            f"误差:{error_value}" if error_value else "",
            planner_condition_text,
            original_point_blob,
        ]
        if part
    ).strip()


def _is_db_resolution_text(text: str) -> bool:
    lowered = _coerce_text(text).lower()
    if not lowered or "dbm" in lowered:
        return False
    return "db" in lowered


def _is_plain_hz_error(text: str) -> bool:
    lowered = _coerce_text(text).lower()
    if not lowered or "hz" not in lowered:
        return False
    return not any(unit in lowered for unit in ("khz", "mhz", "ghz", "thz"))


def _planner_replay_subtype(
    *,
    param_name: str,
    semantic_target: str,
    measure_value: str,
    reference_value: str,
    error_value: str,
    point_value: str,
) -> str:
    lowered_name = _coerce_text(param_name).lower()
    if semantic_target == "frequency_accuracy":
        if (
            any(token in lowered_name for token in ("rf cw frequency", "载波频率", "carrier frequency"))
            and (_extract_frequency_hz_from_text(reference_value) is not None or _extract_frequency_hz_from_text(measure_value) is not None)
            and _is_plain_hz_error(error_value)
        ):
            return "carrier_frequency_error"
        if any(token in lowered_name for token in ("时基", "参考频率", "timebase", "reference frequency")):
            return "timebase_accuracy"
        if _coerce_text(reference_value).lower() == "10 mhz":
            return "timebase_accuracy"
        return ""
    if semantic_target == "power_accuracy":
        if any(token in lowered_name for token in ("resolution", "分辨力")) and any(
            _is_db_resolution_text(value)
            for value in (measure_value, reference_value, error_value, point_value)
        ):
            return "power_resolution"
        if any(token in lowered_name for token in ("偏差", "error", "deviation")):
            return "power_error"
        if any("dbm" in _coerce_text(value).lower() for value in (measure_value, reference_value, point_value)):
            return "power_range"
        return ""
    return ""


def _planner_candidate_subtype(candidate: Any, semantic_target: str) -> str:
    measured = _coerce_text(getattr(candidate, "measured", ""))
    source = getattr(candidate, "source", {}) or {}
    text = " ".join(
        part
        for part in (
            measured,
            _coerce_text(source.get("measure_range_text")),
            _coerce_text(source.get("raw")),
            _coerce_text(source.get("raw_block")),
        )
        if part
    ).lower()
    if semantic_target == "frequency_accuracy":
        if any(token in text for token in ("载波频率偏差", "carrier frequency", "载波")):
            return "carrier_frequency_error"
        if any(token in text for token in ("时基准确度", "timebase", "10mhz", "10 mhz")):
            return "timebase_accuracy"
        return ""
    if semantic_target == "power_accuracy":
        if any(token in text for token in ("功率分辨力", "power resolution", "分辨力")):
            return "power_resolution"
        if any(token in text for token in ("功率偏差", "power deviation", "偏差")):
            return "power_error"
        if any(token in text for token in ("功率范围", "power range", "电平", "dBm".lower())):
            return "power_range"
        return ""
    return ""


def _planner_same_basis_candidate_pool(
    *,
    kb_items: List[Dict[str, Any]],
    criterion: str,
) -> List[Tuple[Any, Dict[str, Any]]]:
    from .selector import normalize_kb_candidate

    basis_code_norm = norm_code(extract_basis_code(criterion) or criterion or "")
    pool: List[Tuple[Any, Dict[str, Any]]] = []
    for entry in kb_items:
        candidate = normalize_kb_candidate(entry)
        if basis_code_norm and norm_code(getattr(candidate, "basis_code", "")) != basis_code_norm:
            continue
        pool.append((candidate, entry))
    return pool


def _planner_prior_entries(
    *,
    same_basis_pool: List[Tuple[Any, Dict[str, Any]]],
    candidate_ids: List[str],
    semantic_target: str,
    replay_subtype: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    ordered_ids = [_coerce_text(candidate_id) for candidate_id in candidate_ids if _coerce_text(candidate_id)]
    candidate_map = {candidate.candidate_id: (candidate, entry) for candidate, entry in same_basis_pool}
    matched_pairs: List[Tuple[Any, Dict[str, Any]]] = [
        candidate_map[candidate_id] for candidate_id in ordered_ids if candidate_id in candidate_map
    ]
    matched_ids = [candidate.candidate_id for candidate, _ in matched_pairs]
    subtype_matched_pairs: List[Tuple[Any, Dict[str, Any]]] = []
    if replay_subtype:
        subtype_matched_pairs = [
            (candidate, entry)
            for candidate, entry in matched_pairs
            if _planner_candidate_subtype(candidate, semantic_target) == replay_subtype
        ]
    active_pairs = subtype_matched_pairs or matched_pairs
    metadata = {
        "requested_candidate_ids": ordered_ids,
        "matched_candidate_ids": matched_ids,
        "active_candidate_ids": [candidate.candidate_id for candidate, _ in active_pairs],
        "replay_subtype": replay_subtype,
        "subtype_filtered": bool(replay_subtype and subtype_matched_pairs),
    }
    return [entry for _, entry in active_pairs], metadata


def _planner_replay_result_summary(selection_result: Any) -> Dict[str, Any]:
    if selection_result is None:
        return {
            "selected_candidate_id": "",
            "rationale": "",
            "semantic_target": "",
            "ranked_candidate_ids": [],
        }
    return {
        "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
        "rationale": _coerce_text(getattr(selection_result.audit, "rationale", "")),
        "semantic_target": _coerce_text(getattr(selection_result.cert_point, "semantic_target", "")),
        "ranked_candidate_ids": [
            _coerce_text(getattr(candidate, "candidate_id", "")) for candidate in (getattr(selection_result, "ranked_candidates", []) or [])
        ],
    }


def _planner_note_lines(summary: Dict[str, Any]) -> List[str]:
    if not summary:
        return []
    candidate_ids = summary.get("planner_candidate_ids") or []
    candidate_text = ", ".join(candidate_ids) if candidate_ids else "N/A"
    confidence = summary.get("planner_confidence")
    confidence_text = "N/A"
    if isinstance(confidence, (int, float)):
        confidence_text = f"{float(confidence):.2f}"
    return [
        f"`planner_mode` {_coerce_text(summary.get('planner_mode'), 'shadow')}",
        f"`planner_action` {_coerce_text(summary.get('planner_action'), 'abstain')}",
        f"`planner_semantic_target` {_coerce_text(summary.get('planner_semantic_target'), 'N/A') or 'N/A'}",
        f"`planner_candidate_ids` {candidate_text}",
        f"`planner_confidence` {confidence_text}",
        f"`planner_reason` {_coerce_text(summary.get('planner_reason'), 'N/A') or 'N/A'}",
    ]


def _planner_client_state(
    *,
    cfg: AppConfig,
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
) -> Dict[str, Any]:
    init_error = dict(llm_client_error or {})
    if llm_client is not None:
        return {"available": True, "init_error": init_error}
    if init_error:
        return {"available": False, "init_error": init_error}
    if not getattr(cfg, "use_llm_verification", False):
        return {
            "available": False,
            "init_error": {
                "error_stage": "client_missing",
                "error_code": "LLMDisabled",
                "error_message": "llm verification disabled",
            },
        }
    if not _coerce_text(getattr(cfg, "api_key", "")):
        return {
            "available": False,
            "init_error": {
                "error_stage": "client_missing",
                "error_code": "MissingAPIKey",
                "error_message": "api key missing",
            },
        }
    return {"available": False, "init_error": {}}


def _planner_summary_reason(
    *,
    request_result: PlannerRequestResult,
    validation_reason: str,
    client_state: Dict[str, Any],
) -> str:
    init_error = dict(client_state.get("init_error") or {})
    if init_error:
        stage = _coerce_text(init_error.get("error_stage"))
        code = _coerce_text(init_error.get("error_code"))
        message = _coerce_text(init_error.get("error_message"))
        if stage == "client_missing":
            if code == "LLMDisabled":
                return "planner client unavailable: llm disabled"
            if code == "MissingAPIKey":
                return "planner client unavailable: api key missing"
            return f"planner client unavailable: {message or code or 'unknown'}"
        if stage == "client_init":
            detail = message or code or "unknown"
            return f"planner init failed: {detail}"
    if not request_result.request_ok:
        stage = _coerce_text(request_result.error_stage)
        code = _coerce_text(request_result.error_code)
        if stage == "structured_parse":
            return f"planner structured parse failed: {code or 'unknown'}"
        if stage == "client_init":
            return f"planner init failed: {code or 'unknown'}"
        if stage == "client_missing":
            return f"planner client unavailable: {code or 'unknown'}"
        return f"planner request failed: {code or 'unknown'}"
    if validation_reason.startswith("planner "):
        return f"planner decision rejected: {validation_reason.removeprefix('planner ')}"
    return validation_reason


def _attach_planner_summary(
    selection_result: Any,
    *,
    trace_id: str,
    planner_summary: Dict[str, Any],
) -> Any:
    if selection_result is None:
        return None
    audit = getattr(selection_result, "audit", None)
    if audit is None:
        return selection_result
    return replace(
        selection_result,
        audit=replace(
            audit,
            planner_trace_id=trace_id,
            planner_summary=dict(planner_summary),
        ),
    )


def _run_parameter_planner(
    *,
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
    cfg: AppConfig,
    criterion: str,
    batch_index: int,
    param: Dict[str, Any],
    param_name: str,
    selection_result: Any,
    kb_items: List[Dict[str, Any]],
    point_blob: str,
    selection_context: str,
    normalized_fields: Dict[str, str],
    parser_meta: Dict[str, Any],
    measure_val: str,
    reference_val: str,
    error_val: str,
    point_value: str,
) -> PlannerExecutionResult:
    default_selected_candidate = getattr(selection_result, "selected_candidate", None)
    default_selected_kb = selection_result.selected[0] if getattr(selection_result, "selected", None) else None

    if not should_trigger_planner(selection_result=selection_result, cfg=cfg, llm_client=llm_client):
        return PlannerExecutionResult(
            selection_result=selection_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
        )

    trace_id = _build_planner_trace_id(
        criterion=criterion,
        batch_index=batch_index,
        cert_index=int(param.get("__cert_index", 0) or 0),
        param_name=param_name,
    )
    mode = planner_mode(cfg)
    client_state = _planner_client_state(cfg=cfg, llm_client=llm_client, llm_client_error=llm_client_error)
    raw_field_summary = build_raw_field_summary(_planner_raw_field_source(param))
    candidate_summaries = build_candidate_summaries(
        selection_result,
        limit=planner_candidate_limit(cfg),
    )
    request_result = request_planner_decision(
        llm_client=llm_client,
        criterion=criterion,
        param_name=param_name,
        section_label=param_name,
        parser_meta=parser_meta,
        normalized_fields=normalized_fields,
        raw_field_summary=raw_field_summary,
        deterministic_rationale=_coerce_text(getattr(selection_result.audit, "rationale", "")),
        candidate_summaries=candidate_summaries,
        semantic_whitelist=SEMANTIC_TARGET_WHITELIST,
    )
    validation_ok, validation_reason, sanitized_decision = validate_planner_decision(
        request_result=request_result,
        semantic_whitelist=SEMANTIC_TARGET_WHITELIST,
        raw_field_summary=raw_field_summary,
        candidate_summaries=candidate_summaries,
    )

    trace: Dict[str, Any] = {
        "trace_id": trace_id,
        "planner_mode": mode,
        "basis_code": criterion,
        "batch_index": batch_index,
        "cert_index": int(param.get("__cert_index", 0) or 0),
        "param_name": param_name,
        "deterministic": {
            "rationale": _coerce_text(getattr(selection_result.audit, "rationale", "")),
            "semantic_target": _coerce_text(getattr(selection_result.cert_point, "semantic_target", "")),
            "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
        },
        "parser_meta": parser_meta,
        "normalized_fields": normalized_fields,
        "raw_field_summary": raw_field_summary,
        "candidate_summaries": candidate_summaries,
        "client": client_state,
        "request": {
            "ok": request_result.request_ok,
            "error_stage": _coerce_text(request_result.error_stage),
            "error_code": _coerce_text(request_result.error_code),
            "error_message": _coerce_text(request_result.error_message),
        },
        "decision": model_dump_compat(request_result.decision),
        "validation": {
            "accepted": validation_ok,
            "reason": validation_reason,
        },
    }

    decision_payload = sanitized_decision or request_result.decision
    summary = {
        "planner_mode": mode,
        "planner_action": _coerce_text(getattr(decision_payload, "action", "")) or ("invalid" if not validation_ok else "abstain"),
        "planner_semantic_target": _coerce_text(getattr(decision_payload, "semantic_target", "")),
        "planner_candidate_ids": list(getattr(decision_payload, "candidate_ids", []) or []),
        "planner_confidence": float(getattr(decision_payload, "confidence", 0.0) or 0.0),
        "planner_reason": _coerce_text(
            getattr(decision_payload, "reason", "")
            or getattr(decision_payload, "abstain_reason", "")
        ),
    }
    if not summary["planner_reason"]:
        summary["planner_reason"] = _planner_summary_reason(
            request_result=request_result,
            validation_reason=validation_reason,
            client_state=client_state,
        )

    if not request_result.request_ok or not validation_ok:
        logger.warning(
            "Planner issue trace_id=%s param=%s basis=%s stage=%s code=%s",
            trace_id,
            param_name,
            criterion,
            _coerce_text(request_result.error_stage or (client_state.get("init_error") or {}).get("error_stage") or "validation"),
            _coerce_text(request_result.error_code or (client_state.get("init_error") or {}).get("error_code") or validation_reason),
        )

    if not validation_ok or sanitized_decision is None:
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    if sanitized_decision.action == "abstain":
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    binding_ok, binding_reason, bound_values, planner_condition_text = _apply_planner_field_bindings(
        decision=sanitized_decision,
        param=param,
    )
    trace["bindings"] = {
        "accepted": binding_ok,
        "reason": binding_reason,
        "values": bound_values,
        "planner_condition_text": planner_condition_text,
    }
    if not binding_ok:
        summary["planner_reason"] = binding_reason
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    planned_measure_val = bound_values.get("measure_value", measure_val)
    planned_reference_val = bound_values.get("reference_value", reference_val)
    planned_error_val = bound_values.get("error_value", error_val)
    planned_point_val = bound_values.get("point_value", point_value if point_value != "N/A" else "")
    planned_selection_context = _build_planner_selection_context(
        original_point_blob=point_blob,
        point_value=planned_point_val,
        measure_value=planned_measure_val,
        reference_value=planned_reference_val,
        error_value=planned_error_val,
        planner_condition_text=planner_condition_text,
    )
    replay_subtype = _planner_replay_subtype(
        param_name=param_name,
        semantic_target=sanitized_decision.semantic_target,
        measure_value=planned_measure_val,
        reference_value=planned_reference_val,
        error_value=planned_error_val,
        point_value=planned_point_val,
    )
    same_basis_pool = _planner_same_basis_candidate_pool(kb_items=kb_items, criterion=criterion)
    same_basis_entries = [entry for _, entry in same_basis_pool]
    formal_replay_trace: Dict[str, Any] = {
        "semantic_target": sanitized_decision.semantic_target,
        "replay_subtype": replay_subtype,
        "used_planner_candidates": False,
        "fallback_reason": "",
        "same_basis_candidate_count": len(same_basis_entries),
    }

    retry_result = None
    if sanitized_decision.candidate_ids:
        planner_prior_entries, planner_prior_meta = _planner_prior_entries(
            same_basis_pool=same_basis_pool,
            candidate_ids=list(sanitized_decision.candidate_ids),
            semantic_target=sanitized_decision.semantic_target,
            replay_subtype=replay_subtype,
        )
        formal_replay_trace["planner_candidate_pool"] = planner_prior_meta
        if planner_prior_entries:
            planner_prior_result = select_basis_with_audit(
                param_name=param_name,
                point_text=planned_selection_context,
                cert_u=_extract_param_cert_u(param),
                kb_entries=planner_prior_entries,
                basis_code=criterion,
                section_label=param_name,
                measure_value=planned_measure_val,
                reference_value=planned_reference_val,
                error_value=planned_error_val,
                point_value=planned_point_val,
                semantic_target_override=sanitized_decision.semantic_target,
                override_note=f"Planner semantic suggestion accepted: {sanitized_decision.semantic_target}",
            )
            formal_replay_trace["planner_candidate_replay"] = _planner_replay_result_summary(planner_prior_result)
            if getattr(planner_prior_result, "selected_candidate", None) is not None:
                retry_result = planner_prior_result
                formal_replay_trace["used_planner_candidates"] = True
            else:
                formal_replay_trace["fallback_reason"] = "planner nominated candidates produced no compatible candidate"
        else:
            formal_replay_trace["fallback_reason"] = "planner candidate ids not found in same-basis pool"
    else:
        formal_replay_trace["fallback_reason"] = "planner candidate ids unavailable"

    if retry_result is None:
        retry_result = select_basis_with_audit(
            param_name=param_name,
            point_text=planned_selection_context,
            cert_u=_extract_param_cert_u(param),
            kb_entries=same_basis_entries or kb_items,
            basis_code=criterion,
            section_label=param_name,
            measure_value=planned_measure_val,
            reference_value=planned_reference_val,
            error_value=planned_error_val,
            point_value=planned_point_val,
            semantic_target_override=sanitized_decision.semantic_target,
            override_note=f"Planner semantic suggestion accepted: {sanitized_decision.semantic_target}",
        )
        formal_replay_trace["same_basis_replay"] = _planner_replay_result_summary(retry_result)

    retry_candidate = getattr(retry_result, "selected_candidate", None)
    retry_selected_kb = retry_result.selected[0] if getattr(retry_result, "selected", None) else None
    formal_replay_trace.update(_planner_replay_result_summary(retry_result))
    trace["formal_replay"] = formal_replay_trace
    trace["retry"] = {
        "selected_candidate_id": formal_replay_trace["selected_candidate_id"],
        "rationale": formal_replay_trace["rationale"],
        "semantic_target": formal_replay_trace["semantic_target"],
    }

    live_allowed, live_reason = live_mode_allows_takeover(
        cfg=cfg,
        decision=sanitized_decision,
        retry_result=retry_result,
        validation_ok=validation_ok and binding_ok,
        replay_used_planner_candidates=bool(formal_replay_trace.get("used_planner_candidates")),
        fallback_reason=_coerce_text(formal_replay_trace.get("fallback_reason")),
        replay_subtype=_coerce_text(formal_replay_trace.get("replay_subtype")),
    )
    trace["live"] = {
        "allowed": live_allowed,
        "reason": live_reason,
    }

    if mode == "shadow":
        summary["planner_reason"] = (
            sanitized_decision.reason
            or f"shadow formal replay selected {trace['retry']['selected_candidate_id'] or '无候选'}"
        )
    elif live_allowed:
        summary["planner_reason"] = sanitized_decision.reason or live_reason
    else:
        summary["planner_reason"] = sanitized_decision.reason or live_reason

    trace["summary"] = summary

    if live_allowed:
        trace["final"] = {
            "selected_candidate_id": _coerce_text(getattr(retry_result, "selected_candidate_id", "")),
            "selection_source": "formal_replay",
        }
        attached_retry_result = _attach_planner_summary(
            retry_result,
            trace_id=trace_id,
            planner_summary=summary,
        )
        return PlannerExecutionResult(
            selection_result=attached_retry_result,
            selected_candidate=retry_candidate,
            selected_kb=retry_selected_kb,
            selection_context=planned_selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    trace["final"] = {
        "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
        "selection_source": "deterministic",
    }
    attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
    return PlannerExecutionResult(
        selection_result=attached_result,
        selected_candidate=default_selected_candidate,
        selected_kb=default_selected_kb,
        selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )




def _extract_alias_value(
    mapping: Dict[str, Any],
    aliases: List[str],
    *,
    contains_all: Optional[List[str]] = None,
    excludes: Optional[List[str]] = None,
) -> str:
    if not isinstance(mapping, dict):
        return ""

    for alias in aliases:
        text = _coerce_text(mapping.get(alias))
        if text:
            return text

    alias_norms = [_normalize_key_for_match(alias) for alias in aliases if alias]
    contains_all = [token.lower() for token in (contains_all or []) if token]
    excludes = [token.lower() for token in (excludes or []) if token]

    for key, value in mapping.items():
        key_norm = _normalize_key_for_match(key)
        if excludes and any(token in key_norm for token in excludes):
            continue
        if contains_all and not all(token in key_norm for token in contains_all):
            continue
        if alias_norms and any(alias_norm and alias_norm in key_norm for alias_norm in alias_norms):
            text = _coerce_text(value)
            if text:
                return text
    return ""


def _get_detail_mapping(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    for key in ("数据明细", "明细", "detail", "details", "测量明细"):
        value = param.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _get_normalized_mapping(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    for key in ("__normalized_fields", "normalized_fields"):
        value = param.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _get_parser_meta(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    value = param.get("__parser_meta")
    return value if isinstance(value, dict) else {}


def _get_document_parser_meta(cert_root: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(cert_root, dict):
        return {}
    value = cert_root.get("__document_parser_meta")
    return value if isinstance(value, dict) else {}


def _is_nonstandard_parameter_parse_source(parse_source: Any) -> bool:
    source = _coerce_text(parse_source, "")
    return bool(source and source not in STANDARD_PARAMETER_PARSE_SOURCES)


def _resolve_document_parameter_review_reason(
    cert_root: Dict[str, Any],
    params: List[Dict[str, Any]],
) -> str:
    document_meta = _get_document_parser_meta(cert_root)
    nonstandard_sources: List[str] = []

    if document_meta.get("has_nonstandard_parameter_layout"):
        raw_sources = document_meta.get("nonstandard_parameter_parse_sources") or document_meta.get(
            "parameter_parse_sources"
        ) or []
        if isinstance(raw_sources, list):
            nonstandard_sources.extend(
                sorted(
                    {
                        _coerce_text(source, "")
                        for source in raw_sources
                        if _is_nonstandard_parameter_parse_source(source)
                    }
                )
            )
        review_reason = _coerce_text(document_meta.get("parameter_review_reason"))
        if review_reason:
            return review_reason

    if not nonstandard_sources:
        nonstandard_sources = sorted(
            {
                _coerce_text(_get_parser_meta(param).get("parse_source"), "")
                for param in params
                if _is_nonstandard_parameter_parse_source(_get_parser_meta(param).get("parse_source"))
            }
        )

    if not nonstandard_sources:
        return ""

    source_text = ", ".join(nonstandard_sources)
    return (
        "参数区未按标准表格形态解析"
        f"（parse_source={source_text}），为避免自动误判，当前跳过参数自动核验，建议人工核验"
    )


def _build_measure_context_from_detail(detail: Dict[str, Any], param_name: str = "") -> str:
    if not isinstance(detail, dict) or not detail:
        return ""

    primary_tokens = []
    pn = _normalize_key_for_match(param_name)
    if "灵敏度" in pn or "sensitivity" in pn:
        primary_tokens.extend(["灵敏度", "sensitivity"])
    if "偏差" in pn or "deviation" in pn:
        primary_tokens.extend(["偏差", "deviation"])
    if any(token in pn for token in ("功率", "power", "电平", "level")) and not primary_tokens:
        primary_tokens.extend(["功率", "power", "电平", "level"])
    if "频率" in pn and not primary_tokens:
        primary_tokens.extend(["频率", "frequency"])
    if "周期" in pn and not primary_tokens:
        primary_tokens.extend(["周期", "period", "time"])

    support_keys = []
    primary_value = ""
    support_values = []
    for key, value in detail.items():
        text = _coerce_text(value)
        if not text:
            continue
        key_norm = _normalize_key_for_match(key)
        if any(token in key_norm for token in ("limit", "范围", "结论", "passfail", "uncert", "不确定", "u(")):
            continue
        if not primary_value and primary_tokens and any(token in key_norm for token in primary_tokens):
            primary_value = text
            continue
        support_keys.append(key)
        support_values.append(text)

    if not primary_value:
        for key, value in detail.items():
            text = _coerce_text(value)
            if not text:
                continue
            key_norm = _normalize_key_for_match(key)
            if any(token in key_norm for token in ("frequency", "频率", "灵敏度", "sensitivity", "偏差", "deviation", "示值", "测量值", "结果", "输出")):
                primary_value = text
                break

    pieces = [primary_value] if primary_value else []
    pieces.extend(support_values)
    return "; ".join(piece for piece in pieces if piece)


def _extract_param_condition_text(param: Dict[str, Any]) -> str:
    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict) or not source:
        return ""

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    param_name_norm = _normalize_key_for_match(param_name)
    prefers_condition_display = any(
        token in param_name_norm
        for token in (
            "功率",
            "power",
            "电平",
            "level",
            "灵敏度",
            "sensitivity",
            "调制",
            "modulation",
            "phase noise",
            "相位噪声",
            "dynamic range",
            "动态范围",
            "spurious",
            "杂散",
        )
    )
    if not prefers_condition_display:
        return ""

    point_value = _extract_param_point_value(param)
    match_value = _extract_param_measure_value(param)
    reference_value = _extract_param_reference_value(param)
    error_value = _extract_param_error_value(param)
    cert_u = _extract_param_cert_u(param)
    used_values = {
        _coerce_text(point_value).lower(),
        _coerce_text(match_value).lower(),
        _coerce_text(reference_value).lower(),
        _coerce_text(error_value).lower(),
        _coerce_text(cert_u).lower(),
    }

    candidates: List[Tuple[str, str, str]] = []
    alias_groups = (
        ("信号", ("信号", "Signal", "signal", "系统", "System", "system", "制式", "模式", "Mode", "mode")),
        ("频率", ("频率", "Frequency", "frequency", "输出频率", "测试频率", "测量频率", "载波频率", "Carrier Frequency")),
        ("调制", ("调制", "Modulation", "modulation")),
        ("带宽", ("带宽", "Bandwidth", "bandwidth", "RBW", "VBW")),
        ("载波", ("载波", "Carrier", "carrier")),
    )

    for display_label, aliases in alias_groups:
        value = _extract_alias_value(
            source,
            list(aliases),
            excludes=["limit", "range", "uncert", "u(", "误差", "error", "标准值", "reference", "点位", "point"],
        )
        value_text = _coerce_text(value)
        if not value_text:
            continue
        normalized_value = value_text.lower()
        if normalized_value in used_values:
            if display_label != "频率":
                continue
            if _coerce_text(match_value).lower() != normalized_value:
                continue
        candidates.append((display_label, value_text, _normalize_key_for_match(display_label)))

    seen_labels = set()
    parts: List[str] = []
    for display_label, value_text, label_key in candidates:
        if label_key in seen_labels:
            continue
        seen_labels.add(label_key)
        parts.append(f"{display_label}: {value_text}")
    return "; ".join(parts)


def _extract_param_measure_value(param: Dict[str, Any]) -> str:
    normalized = _get_normalized_mapping(param)
    parser_meta = _get_parser_meta(param)
    section_rule = _coerce_text(parser_meta.get("section_rule"))
    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    param_name_lower = param_name.lower()
    prefers_metric_as_measure = (
        section_rule in {"modulation_quality", "phase_noise", "spectral_purity"}
        or any(
            token in param_name_lower
            for token in (
                "signal quality",
                "信号质量",
                "phase noise",
                "相位噪声",
                "spectral purity",
                "signal purity",
                "信号纯度",
            )
        )
    )
    is_power_like = _is_power_like_param_name(param_name)

    normalized_reference = _coerce_text(normalized.get("reference_value"))
    normalized_point = _coerce_text(normalized.get("point_value"))
    normalized_measure = _coerce_text(normalized.get("measure_value"))
    if (
        prefers_metric_as_measure
        and normalized_measure
        and normalized_reference
        and _looks_like_condition_frequency_value(normalized_measure)
        and not _looks_like_condition_frequency_value(normalized_reference)
    ):
        return normalized_reference
    if is_power_like:
        if _looks_like_power_value(normalized_reference):
            return normalized_reference
        if _looks_like_power_value(normalized_point):
            return normalized_point
    if normalized_measure:
        return normalized_measure
    if normalized_point:
        return normalized_point

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    is_reference_like = _is_reference_oscillator_param_name(param_name)

    # 先取“实际被测量值”，不要把点位/通道当作测量值。
    if is_reference_like:
        value = _extract_reference_oscillator_frequency_value(source)
        if not value:
            value = _extract_frequency_token_from_text(param_name)
        if value:
            return value
        preferred_alias_groups = (
            ["指示值", "Indicated", "indicated", "显示值", "示值"],
            ["测量值", "Measurement Value", "measured", "Measured", "测量结果", "结果", "输出", "读数"],
            ["周期", "Period", "时间间隔", "Time Interval"],
            ["值", "Value"],
        )
    else:
        preferred_alias_groups = (
            ["标准值", "Reference", "reference", "Nominal", "Nominal Value", "标称值"],
            ["指示值", "Indicated", "indicated", "显示值", "示值"],
            ["测量值", "Measurement Value", "measured", "Measured", "测量结果", "结果", "输出", "读数"],
            ["频率", "Frequency", "输出频率", "测试频率", "测量频率"],
            ["周期", "Period", "时间间隔", "Time Interval"],
            ["值", "Value"],
        )
    for aliases in preferred_alias_groups:
        value = _extract_alias_value(
            source,
            aliases,
            excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
        )
        if value and not _is_point_only_value(value):
            if is_reference_like and any(token in aliases for token in ("频率", "Frequency", "测试频率", "测量频率")):
                if not _is_plausible_reference_oscillator_frequency(value):
                    continue
            return value

    return _extract_alias_value(
        source,
        ["测量值", "测量点", "测量结果", "结果", "输出", "值"],
        excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
    )


def _extract_param_reference_value(param: Dict[str, Any]) -> str:
    normalized = _get_normalized_mapping(param)
    normalized_reference = _coerce_text(normalized.get("reference_value"))
    if normalized_reference:
        return normalized_reference

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    is_reference_like = _is_reference_oscillator_param_name(param_name)

    if is_reference_like:
        value = _extract_reference_oscillator_frequency_value(source)
        if not value:
            value = _extract_frequency_token_from_text(param_name)
        if value:
            return value
        preferred_aliases = (
            ["标准值", "Reference", "reference"],
            ["标称值", "Nominal", "nominal", "Nominal Value"],
            ["周期", "Period", "时间间隔", "Time Interval"],
        )
    else:
        preferred_aliases = (
            ["标准值", "Reference", "reference"],
            ["标称值", "Nominal", "nominal", "Nominal Value"],
            ["频率", "Frequency", "输出频率", "测试频率", "测量频率"],
            ["周期", "Period", "时间间隔", "Time Interval"],
        )

    for aliases in preferred_aliases:
        value = _extract_alias_value(
            source,
            aliases,
            excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
        )
        if value and not _is_point_only_value(value):
            if is_reference_like and any(token in aliases for token in ("频率", "Frequency", "测试频率", "测量频率")):
                if not _is_plausible_reference_oscillator_frequency(value):
                    continue
            return value
    return ""


def _is_reference_oscillator_param_name(param_name: str) -> bool:
    text = _coerce_text(param_name).lower()
    if not text:
        return False
    tokens = (
        "时基",
        "time base",
        "timebase",
        "reference oscillator",
        "reference",
        "warm-up",
        "warm up",
        "开机特性",
        "frequency stability",
        "short-term stability",
        "relative frequency deviation",
        "相对频率偏差",
        "频率稳定度",
        "短期频率稳定度",
        "日老化率",
        "频率复现性",
        "内时基",
        "晶振",
        "内晶振",
        "内部晶振",
        "oscillator",
    )
    return any(token in text for token in tokens)


def _is_plausible_reference_oscillator_frequency(text: str) -> bool:
    """Reference oscillator values should usually be in MHz/GHz class, not plain 1 Hz noise."""
    freq_hz = _extract_frequency_hz_from_text(text)
    if freq_hz is None:
        return False
    return abs(freq_hz) >= 1e5


def _extract_frequency_token_from_text(text: str) -> str:
    raw = _coerce_text(text)
    if not raw:
        return ""
    match = re.search(r"([-+]?\d*\.?\d+\s*(?:THz|GHz|MHz|kHz|Hz))", raw, flags=re.IGNORECASE)
    if not match:
        return ""
    token = match.group(1).strip()
    return token if _is_plausible_reference_oscillator_frequency(token) else ""


def _extract_reference_oscillator_frequency_value(source: Dict[str, Any]) -> str:
    if not isinstance(source, dict):
        return ""

    explicit_alias_groups = (
        ([
            "内晶振输出频率",
            "内部晶振输出频率",
            "晶振频率",
            "内部晶振频率",
            "输出频率",
            "频率输出",
            "时基频率",
            "internal crystal output frequency",
            "internal crystal frequency",
            "reference oscillator frequency",
        ], True),
        ([
            "标准值",
            "Reference",
            "reference",
            "标称值",
            "Nominal",
            "nominal",
            "Nominal Value",
        ], True),
        ([
            "指示值",
            "Indicated",
            "indicated",
            "显示值",
            "示值",
        ], False),
        ([
            "测量值",
            "Measurement Value",
            "measured",
            "Measured",
            "测量结果",
            "结果",
            "输出",
            "读数",
        ], False),
        ([
            "频率",
            "Frequency",
            "测试频率",
            "测量频率",
        ], True),
    )

    for aliases, require_plausible in explicit_alias_groups:
        value = _extract_alias_value(
            source,
            aliases,
            excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
        )
        if value and not _is_point_only_value(value):
            if require_plausible and not _is_plausible_reference_oscillator_frequency(value):
                continue
            return value
    return ""


def _extract_param_error_value(param: Dict[str, Any]) -> str:
    normalized = _get_normalized_mapping(param)
    normalized_error = _coerce_text(normalized.get("error_value"))
    if normalized_error:
        return normalized_error

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    if _is_power_like_param_name(param_name):
        derived_power_error = _derive_power_error_from_point_and_reference(param)
        if derived_power_error:
            return derived_power_error

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    is_reference_like = _is_reference_oscillator_param_name(param_name)

    alias_groups = []
    if is_reference_like:
        alias_groups.extend(
            [
                ["开机特性", "Warm-up Characteristics", "warm-up characteristics", "warm up characteristics"],
                ["短期频率稳定度", "Short-Term Stability", "frequency stability", "Stability"],
                ["相对频率偏差", "Relative Frequency Deviation", "relative frequency deviation"],
                ["频率复现性", "reproducibility"],
                ["日老化率", "aging", "ageing"],
            ]
        )
    alias_groups.extend(
        [
            ["灵敏度", "Sensitivity"],
            ["偏差", "Deviation"],
            ["误差", "Error"],
            ["测量值", "结果", "输出", "示值", "读数", "值"],
        ]
    )

    for aliases in alias_groups:
        excludes = ["limit", "range", "uncert", "u("]
        if aliases == ["测量值", "结果", "输出", "示值", "读数", "值"]:
            excludes.extend(["reference", "标准值", "标称值", "nominal"])
        value = _extract_alias_value(source, aliases, excludes=excludes)
        if value:
            return value

    return ""


def _normalize_point_value(value: Any) -> str:
    text = _coerce_text(value)
    if not text:
        return ""
    ch_match = re.search(r"\bCH\s*([0-9]+)\b", text, flags=re.IGNORECASE)
    if ch_match:
        return f"CH{ch_match.group(1)}"
    return text


def _extract_param_point_value(param: Dict[str, Any]) -> str:
    normalized = _get_normalized_mapping(param)
    normalized_point = _coerce_text(normalized.get("point_value"))
    if normalized_point:
        return _normalize_point_value(normalized_point)

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    parser_meta = _get_parser_meta(param)
    section_rule = _coerce_text(parser_meta.get("section_rule"))
    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    param_name_lower = param_name.lower()

    for aliases in (
        ["点位", "Point", "point"],
        ["通道", "Channel", "channel"],
        ["偏置", "Offset", "offset"],
        ["取样时间", "Gate Time", "gate time", "闸门时间"],
        ["可调节功率值", "Slider Power value", "slider power value", "设定值", "Setting", "power setting", "set level"],
        ["Band", "band"],
        ["档位", "档", "Range", "range"],
        ["端口", "Port", "port"],
    ):
        value = _extract_alias_value(source, aliases)
        if value:
            return _normalize_point_value(value)

    if section_rule in {"modulation_quality", "spectral_purity"} or any(
        token in param_name_lower
        for token in ("signal quality", "信号质量", "spectral purity", "信号纯度")
    ):
        value = _extract_alias_value(
            source,
            ["被测量", "Measured", "measured", "参数", "Parameter", "parameter", "项目", "Item", "item"],
        )
        if value:
            return _normalize_point_value(value)

    for key, value in source.items():
        key_norm = _normalize_key_for_match(key)
        if any(token in key_norm for token in ("点位", "point", "通道", "channel", "偏置", "offset", "band", "档位", "port")):
            text = _normalize_point_value(value)
            if text:
                return text
    return ""


def _is_power_like_param_name(param_name: str) -> bool:
    text = _coerce_text(param_name).lower()
    if not text:
        return False
    return any(token in text for token in ("功率", "power", "电平", "level"))


def _looks_like_power_value(text: str) -> bool:
    value = _coerce_text(text).lower()
    if not value:
        return False
    return bool(re.search(r"\b(?:dbm|db|w|mw|uv|mv|v)\b", value))


def _looks_like_condition_frequency_value(text: str) -> bool:
    value = _coerce_text(text).lower()
    if not value:
        return False
    if "dbc/hz" in value or "/hz" in value:
        return False
    return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:g|m|k)?hz\b", value))


def _format_delta_value(delta: float, unit: str) -> str:
    rounded = 0.0 if abs(delta) < 1e-15 else delta
    return f"{rounded:.12g} {unit}".strip()


def _derive_power_error_from_point_and_reference(param: Dict[str, Any]) -> str:
    point_value = _extract_param_point_value(param)
    reference_value = _extract_param_reference_value(param)
    if not point_value or not reference_value:
        return ""

    point_num, _ = parse_value_with_unit(point_value, keep_sign=True)
    ref_num, _ = parse_value_with_unit(reference_value, keep_sign=True)
    if point_num is None or ref_num is None:
        return ""

    if not (_looks_like_power_value(point_value) and _looks_like_power_value(reference_value)):
        return ""
    if re.search(r"\b(?:db|dbm)\b", f"{point_value} {reference_value}", flags=re.IGNORECASE):
        return _format_delta_value(ref_num - point_num, "dB")
    return _format_delta_value(ref_num - point_num, "")


def _is_point_only_value(value: Any) -> bool:
    text = _normalize_point_value(value)
    if not text:
        return False
    normalized = _normalize_key_for_match(text)
    if normalized in {"a", "b", "c", "d", "e", "lower", "upper", "high", "low"}:
        return True
    if re.fullmatch(r"(ch|channel|band)\d*", normalized):
        return True
    if normalized in {"通道", "channel", "band", "点位", "point"}:
        return True
    return False


def _extract_param_limit_value(param: Dict[str, Any]) -> str:
    normalized = _get_normalized_mapping(param)
    normalized_limit = _coerce_text(normalized.get("limit_value"))
    if normalized_limit:
        return normalized_limit

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    return _extract_alias_value(
        source,
        [
            "允许误差",
            "允许范围",
            "最大允许误差",
            "误差限值",
            "限值",
            "容差",
            "允差",
            "Limit",
            "limit",
        ],
        excludes=["kb"],
    )


def _is_reference_frequency_param(param_name: str, point_text: str, cert_u: str = "") -> bool:
    text = " ".join(part for part in [str(param_name or ""), str(point_text or ""), str(cert_u or "")] if part).lower()
    keywords = [
        "relative frequency deviation",
        "相对频率偏差",
        "warm-up",
        "warm up",
        "开机特性",
        "frequency stability",
        "short-term stability",
        "频率稳定度",
        "短期频率稳定度",
        "crystal",
        "晶振",
        "晶振频率",
        "internal crystal",
        "internal crystal output frequency",
        "internal crystal frequency",
        "内晶振",
        "内部晶振",
        "reference oscillator",
    ]
    return any(keyword in text for keyword in keywords)


def _candidate_matches_frequency_point(point_text: str, kb_source: Dict[str, Any]) -> bool:
    point_freq_hz = _extract_frequency_hz_from_text(point_text)
    if point_freq_hz is None:
        return True
    if not isinstance(kb_source, dict):
        return False

    segment_values = kb_source.get("measure_range_segments")
    if isinstance(segment_values, str):
        try:
            loaded_segments = json.loads(segment_values)
            if isinstance(loaded_segments, list):
                segment_values = loaded_segments
        except Exception:
            segment_values = [part.strip() for part in re.split(r"[；;]", segment_values) if part.strip()]
    elif isinstance(segment_values, tuple):
        segment_values = list(segment_values)

    candidate_texts = [
        *([_coerce_text(seg) for seg in segment_values] if isinstance(segment_values, list) else []),
        _coerce_text(kb_source.get("measure_range_segments_text")),
        _coerce_text(kb_source.get("measure_range_text")),
        _coerce_text(kb_source.get("measure_range")),
        _coerce_text(kb_source.get("range")),
        _coerce_text(kb_source.get("raw")),
        _coerce_text(kb_source.get("raw_block")),
    ]
    saw_explicit_frequency_axis = False
    for text in candidate_texts:
        if not text:
            continue
        try:
            freq_range = _parse_frequency_range(text)
        except Exception:
            freq_range = None
        if freq_range and freq_range[0] is not None and freq_range[1] is not None:
            saw_explicit_frequency_axis = True
            if freq_range[0] <= point_freq_hz <= freq_range[1]:
                return True
        points = _parse_frequency_point_list(text)
        if points:
            saw_explicit_frequency_axis = True
            for candidate_freq in points:
                if abs(point_freq_hz - candidate_freq) <= max(1.0, abs(candidate_freq) * 1e-12):
                    return True
    if not saw_explicit_frequency_axis:
        return True
    return False


def _format_kb_measured_display(kb_measured: str, kb_range: str, capability_target: str = "") -> str:
    kb_measured = _coerce_text(kb_measured, "N/A") or "N/A"
    kb_range = _coerce_text(kb_range, "N/A") or "N/A"
    if capability_target == "input_sensitivity" and kb_range != "N/A":
        if any(token in kb_range.lower() for token in ("hz", "khz", "mhz", "ghz")):
            return "频率测量范围及输入灵敏度"
        if any(token in kb_range.lower() for token in ("ps", "ns", "us", "ms", "s")):
            return "周期测量范围及输入灵敏度"
    if kb_measured == "频率" and kb_range != "N/A":
        return f"{kb_measured}（{kb_range}）"
    return kb_measured


def _extract_param_cert_u(param: Dict[str, Any]) -> str:
    normalized = _get_normalized_mapping(param)
    normalized_u = _coerce_text(normalized.get("cert_u"))
    if normalized_u:
        return normalized_u

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    def _prefix_uncertainty_text(raw: str, prefix: str) -> str:
        text = _coerce_text(raw)
        if not text:
            return ""
        lower = text.lower()
        if lower.startswith("urel=") or lower.startswith("u=") or "%" in text:
            return text
        return f"{prefix}{text}" if prefix else text

    key_prefix_map = {
        "不确定度": "",
        "证书u": "U=",
        "u(k=2)": "U=",
        "urel(k=2)": "Urel=",
        "urel": "Urel=",
        "u": "U=",
    }
    for key, value in source.items():
        key_norm = _normalize_key_for_match(key)
        if key_norm in key_prefix_map:
            text = _prefix_uncertainty_text(value, key_prefix_map[key_norm])
            if text:
                return text
    return ""


def _is_plain_cert_u_header(header_text: Any) -> bool:
    normalized = _normalize_key_for_match(header_text)
    if not normalized or normalized.startswith("urel"):
        return False
    return normalized == "u" or re.fullmatch(r"u\([^)]*\)", normalized) is not None


def _resolve_uncertainty_probe_value(
    param: Dict[str, Any],
    measure_val: str,
    error_val: str,
) -> str:
    """
    证书列头是 plain U 且解析器标记 unit_inherited=true 时，
    U 的量纲应继承结果列，而不是标称/参考值列。
    """
    parser_meta = _get_parser_meta(param)
    if not parser_meta:
        return measure_val

    header_rules = parser_meta.get("header_rules")
    cert_u_header = header_rules.get("cert_u") if isinstance(header_rules, dict) else ""
    if not _is_plain_cert_u_header(cert_u_header):
        return measure_val

    inherited_probe = _coerce_text(error_val)
    if parser_meta.get("unit_inherited"):
        return inherited_probe or measure_val

    # 兼容旧 JSON：开机特性这类 reference_oscillator 单值结果行可能还未补上
    # unit_inherited 标记，但 cert_u/plain U 与 error_value 的从属关系已经明确。
    section_rule = _coerce_text(parser_meta.get("section_rule"))
    has_error_header = bool(_coerce_text(header_rules.get("error_value"))) if isinstance(header_rules, dict) else False
    if inherited_probe and not _coerce_text(measure_val) and section_rule == "reference_oscillator" and has_error_header:
        return inherited_probe

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值"))
    if inherited_probe and not _coerce_text(measure_val) and _is_reference_oscillator_param_name(param_name):
        return inherited_probe

    return measure_val


def _is_carrier_frequency_error_capability(selected_kb: Optional[KbCapability]) -> bool:
    if not selected_kb or selected_kb.capability_target != "frequency_accuracy":
        return False
    source = selected_kb.source or {}
    text = " ".join(
        part
        for part in (
            _coerce_text(getattr(selected_kb, "measured", "")),
            _coerce_text(source.get("measure_range_text")),
            _coerce_text(source.get("raw")),
            _coerce_text(source.get("raw_block")),
        )
        if part
    ).lower()
    return any(token in text for token in ("载波频率偏差", "carrier frequency deviation", "carrier_frequency_deviation"))


def _absolute_probe_text(value: str) -> str:
    raw = _coerce_text(value)
    if not raw:
        return ""
    parsed, _ = parse_value_with_unit(raw, keep_sign=True)
    if parsed is None:
        return raw
    unit = extract_primary_unit_token(raw)
    return f"{abs(parsed):.12g} {unit}".strip() if unit else f"{abs(parsed):.12g}"


def _resolve_range_probe_value(
    selected_kb: Optional[KbCapability],
    measure_val: str,
    error_val: str,
) -> str:
    measure_probe = _coerce_text(measure_val)
    error_probe = _coerce_text(error_val)

    if not selected_kb:
        return measure_probe
    if selected_kb.capability_target == "reference_oscillator":
        return error_probe or measure_probe
    if _is_carrier_frequency_error_capability(selected_kb):
        if _is_plain_hz_error(error_probe):
            return _absolute_probe_text(error_probe)
        return error_probe or measure_probe
    if selected_kb.result_quantity == "power_error":
        return error_probe or measure_probe
    source = selected_kb.source or {}
    measured_text = _coerce_text(source.get("measured")).lower()
    if selected_kb.capability_target == "dynamic_range" and any(
        token in measured_text for token in ("伪距分辨力", "pseudorange resolution", "伪距率分辨力", "pseudorange rate resolution")
    ):
        return error_probe or measure_probe
    return measure_probe


def _is_input_sensitivity_match_item(match_item: str, range_val: str = "") -> bool:
    semantic_text = " ".join(part for part in [str(match_item or ""), str(range_val or "")] if part).lower()
    keywords = [
        "input_sensitivity",
        "frequency_measurement_range_and_input_sensitivity",
        "period_measurement_range_and_input_sensitivity",
        "频率测量范围及输入灵敏度",
        "周期测量范围及输入灵敏度",
        "输入灵敏度",
        "trigger sensitivity",
        "sensitivity",
    ]
    return any(keyword.lower() in semantic_text for keyword in keywords)


def _extract_sensitivity_token(text: str) -> str:
    s = str(text or "")
    if not s:
        return ""

    patterns = [
        r"(?:灵敏度|Sensitivity|trigger level|threshold)[^:：]*[:：]\s*([^,，;\n]+)",
        r"([-+]?\d*\.?\d+\s*(?:dBmV|dBm|mV|uV|渭V|V|Vrms|Vpp))",
    ]
    for pattern in patterns:
        match = re.search(pattern, s, flags=re.IGNORECASE)
        if not match:
            continue
        token = _extract_value_token(match.group(1))
        if token:
            return token
    return ""


def _convert_sensitivity_token_for_range(token: str, outer_range: str) -> Tuple[str, List[str]]:
    notes: List[str] = []
    if not token:
        return "", notes

    raw = str(token).strip()
    num_match = re.search(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", raw)
    if not num_match:
        return token, notes

    parsed_value = float(num_match.group(1))
    unit_match = re.search(r"(dBmV|dBm|dB)\b", raw, re.IGNORECASE)
    token_unit = _normalize_unit_text(unit_match.group(1) if unit_match else "")
    token_unit_lower = token_unit.lower()

    if token_unit_lower in {"dbm", "dbmv"}:
        if token_unit_lower == "dbm":
            power_w = 10 ** (parsed_value / 10.0) / 1000.0
            vrms = math.sqrt(power_w * 50.0)
            vpp = vrms * 2.0 * math.sqrt(2.0)
            notes.append(f"单位换算：{token} -> {vpp:.6g} V")
            return f"{vpp:.6g} V", notes

        vrms = (10 ** (parsed_value / 20.0)) * 1e-3
        vpp = vrms * 2.0 * math.sqrt(2.0)
        notes.append(f"单位换算：{token} -> {vpp:.6g} V")
        return f"{vpp:.6g} V", notes

    if token_unit_lower in {"db", "dbc", "dbc/hz"}:
        notes.append(f"保留原值：{token}")
        return token, notes

    return token, notes


def _verify_input_sensitivity_composite_range(
    frequency_val: str,
    sensitivity_val: str,
    range_val: str,
) -> Dict[str, Any]:
    range_text = str(range_val or "")
    outer_range = re.sub(r"\([^)]*\)", "", range_text).strip()
    axis_match = re.search(r"\(([^)]*)\)", range_text)
    axis_range = axis_match.group(1).strip() if axis_match else ""

    axis_payload = None
    amp_payload = None

    if axis_range and frequency_val:
        axis_payload = json.loads(verify_range_logic(frequency_val, axis_range))

    sensitivity_token = _extract_sensitivity_token(sensitivity_val)
    if not sensitivity_token:
        sensitivity_token = _extract_sensitivity_token(frequency_val)
    converted_token, conversion_notes = _convert_sensitivity_token_for_range(sensitivity_token, outer_range)

    if outer_range and converted_token:
        converted_numeric, _ = parse_value_with_unit(converted_token, keep_sign=True)
        outer_parts = [part.strip() for part in re.split(r"[~～,，]", outer_range) if part.strip()]
        if converted_numeric is not None and len(outer_parts) >= 2:
            lower_val, _ = parse_value_with_unit(outer_parts[0], keep_sign=True)
            upper_val, _ = parse_value_with_unit(outer_parts[1], keep_sign=True)
            if lower_val is not None and upper_val is not None:
                lower, upper = (lower_val, upper_val) if lower_val <= upper_val else (upper_val, lower_val)
                tolerance = max(abs(upper - lower) * 0.01, 1e-15)
                pass_flag = (converted_numeric >= (lower - tolerance)) and (converted_numeric <= (upper + tolerance))
                amp_payload = {
                    "status": "PASS" if pass_flag else "FAIL",
                    "reason": (
                        f"测量值({converted_token})在范围内 [{outer_parts[0]}, {outer_parts[1]}]"
                        if pass_flag
                        else f"测量值({converted_token})不在范围内 [{outer_parts[0]}, {outer_parts[1]}]"
                    ),
                    "calc_type": "range",
                }

        if amp_payload is None:
            amp_payload = json.loads(verify_range_logic(converted_token, outer_range))

    if axis_payload is None and amp_payload is None:
        return {
            "status": "REVIEW",
            "reason": "复合输入灵敏度范围无法完整解析，需要人工复核",
            "calc_type": "range",
        }

    statuses = [p.get("status", "").upper() for p in [axis_payload, amp_payload] if p]
    if "FAIL" in statuses or "ERROR" in statuses:
        status = "FAIL"
    elif "REVIEW" in statuses:
        status = "REVIEW"
    else:
        status = "PASS"

    reason_parts: List[str] = []
    if axis_payload is not None:
        reason_parts.append(f"频率范围核验:{axis_payload.get('status')}({axis_payload.get('reason')})")
    if amp_payload is not None:
        reason_parts.append(f"电平范围核验:{amp_payload.get('status')}({amp_payload.get('reason')})")
    reason_parts.extend(conversion_notes)
    return {
        "status": status,
        "reason": "；".join(reason_parts) if reason_parts else "复合输入灵敏度范围核验完成",
        "calc_type": "range",
    }


def _fallback_select_kb_entry(
    param_name: str,
    measure_val: str,
    error_val: str,
    cert_u: str,
    kb_items: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    query_parts = [
        _coerce_text(param_name),
        _coerce_text(measure_val),
        _coerce_text(error_val),
        _coerce_text(cert_u),
    ]
    query_norm = _normalize_key_for_match(" ".join(part for part in query_parts if part))
    if not query_norm or not kb_items:
        return None

    best_item = None
    best_score = 0.0
    for item in kb_items:
        candidate_parts = [
            _coerce_text(item.get("measured")),
            _coerce_text(item.get("standard_name")),
            _coerce_text(item.get("file_code")),
            _coerce_text(item.get("measure_range_segments_text")),
            _coerce_text(item.get("measure_range_text")),
            _coerce_text(item.get("error_limit_text")),
            _format_uncertainty_text(item.get("uncertainty")),
            _coerce_text(item.get("raw")),
        ]
        candidate_norm = _normalize_key_for_match(" ".join(part for part in candidate_parts if part))
        if not candidate_norm:
            continue

        score = 0.0
        if query_norm in candidate_norm or candidate_norm in query_norm:
            score += 5.0
        query_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]+", query_norm))
        candidate_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]+", candidate_norm))
        score += float(len(query_tokens & candidate_tokens))

        if any(token in query_norm for token in ["frequencymeasurement", "频率测量", "frequency measurement"]):
            if any(token in candidate_norm for token in ["periodmeasurement", "周期测量", "period measurement", "period_range", "周期"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement"]["period_penalty"]
            if any(token in candidate_norm for token in ["frequency_range", "frequency", "频率"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement"]["frequency_bonus"]
        if any(token in query_norm for token in ["periodmeasurement", "周期测量", "period measurement"]):
            if any(token in candidate_norm for token in ["frequencymeasurement", "频率测量", "frequency measurement", "frequency_range", "频率"]):
                score += FALLBACK_SCORE_RULES["period_measurement"]["frequency_penalty"]
            if any(token in candidate_norm for token in ["period_range", "period", "周期"]):
                score += FALLBACK_SCORE_RULES["period_measurement"]["period_bonus"]

        if any(token in query_norm for token in ["frequencymeasurementrange", "频率测量范围", "frequency range", "频率范围"]):
            if any(token in candidate_norm for token in ["input_sensitivity", "sensitivity", "灵敏度", "触发"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement_range"]["sensitivity_penalty"]
            if any(token in candidate_norm for token in ["frequency_range", "frequency", "频率"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement_range"]["frequency_bonus"]
        if any(token in query_norm for token in ["periodmeasurementrange", "周期测量范围", "period range", "周期范围"]):
            if any(token in candidate_norm for token in ["input_sensitivity", "sensitivity", "灵敏度", "触发"]):
                score += FALLBACK_SCORE_RULES["period_measurement_range"]["sensitivity_penalty"]
            if any(token in candidate_norm for token in ["period_range", "period", "周期"]):
                score += FALLBACK_SCORE_RULES["period_measurement_range"]["period_bonus"]
        if any(token in query_norm for token in ["sensitivity", "灵敏度", "trigger", "触发"]):
            if any(token in candidate_norm for token in ["input_sensitivity", "sensitivity", "灵敏度", "触发"]):
                score += FALLBACK_SCORE_RULES["sensitivity"]["sensitivity_bonus"]
            if any(token in candidate_norm for token in ["frequency_range", "frequency", "频率", "period_range", "period", "周期"]):
                score += FALLBACK_SCORE_RULES["sensitivity"]["non_sensitivity_penalty"]
        if score > best_score:
            best_score = score
            best_item = item

    return best_item if best_score > 0 else None


def _extract_kb_error_limit(source: Dict[str, Any]) -> str:
    if not isinstance(source, dict):
        return "N/A"

    for key in (
        "error_limit_text",
        "limit_text",
        "允许误差",
        "允许范围",
        "限值",
        "最大允许误差",
        "误差限值",
        "limit",
        "Limit",
    ):
        text = _coerce_text(source.get(key))
        if text:
            return text

    meta = source.get("meta") or source.get("metadata") or {}
    if isinstance(meta, dict):
        for key in (
            "error_limit_text",
            "limit_text",
            "允许误差",
            "允许范围",
            "限值",
            "最大允许误差",
            "误差限值",
            "limit",
            "Limit",
        ):
            text = _coerce_text(meta.get(key))
            if text:
                return text

    raw = _coerce_text(source.get("raw"))
    if raw:
        patterns = [
            r"(?:最大允许误差|允许误差|误差限值|限值|limit)[：:\s]*([^。\n;；]+)",
            r"(?:误差|偏差)[：:\s]*([^。\n;；]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, raw, re.IGNORECASE)
            if match:
                return match.group(1).strip()

        keyword_lines = []
        for line in raw.splitlines():
            line_text = _coerce_text(line)
            if not line_text:
                continue
            lowered = line_text.lower()
            if any(token in lowered for token in ("允许误差", "误差限值", "最大允许误差", "限值", "容差", "允差", "limit", "偏差")):
                keyword_lines.append(line_text)
        for line_text in keyword_lines:
            match = re.search(r"[：:]\s*([^。\n;；]+)", line_text)
            if match:
                candidate = match.group(1).strip()
                if candidate and not re.search(r"^\s*(n/?a|na|无|未知)\s*$", candidate, re.IGNORECASE):
                    return candidate
            if re.search(r"[≤≥<>]=?\s*[-+]?\d", line_text):
                return line_text.strip()

    return "N/A"


def _format_uncertainty_text(value: Any) -> str:
    if isinstance(value, dict):
        display = _coerce_text(value.get("value_display"))
        if display:
            return display
        raw = _coerce_text(value.get("value") or value.get("text") or value.get("raw"))
        if raw:
            return raw
        u_type = _coerce_text(value.get("type")).lower()
        if u_type in {"rel", "urel", "relative"}:
            prefix = "Urel="
        elif u_type in {"u", "absolute"}:
            prefix = "U="
        else:
            prefix = ""
        fallback = _coerce_text(value.get("expr") or value.get("formula"))
        if fallback:
            return f"{prefix}{fallback}" if prefix and not fallback.startswith(prefix) else fallback
    return _coerce_text(value, "N/A") or "N/A"


def _format_normalized_axis_value(value: Optional[float], axis_family: Optional[str]) -> str:
    if value is None:
        return "N/A"
    if axis_family == "frequency_band":
        return f"{value:.12g} Hz"
    if axis_family == "period_band":
        return f"{value:.12g} s"
    return f"{value:.12g}"


def _format_candidate_band_summary(candidate: Any) -> str:
    if candidate is None:
        return "N/A"
    axis_family = getattr(candidate, "condition_axis", None)
    band_kind = getattr(candidate, "band_kind", "none")
    if band_kind == "discrete":
        points = getattr(candidate, "discrete_points", ()) or ()
        display = ", ".join(_format_normalized_axis_value(point, axis_family) for point in points[:8])
        if len(points) > 8:
            display += ", ..."
        return display or "N/A"
    if band_kind == "range":
        lower = getattr(candidate, "band_lower", None)
        upper = getattr(candidate, "band_upper", None)
        return f"[{_format_normalized_axis_value(lower, axis_family)}, {_format_normalized_axis_value(upper, axis_family)}]"
    return "N/A"


def _audit_axis_labels_for_candidate(candidate: Any) -> Tuple[str, str]:
    if candidate is None:
        return "`测量点归一化` ", "`KB范围归一化` "

    capability_target = getattr(candidate, "capability_target", "")
    result_quantity = getattr(candidate, "result_quantity", "")
    axis_family = getattr(candidate, "condition_axis", None)

    if capability_target == "power_accuracy" and result_quantity in {"power_value", "power_error"}:
        if axis_family == "frequency_band":
            return "`频率轴归一化` ", "`候选频段归一化` "
        if axis_family == "period_band":
            return "`时间轴归一化` ", "`候选区间归一化` "

    return "`测量点归一化` ", "`KB范围归一化` "


def _format_cert_axis_for_candidate(
    candidate: Any,
    measure_value: str,
    reference_value: str,
    point_value: str,
    point_text: str,
) -> str:
    if candidate is None:
        return "N/A"
    axis_family = getattr(candidate, "condition_axis", None)
    capability_target = getattr(candidate, "capability_target", "")
    raw_inputs = (measure_value, reference_value, point_value, point_text)
    if capability_target == "reference_oscillator":
        raw_inputs = (reference_value, measure_value, point_value, point_text)
    for raw in raw_inputs:
        text = _coerce_text(raw)
        if not text or text == "N/A":
            continue
        if axis_family == "frequency_band":
            parsed = _extract_frequency_hz_from_text(text)
            if parsed is not None:
                return _format_normalized_axis_value(parsed, axis_family)
        elif axis_family == "period_band":
            if re.search(r"(?:ps|ns|us|µs|μs|ms|h|s)", text, flags=re.IGNORECASE):
                parsed, _ = parse_value_with_unit(text, keep_sign=True)
                if parsed is not None:
                    return _format_normalized_axis_value(parsed, axis_family)
    return "N/A"


def _format_explanation_block(lines: List[str], max_len: int = 1200) -> str:
    cleaned = [_coerce_text(line) for line in lines if _coerce_text(line)]
    if not cleaned:
        return ""
    text = "<br>".join(cleaned)
    if len(text) <= max_len:
        return text
    truncated = text[:max_len].rstrip()
    if not truncated.endswith("..."):
        truncated += "..."
    return truncated


def _normalize_merge_token(value: Any) -> str:
    text = _coerce_text(value, "")
    if not text or text.upper() == "N/A":
        return ""
    parsed, unit = parse_value_with_unit(text, keep_sign=True)
    if parsed is not None:
        unit_text = _normalize_unit_text(unit) if unit else ""
        return f"{parsed:.12g}{unit_text}".lower()
    return re.sub(r"\s+", "", text).lower()


def _param_signature_payload(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    return {k: v for k, v in param.items() if not str(k).startswith("__")}


def _build_point_key(
    *,
    param: Dict[str, Any],
    param_name: str,
    match_value: str,
    point_value: str,
    measure_value: str,
) -> str:
    param_token = _normalize_merge_token(param_name) or "unknown"
    key_parts: List[str] = [param_token]

    match_token = _normalize_merge_token(match_value)
    point_token = _normalize_merge_token(point_value)
    measure_token = _normalize_merge_token(measure_value)

    if match_token:
        key_parts.append(f"match:{match_token}")
    else:
        if point_token:
            key_parts.append(f"point:{point_token}")
        if measure_token:
            key_parts.append(f"measure:{measure_token}")

    if len(key_parts) == 1:
        signature = hashlib.sha1(
            json.dumps(_param_signature_payload(param), ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:12]
        key_parts.append(f"raw:{signature}")

    cert_index = param.get("__cert_index")
    if cert_index is not None:
        key_parts.append(f"idx:{cert_index}")

    return "|".join(key_parts)


def _build_table_row_dict(
    *,
    point_value: str,
    param_name: str,
    condition_text: str = "",
    kb_code: str,
    kb_item: str,
    match_value: str,
    range_text: str,
    cert_error: str,
    limit_text: str,
    cert_u: str,
    kb_u: str,
    status: str,
    reason: str,
) -> Dict[str, str]:
    return {
        "点位": _coerce_text(point_value, "N/A") or "N/A",
        "测量点": _coerce_text(param_name, "unknown") or "unknown",
        "测试条件": _coerce_text(condition_text, "N/A") or "N/A",
        "KB编号": _coerce_text(kb_code, "无") or "无",
        "KB条目": _coerce_text(kb_item, "N/A") or "N/A",
        "证书匹配项": _coerce_text(match_value, "N/A") or "N/A",
        "范围": _coerce_text(range_text, "N/A") or "N/A",
        "证书误差": _coerce_text(cert_error, "N/A") or "N/A",
        "允许误差": _coerce_text(limit_text, "N/A") or "N/A",
        "证书U": _coerce_text(cert_u, "N/A") or "N/A",
        "KB_U": _coerce_text(kb_u, "N/A") or "N/A",
        "判定": _coerce_text(status, "REVIEW") or "REVIEW",
        "说明": _coerce_text(reason),
    }


def _row_to_markdown_line(display_index: int, row: ParamCheckRow) -> str:
    values = [
        str(display_index),
        row.raw_row.get("点位", "N/A"),
        row.raw_row.get("测量点", "unknown"),
        row.raw_row.get("测试条件", "N/A"),
        row.raw_row.get("KB编号", "无"),
        row.raw_row.get("KB条目", "N/A"),
        row.raw_row.get("证书匹配项", "N/A"),
        row.raw_row.get("范围", "N/A"),
        row.raw_row.get("证书误差", "N/A"),
        row.raw_row.get("允许误差", "N/A"),
        row.raw_row.get("证书U", "N/A"),
        row.raw_row.get("KB_U", "N/A"),
        row.raw_row.get("判定", row.status),
        row.raw_row.get("说明", row.reason),
    ]
    escaped = [_escape_markdown_table_cell(value) for value in values]
    return "| " + " | ".join(escaped) + " |"


def _render_param_rows_table(rows: List[ParamCheckRow]) -> List[str]:
    lines = [
        "| " + " | ".join(PARAM_RESULT_TABLE_HEADER) + " |",
        "| " + " | ".join(["---"] * len(PARAM_RESULT_TABLE_HEADER)) + " |",
    ]
    for idx, row in enumerate(rows, 1):
        lines.append(_row_to_markdown_line(idx, row))
    return lines


def _summarize_structured_rows(rows: List[ParamCheckRow]) -> Dict[str, int]:
    summary = {
        "pass": 0,
        "fail": 0,
        "review": 0,
        "error": 0,
        "total": len(rows),
        "kb_missing_review": 0,
        "real_fail": 0,
    }
    for row in rows:
        status = _coerce_text(row.status).upper()
        note = row.reason or ""
        if status == "PASS":
            summary["pass"] += 1
        elif status == "FAIL":
            summary["fail"] += 1
            summary["real_fail"] += 1
        elif status == "ERROR":
            summary["error"] += 1
        else:
            summary["review"] += 1
            if "KB无对应参数" in note or "KB未覆盖" in note:
                summary["kb_missing_review"] += 1
    return summary


def _render_summary_lines(
    summary: Dict[str, int],
    total_expected: int,
    *,
    title: str = "## 📊 最终核验统计",
) -> List[str]:
    lines = [
        title,
        f"- **通过(PASS)**: {summary['pass']} 个测量点",
        f"- **失败(FAIL)**: {summary['fail']} 个测量点",
    ]
    if summary["review"] > 0:
        lines.append(f"- **需人工复核(REVIEW)**: {summary['review']} 个测量点")
    if summary["error"] > 0:
        lines.append(f"- **错误(ERROR)**: {summary['error']} 个测量点")
    lines.append(f"- **总数**: {summary['total']} 个测量点")
    lines.append(f"- **KB未覆盖型待人工核验**: {summary['kb_missing_review']} 个测量点")
    lines.append(f"- **真实核验失败**: {summary['real_fail']} 个测量点")
    pending = max(total_expected - summary["total"], 0)
    if pending > 0:
        lines.append("")
        lines.append(f"- **未完成**: {pending} 个测量点")
    if summary["total"] > 0:
        lines.append("")
        lines.append(f"- **通过率**: {(summary['pass'] / summary['total']) * 100:.1f}%")
    return lines


def _render_basis_audit_section(
    *,
    criterion: str,
    instrument_name: str,
    total_params: int,
    total_measurement_points: int,
    rows: List[ParamCheckRow],
) -> List[str]:
    lines = [
        f"## 依据: {criterion}",
        "",
        "### 核验范围",
        f"- 仪器: {instrument_name}",
        f"- 依据: {criterion}",
        f"- 参数量: {total_params} 个",
        f"- 总测量点数: {total_measurement_points} 个",
        "",
    ]

    grouped: Dict[str, List[ParamCheckRow]] = {}
    for row in sorted(rows, key=lambda item: (item.batch_index, item.cert_index, item.row_index)):
        grouped.setdefault(row.batch_label, []).append(row)

    for batch_label, batch_rows in grouped.items():
        lines.append(f"### 参数：{batch_label}")
        lines.extend(_render_param_rows_table(batch_rows))
        lines.append("")

    lines.append("---")
    lines.extend(
        _render_summary_lines(
            _summarize_structured_rows(rows),
            total_measurement_points,
            title="## 📊 依据核验统计",
        )
    )
    return lines


def _render_basis_preview_section(criterion: str, batch_markdowns: Dict[int, str]) -> List[str]:
    lines = [f"## 依据: {criterion}", "", "### Batch 详细报告"]
    for idx in sorted(batch_markdowns):
        lines.append(f"#### [批次] Batch {idx}")
        lines.append(batch_markdowns[idx])
        lines.append("\n---\n")
    return lines


def _build_error_rows_for_params(
    params: List[Dict[str, Any]],
    *,
    basis_code: str,
    reason: str,
    batch_label: str = "Batch 0",
    batch_index: int = 0,
) -> List[ParamCheckRow]:
    rows: List[ParamCheckRow] = []
    for row_index, param in enumerate(params, 1):
        param_name = _coerce_text(param.get("param_name"), "unknown") or "unknown"
        point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
        condition_text = _extract_param_condition_text(param) or "N/A"
        match_value = _extract_param_measure_value(param)
        cert_u = _extract_param_cert_u(param) or "N/A"
        cert_error = _extract_param_error_value(param) or "N/A"
        limit_text = _extract_param_limit_value(param) or "N/A"
        row_reason = _format_explanation_block([f"`待人工核验` {reason}"])
        row_dict = _build_table_row_dict(
            point_value=point_value,
            param_name=param_name,
            condition_text=condition_text,
            kb_code="无",
            kb_item="N/A",
            match_value=_coerce_text(match_value, "N/A") or "N/A",
            range_text="N/A",
            cert_error=cert_error,
            limit_text=limit_text,
            cert_u=cert_u,
            kb_u="N/A",
            status="ERROR",
            reason=row_reason,
        )
        rows.append(
            ParamCheckRow(
                basis_code=basis_code,
                batch_label=batch_label,
                batch_index=batch_index,
                row_index=row_index,
                cert_index=int(param.get("__cert_index", row_index) or row_index),
                param_name=param_name,
                point_key=_build_point_key(
                    param=param,
                    param_name=param_name,
                    match_value=row_dict["证书匹配项"],
                    point_value=point_value,
                    measure_value=match_value,
                ),
                match_value=row_dict["证书匹配项"],
                point_value=point_value,
                status="ERROR",
                reason=row_reason,
                kb_code="无",
                kb_item="N/A",
                range_text="N/A",
                cert_error=cert_error,
                limit_text=limit_text,
                cert_u=cert_u,
                kb_u="N/A",
                raw_row=row_dict,
            )
        )
    return rows


def _build_review_rows_for_params(
    params: List[Dict[str, Any]],
    *,
    basis_code: str,
    reason: str,
    batch_label: str = "Batch 0",
    batch_index: int = 0,
) -> List[ParamCheckRow]:
    rows: List[ParamCheckRow] = []
    for row_index, param in enumerate(params, 1):
        param_name = _coerce_text(param.get("param_name"), "unknown") or "unknown"
        point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
        condition_text = _extract_param_condition_text(param) or "N/A"
        match_value = _extract_param_measure_value(param)
        cert_u = _extract_param_cert_u(param) or "N/A"
        cert_error = _extract_param_error_value(param) or "N/A"
        limit_text = _extract_param_limit_value(param) or "N/A"
        row_reason = _format_explanation_block([f"`待人工核验` {reason}"])
        row_dict = _build_table_row_dict(
            point_value=point_value,
            param_name=param_name,
            condition_text=condition_text,
            kb_code="无",
            kb_item="N/A",
            match_value=_coerce_text(match_value, "N/A") or "N/A",
            range_text="N/A",
            cert_error=cert_error,
            limit_text=limit_text,
            cert_u=cert_u,
            kb_u="N/A",
            status="REVIEW",
            reason=row_reason,
        )
        rows.append(
            ParamCheckRow(
                basis_code=basis_code,
                batch_label=batch_label,
                batch_index=batch_index,
                row_index=row_index,
                cert_index=int(param.get("__cert_index", row_index) or row_index),
                param_name=param_name,
                point_key=_build_point_key(
                    param=param,
                    param_name=param_name,
                    match_value=row_dict["证书匹配项"],
                    point_value=point_value,
                    measure_value=match_value,
                ),
                match_value=row_dict["证书匹配项"],
                point_value=point_value,
                status="REVIEW",
                reason=row_reason,
                kb_code="无",
                kb_item="N/A",
                range_text="N/A",
                cert_error=cert_error,
                limit_text=limit_text,
                cert_u=cert_u,
                kb_u="N/A",
                raw_row=row_dict,
            )
        )
    return rows


def _build_merged_reason(rows: List[ParamCheckRow], final_status: str, final_rationale: str) -> str:
    basis_states = ", ".join(f"{row.basis_code}:{row.status}" for row in rows)
    lines = [f"`归并结论` {final_rationale}", f"`依据状态` {basis_states}"]

    if final_status == "REVIEW":
        review_notes: List[str] = []

        for row in rows:
            if _coerce_text(row.status).upper() != "REVIEW":
                continue
            reason_text = _coerce_text(row.reason)
            if not reason_text:
                continue
            reason_text = reason_text.replace("<br>", " | ")
            reason_text = re.sub(r"^`[^`]+`\s*", "", reason_text).strip()
            if len(reason_text) > 240:
                reason_text = reason_text[:240].rstrip() + "..."
            review_notes.append(f"{row.basis_code}:{reason_text}")

        if review_notes:
            # 只在 REVIEW 场景展开原始原因，便于人工复核时直接定位根因。
            lines.append("`REVIEW原因` " + "；".join(review_notes))

    return _format_explanation_block(lines)


def _select_representative_row(rows: List[ParamCheckRow], final_status: str) -> ParamCheckRow:
    preferred = [row for row in rows if row.status == final_status]
    return preferred[0] if preferred else rows[0]


def _merge_param_rows(rows: List[ParamCheckRow]) -> List[ParamCheckRow]:
    grouped: Dict[str, List[ParamCheckRow]] = {}
    for row in rows:
        grouped.setdefault(row.point_key, []).append(row)

    merged_rows: List[ParamCheckRow] = []
    for point_key, point_rows in grouped.items():
        ordered_rows = sorted(point_rows, key=lambda item: (item.cert_index, item.basis_code, item.batch_index, item.row_index))
        statuses = {row.status for row in ordered_rows}

        if "PASS" in statuses:
            final_status = "PASS"
            final_rationale = "至少一个依据判定为 PASS，因此最终按 PASS 归并"
        elif "REVIEW" in statuses:
            final_status = "REVIEW"
            final_rationale = "没有 PASS，但存在 REVIEW，因此最终按 REVIEW 归并"
        elif statuses == {"FAIL"}:
            final_status = "FAIL"
            final_rationale = "所有命中的依据均为 FAIL，因此最终按 FAIL 归并"
        elif statuses == {"ERROR"}:
            final_status = "ERROR"
            final_rationale = "所有命中的依据均为 ERROR，因此最终按 ERROR 归并"
        else:
            final_status = "REVIEW"
            final_rationale = "依据结果存在混合异常，无法证明全 FAIL 或明确 PASS，按 REVIEW 兜底"

        representative = _select_representative_row(ordered_rows, final_status)
        merged_reason = _build_merged_reason(ordered_rows, final_status, final_rationale)
        merged_row_dict = dict(representative.raw_row)
        merged_row_dict["判定"] = final_status
        merged_row_dict["说明"] = merged_reason

        merged_rows.append(
            ParamCheckRow(
                basis_code="MERGED",
                batch_label=representative.param_name,
                batch_index=representative.batch_index,
                row_index=representative.row_index,
                cert_index=representative.cert_index,
                param_name=representative.param_name,
                point_key=point_key,
                match_value=representative.match_value,
                point_value=representative.point_value,
                status=final_status,
                reason=merged_reason,
                kb_code=representative.kb_code,
                kb_item=representative.kb_item,
                range_text=representative.range_text,
                cert_error=representative.cert_error,
                limit_text=representative.limit_text,
                cert_u=representative.cert_u,
                kb_u=representative.kb_u,
                raw_row=merged_row_dict,
            )
        )

    return sorted(merged_rows, key=lambda item: (item.cert_index, item.param_name, item.point_key))


def _render_merged_summary_section(
    *,
    criteria_list: List[str],
    instrument_name: str,
    total_params: int,
    total_measurement_points: int,
    merged_rows: List[ParamCheckRow],
) -> List[str]:
    lines = [
        "# 【主结果】多依据参数核验结果汇总",
        "> 这部分是跨依据归并后的最终参数结论；下方的审计与批次明细仅用于追溯和复核。",
        "## 核验范围",
        f"- 仪器: {instrument_name}",
        f"- 依据: {', '.join(criteria_list) if criteria_list else 'N/A'}",
        f"- 参数量: {total_params} 个",
        f"- 总测量点数: {total_measurement_points} 个",
        "",
    ]

    grouped: Dict[str, List[ParamCheckRow]] = {}
    for row in merged_rows:
        grouped.setdefault(row.param_name, []).append(row)

    for param_name, param_rows in grouped.items():
        lines.append(f"### 参数：{param_name}")
        lines.extend(_render_param_rows_table(param_rows))
        lines.append("")

    lines.append("---")
    lines.extend(_render_summary_lines(_summarize_structured_rows(merged_rows), total_measurement_points))
    return lines


def _build_param_check_version_stamp() -> str:
    """构建参数核验运行时版本戳，包含主入口和关键依赖模块。"""
    paths = _runtime_dependency_paths()
    latest_mtime = max((path.stat().st_mtime for path in paths), default=time.time())
    digest = hashlib.sha1()
    for path in sorted(paths):
        digest.update(str(path).encode("utf-8"))
        digest.update(path.read_bytes())
    mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(latest_mtime))
    return f"langchain_app/checks/parameter bundle | files={len(paths)} | latest_mtime={mtime} | sha1={digest.hexdigest()[:10]}"


def collect_certificate_params(cert_root: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    兼容两种证书参数结构：
    1) 新版（行式）：依据参数_中间数据 = [{项目名称, 数据明细{...}}, ...]
    2) 旧版（列式）：参数名作为键，值是列表/对象
    """
    all_params = []
    try:
        row_based = cert_root.get("依据参数_中间数据")
        if row_based is None:
            row_based = cert_root.get("properties", {}).get("依据参数_中间数据")
        if isinstance(row_based, list):
            for row in row_based:
                if not isinstance(row, dict):
                    continue
                project_name = _coerce_text(row.get("项目名称") or row.get("测量值") or row.get("param_name"))
                param_name = project_name.strip()
                detail = row.get("数据明细", {}) or {}
                if not param_name or not isinstance(detail, dict) or not detail:
                    continue
                point = {
                    "param_name": param_name,
                    "项目名称": project_name,
                    "__normalized_fields": row.get("__normalized_fields", {}) if isinstance(row.get("__normalized_fields"), dict) else {},
                    "__parser_meta": row.get("__parser_meta", {}) if isinstance(row.get("__parser_meta"), dict) else {},
                }
                point.update(detail)
                all_params.append(point)
            if all_params:
                return all_params
    except Exception:
        pass
    try:
        props = cert_root["properties"]["证书列表"]["items"]["properties"]
    except KeyError:
        props = cert_root
    param_names = []
    for k in props.keys():
        if k.startswith("依据参数_") and "点位" not in k and "数据明细" not in k:
            param_names.append(k)
    if not param_names:
        for k in props.keys():
            if k.startswith("依据参数_") and "点位" in k:
                base = k.replace("点位", "").rstrip("_")
                if base not in param_names:
                    param_names.append(base)
    if not param_names:
        return []
    max_len = 0
    for base in param_names:
        key = f"{base}_点位"
        if key in props:
            val = props.get(key, [])
            if isinstance(val, list):
                max_len = max(max_len, len(val))
    if max_len == 0:
        max_len = 1
    for i in range(max_len):
        point = {}
        for base in param_names:
            short_name = base.replace("依据参数_", "")
            val = None
            for suffix in ["", "_点位", "_值", "_误差", "_不确定度"]:
                key = f"{base}{suffix}"
                if key in props:
                    arr = props.get(key, [])
                    if isinstance(arr, list) and i < len(arr):
                        val = arr[i]
                        break
                    elif arr:
                        val = arr
                        break
            if val is not None:
                point[short_name] = val
            point["param_name"] = short_name
        if point:
            all_params.append(point)
    return all_params


def _unique_param_names(params: List[Dict]) -> List[str]:
    """获取唯一参数名列表"""
    seen = set()
    names = []
    for p in params:
        n = p.get("param_name", "unknown")
        if n not in seen:
            seen.add(n)
            names.append(n)
    return names


def _collect_param_tables(batch_contents: List[str], batch_expected_params: Dict[int, List[str]]) -> Dict[str, List[str]]:
    """收集参数表格"""
    param_to_table = {}
    for content in batch_contents:
        if not content or "|" not in content:
            continue
        lines = content.splitlines()
        current_param = None
        current_table = []
        in_table = False
        for line in lines:
            if line.startswith("### 参数："):
                if current_param and current_table:
                    if current_param not in param_to_table:
                        param_to_table[current_param] = []
                    param_to_table[current_param].extend(current_table)
                current_param = line.replace("### 参数：", "").strip()
                current_table = []
                continue
            if line.startswith("|"):
                if not in_table:
                    in_table = True
                current_table.append(line)
            elif in_table:
                in_table = False
        if current_param and current_table:
            if current_param not in param_to_table:
                param_to_table[current_param] = []
                param_to_table[current_param].extend(current_table)
    return param_to_table


def _extract_detail_table_lines(batch_md: str) -> List[str]:
    """从单个批次报告中提取参数明细表格行。

    当前 batch 报告的结构是:
    - 章节标题: ``## 参数核验详情``
    - 紧接着一张 Markdown 表
    - 后面可能还有空行或其他内容

    这个 helper 只提取该详情表，避免把其他汇总表或说明段落算进统计。
    """
    if not batch_md:
        return []

    lines = batch_md.splitlines()
    start_idx = None
    for idx, line in enumerate(lines):
        if "## 参数核验详情" in line:
            start_idx = idx + 1
            break

    if start_idx is None:
        return []

    table_lines: List[str] = []
    in_table = False
    for line in lines[start_idx:]:
        stripped = line.strip()
        if stripped.startswith("|"):
            in_table = True
            table_lines.append(line)
            continue
        if in_table:
            break

    return table_lines


def _summarize_table_statuses(table_lines: List[str]) -> Dict[str, int]:
    """统计表格状态"""
    result = {
        "pass": 0,
        "fail": 0,
        "total": 0,
        "kb_missing_fail": 0,
        "kb_missing_review": 0,
        "real_fail": 0,
        "review": 0,
    }
    if not table_lines:
        return result
    in_table = False
    idx_judge = None
    idx_note = None
    header_cols = []

    def split_row(line: str) -> List[str]:
        raw = line.strip()
        if raw.startswith("|"):
            raw = raw[1:]
        if raw.endswith("|"):
            raw = raw[:-1]
        return [c.strip() for c in raw.split("|")]

    for line in table_lines:
        if line.strip().startswith("|") and "判定" in line:
            in_table = True
            header_cols = split_row(line)

            def find_idx(name: str):
                try:
                    return header_cols.index(name)
                except ValueError:
                    return None

            idx_judge = find_idx("判定")
            idx_note = find_idx("说明")
            continue
        if in_table and re.match(r"^\s*\|\s*-{2,}", line):
            continue
        if in_table and line.strip().startswith("|") and idx_judge is not None:
            cols = split_row(line)
            if len(cols) <= idx_judge:
                continue
            judge = cols[idx_judge].strip().upper()
            note = cols[idx_note].strip() if (idx_note is not None and idx_note < len(cols)) else ""
            result["total"] += 1
            if "PASS" in judge:
                result["pass"] += 1
            elif "FAIL" in judge:
                if "KB无对应参数" in note or "KB未覆盖" in note:
                    result["review"] += 1
                    result["kb_missing_review"] += 1
                else:
                    result["fail"] += 1
                    result["real_fail"] += 1
            elif "REVIEW" in judge:
                result["review"] += 1
                if "KB无对应参数" in note or "KB未覆盖" in note:
                    result["kb_missing_review"] += 1
            continue
        if in_table and not line.strip().startswith("|"):
            in_table = False
    return result


def run_agentic_batch(
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
    batch_params: List[Dict],
    kb_items: List[Dict],
    instrument: str,
    criterion: str,
    cfg: Any,
    batch_index: int,
) -> BatchExecutionResult:
    """
    运行单个批次的 Agentic 核验
    """
    client = llm_client
    report = VerificationReport()
    report.set_header(
        source_name=criterion,
        model=getattr(cfg, "model", ""),
        temperature=getattr(cfg, "temperature", 0.0),
        topk=getattr(cfg, "topk", 3),
    )

    report.add_section("## 参数核验详情")
    report.add_section("")
    report.add_section("| " + " | ".join(PARAM_RESULT_TABLE_HEADER) + " |")
    report.add_section("| " + " | ".join(["---"] * len(PARAM_RESULT_TABLE_HEADER)) + " |")

    rows: List[ParamCheckRow] = []
    planner_traces: List[Dict[str, Any]] = []

    for idx, param in enumerate(batch_params, 1):
        param_name = param.get("param_name", "unknown")
        point_text = str(param)
        point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
        condition_text = _extract_param_condition_text(param) or "N/A"
        measure_val = _extract_param_measure_value(param)
        reference_val = _extract_param_reference_value(param)
        error_val = _extract_param_error_value(param)
        cert_u = _extract_param_cert_u(param)
        # 语义层不再依赖自由文本抢 token，结构化数值优先。
        selection_context = " ".join(
            part
            for part in [
                f"点位:{point_value}" if point_value and point_value != "N/A" else "",
                f"测量值:{measure_val}" if measure_val else "",
                f"标准值:{reference_val}" if reference_val else "",
                f"误差:{error_val}" if error_val else "",
                point_text,
            ]
            if part
        ).strip()
        reference_point_hz = _extract_frequency_hz_from_text(selection_context) if _is_reference_frequency_param(param_name, selection_context, cert_u) else None

        # 选择依据
        selection_result = None
        try:
            selection_result = select_basis_with_audit(
                param_name=param_name,
                point_text=selection_context,
                cert_u=cert_u,
                kb_entries=kb_items,
                basis_code=criterion,
                section_label=param_name,
                measure_value=measure_val,
                reference_value=reference_val,
                error_value=error_val,
                point_value=point_value if point_value != "N/A" else "",
            )
            selected_candidate = selection_result.selected_candidate
            selected_kb = selection_result.selected[0] if selection_result.selected else None
        except Exception:
            selected_candidate = None
            selected_kb = None
            selection_result = None

        normalized_fields = _normalized_fields_for_llm(param)
        parser_meta = _get_parser_meta(param)
        planner_execution = _run_parameter_planner(
            llm_client=client,
            llm_client_error=llm_client_error,
            cfg=cfg,
            criterion=criterion,
            batch_index=batch_index,
            param=param,
            param_name=param_name,
            selection_result=selection_result,
            kb_items=kb_items,
            point_blob=point_text,
            selection_context=selection_context,
            normalized_fields=normalized_fields,
            parser_meta=parser_meta,
            measure_val=measure_val,
            reference_val=reference_val,
            error_val=error_val,
            point_value=point_value,
        )
        selection_result = planner_execution.selection_result
        selected_candidate = planner_execution.selected_candidate
        selected_kb = planner_execution.selected_kb
        active_selection_context = planner_execution.selection_context or selection_context
        planner_note = planner_execution.note
        if planner_execution.trace:
            planner_traces.append(planner_execution.trace)

        if selected_candidate and reference_point_hz is not None:
            if not _candidate_matches_frequency_point(active_selection_context, selected_candidate.source or {}):
                selected_candidate = None
                selected_kb = None
        elif selected_kb and reference_point_hz is not None:
            if not _candidate_matches_frequency_point(active_selection_context, selected_kb.source or {}):
                selected_kb = None

        allow_fallback = not extract_basis_code(criterion)
        if selected_kb is None and allow_fallback:
            fallback_entry = _fallback_select_kb_entry(
                param_name=param_name,
                measure_val=measure_val,
                error_val=error_val,
                cert_u=cert_u,
                kb_items=kb_items,
            )
            if fallback_entry and (reference_point_hz is None or _candidate_matches_frequency_point(selection_context, fallback_entry)):
                selected_kb = KbCapability(
                    measured=str(fallback_entry.get("measured", "") or ""),
                    capability_target="fallback",
                    primary_quantity="unknown",
                    result_quantity="unknown",
                    condition_axis=None,
                    uncertainty_kind="UNKNOWN",
                    source=fallback_entry,
                )
                selected_candidate = None

        if selected_kb:
            kb_source = selected_candidate.source if selected_candidate is not None else (selected_kb.source or {})
            kb_range = _coerce_text(kb_source.get("measure_range_text")) or "N/A"
            kb_error = _extract_kb_error_limit(kb_source)
            kb_u = _format_uncertainty_text(kb_source.get("uncertainty"))
            kb_code = _coerce_text(kb_source.get("file_code"), "N/A") or "N/A"
            kb_measured = _format_kb_measured_display(
                kb_source.get("measured"),
                kb_range,
                selected_kb.capability_target if selected_kb else "",
            )
            display_limit = _extract_param_limit_value(param) or kb_error
            limit_for_check = display_limit
            range_probe_value = _resolve_range_probe_value(selected_kb, measure_val, error_val)
            uncertainty_probe_value = _resolve_uncertainty_probe_value(param, measure_val, error_val)

            # 验证
            if _is_input_sensitivity_match_item(kb_measured, kb_range):
                range_result = _verify_input_sensitivity_composite_range(
                    measure_val,
                    error_val,
                    kb_range,
                )
            else:
                range_result = json.loads(verify_range_logic(range_probe_value, kb_range, selected_candidate=selected_candidate))
            error_result = json.loads(verify_error_logic(error_val, limit_for_check, measure_val))
            u_result = json.loads(verify_uncertainty_logic(uncertainty_probe_value, cert_u, kb_u))

            # 综合判定
            statuses = {
                range_result.get("status"),
                error_result.get("status"),
                u_result.get("status"),
            }
            if "FAIL" in statuses:
                status = "FAIL"
            elif "REVIEW" in statuses:
                status = "REVIEW"
            else:
                status = "PASS"

            notes = []
            cert_point = selection_result.cert_point if selection_result is not None else None
            if cert_point is not None:
                notes.append(f"`semantic_target` {getattr(cert_point, 'semantic_target', 'unknown') or 'unknown'}")
                notes.append(f"`axis_family` {getattr(cert_point, 'axis_family', 'N/A') or 'N/A'}")
                notes.append(
                    "`axis_value` "
                    + _format_normalized_axis_value(
                        getattr(cert_point, "axis_value", None),
                        getattr(cert_point, "axis_family", None),
                    )
                )
            if selected_candidate is not None:
                notes.append(f"`selected_candidate_id` {selected_candidate.candidate_id}")
                notes.append(f"`原始KB范围` {kb_range}")
                axis_value_label, axis_band_label = _audit_axis_labels_for_candidate(selected_candidate)
                notes.append(
                    axis_value_label
                    + _format_cert_axis_for_candidate(
                        selected_candidate,
                        measure_val,
                        reference_val,
                        point_value,
                        selection_context,
                    )
                )
                if reference_val and reference_val != measure_val:
                    notes.append(f"`参考值` {_coerce_text(reference_val)}")
                notes.append(
                    f"{axis_band_label}{_format_candidate_band_summary(selected_candidate)}"
                )
            if range_result.get("reason"):
                notes.append(f"`范围判定` {range_result.get('reason')}")
            if error_result.get("reason"):
                notes.append(f"`误差判定` {error_result.get('reason')}")
            if uncertainty_probe_value and uncertainty_probe_value != measure_val:
                notes.append(f"`不确定度基准` 解析器标记 unit_inherited，按结果列 {uncertainty_probe_value} 核验")
            if u_result.get("reason"):
                notes.append(f"`不确定度判定` {u_result.get('reason')}")
            if u_result.get("conversion_summary"):
                notes.append(f"`不确定度换算` {u_result.get('conversion_summary')}")
            if planner_note:
                notes.append(planner_note)

            match_value = _coerce_text(measure_val, "N/A") or "N/A"
            explanation = _format_explanation_block(notes)
            row_dict = _build_table_row_dict(
                point_value=point_value,
                param_name=param_name,
                condition_text=condition_text,
                kb_code=kb_code,
                kb_item=kb_measured,
                match_value=match_value,
                range_text=kb_range,
                cert_error=_coerce_text(error_val, "N/A") or "N/A",
                limit_text=display_limit,
                cert_u=cert_u or "N/A",
                kb_u=kb_u,
                status=status,
                reason=explanation,
            )
        else:
            review_reason = "KB无对应参数 -> 待人工核验"
            try:
                audit = selection_result.audit
                cert_point = selection_result.cert_point if selection_result is not None else None
                reason_parts = []
                if cert_point is not None:
                    reason_parts.append(f"`semantic_target` {getattr(cert_point, 'semantic_target', 'unknown') or 'unknown'}")
                    reason_parts.append(f"`axis_family` {getattr(cert_point, 'axis_family', 'N/A') or 'N/A'}")
                    reason_parts.append(
                        "`axis_value` "
                        + _format_normalized_axis_value(
                            getattr(cert_point, "axis_value", None),
                            getattr(cert_point, "axis_family", None),
                        )
                    )
                    if getattr(cert_point, "normalization_notes", None):
                        reason_parts.append(
                            "`归一化诊断` " + "; ".join(getattr(cert_point, "normalization_notes"))
                        )
                if audit.rationale:
                    reason_parts.append(f"`待人工核验` {audit.rationale}")
                if audit.basis_candidates:
                    reason_parts.append(f"`同规程候选` {', '.join(audit.basis_candidates[:5])}")
                if audit.ranked_candidates:
                    reason_parts.append(f"`排序候选` {', '.join(audit.ranked_candidates[:5])}")
                if planner_note:
                    reason_parts.append(planner_note)
                if reason_parts:
                    review_reason = _format_explanation_block(reason_parts)
            except Exception:
                pass
            row_dict = _build_table_row_dict(
                point_value=point_value,
                param_name=param_name,
                condition_text=condition_text,
                kb_code="无",
                kb_item="N/A",
                match_value=_coerce_text(measure_val, "N/A") or "N/A",
                range_text="N/A",
                cert_error=_coerce_text(error_val, "N/A") or "N/A",
                limit_text=_extract_param_limit_value(param) or "N/A",
                cert_u=cert_u or "N/A",
                kb_u="N/A",
                status="REVIEW",
                reason=_format_explanation_block([review_reason]),
            )

        planner_summary = dict(getattr(getattr(selection_result, "audit", None), "planner_summary", {}) or {})
        if planner_summary:
            row_dict.update(
                {
                    "planner_mode": _coerce_text(planner_summary.get("planner_mode"), "shadow") or "shadow",
                    "planner_action": _coerce_text(planner_summary.get("planner_action"), "abstain") or "abstain",
                    "planner_semantic_target": _coerce_text(planner_summary.get("planner_semantic_target"), ""),
                    "planner_candidate_ids": list(planner_summary.get("planner_candidate_ids") or []),
                    "planner_confidence": planner_summary.get("planner_confidence"),
                    "planner_reason": _coerce_text(planner_summary.get("planner_reason"), ""),
                }
            )

        rows.append(
            ParamCheckRow(
                basis_code=criterion,
                batch_label=f"Batch {batch_index}",
                batch_index=batch_index,
                row_index=idx,
                cert_index=int(param.get("__cert_index", idx) or idx),
                param_name=param_name,
                point_key=_build_point_key(
                    param=param,
                    param_name=param_name,
                    match_value=row_dict["证书匹配项"],
                    point_value=point_value,
                    measure_value=measure_val,
                ),
                match_value=row_dict["证书匹配项"],
                point_value=point_value,
                status=row_dict["判定"],
                reason=row_dict["说明"],
                kb_code=row_dict["KB编号"],
                kb_item=row_dict["KB条目"],
                range_text=row_dict["范围"],
                cert_error=row_dict["证书误差"],
                limit_text=row_dict["允许误差"],
                cert_u=row_dict["证书U"],
                kb_u=row_dict["KB_U"],
                raw_row=row_dict,
            )
        )
        report.add_section(_row_to_markdown_line(idx, rows[-1]))

    return BatchExecutionResult(markdown=report.render(), rows=rows, planner_traces=planner_traces)


def check_parameters(
    json_file: str,
    cfg: Optional[AppConfig] = None,
    stop_event=None,
    embedder_obj=None,
    llm_client: Optional[LLMClient] = None,
) -> str:
    """
    参数与不确定度核验主入口（与原始函数兼容）

    Args:
        json_file: JSON 文件路径
        cfg: 配置对象
        stop_event: 停止事件
        embedder_obj: 嵌入模型对象

    Returns:
        核验报告（Markdown 格式）
    """
    _refresh_runtime_dependency_bindings()
    cfg = coerce_app_config(cfg)

    # 初始刹车检查
    if stop_event and stop_event.is_set():
        print("[ParamCheck] 任务在初始化阶段被终止")
        return "[警告] 核验任务已由用户在初始化阶段取消。"

    # 读取 JSON
    with open(json_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    try:
        root = data["properties"]["证书列表"]["items"]["properties"]
    except KeyError:
        root = data

    instrument_name = root.get("INSTRUMENT_NAME") or root.get("仪器名称") or "N/A"
    criteria_list = root.get("校准依据", []) or ["N/A"]
    if isinstance(criteria_list, str):
        criteria_list = [criteria_list]
    elif not isinstance(criteria_list, list):
        criteria_list = [str(criteria_list)]
    all_cert_params = collect_certificate_params(data)
    for cert_index, param in enumerate(all_cert_params, 1):
        if isinstance(param, dict):
            param["__cert_index"] = cert_index

    print(f"[证书] {json_file}")
    print(f"[参数量] {len(all_cert_params)}")
    print(f"[配置] TopK={cfg.topk}, MaxWorkers={cfg.max_workers}")

    # 初始化资源
    client = llm_client
    if client is None:
        try:
            client = LLMClient(config=cfg)
            llm_client_error: Optional[Dict[str, str]] = None
        except Exception as exc:
            details = describe_llm_exception(exc, default_stage="client_init")
            client = None
            llm_client_error = {
                "error_stage": details["error_stage"],
                "error_code": details["error_code"],
                "error_message": f"{details['error_type']}({details['error_message']})",
            }
            logger.warning(
                "LLM client init failed stage=%s code=%s",
                details["error_stage"],
                details["error_code"],
            )
    else:
        llm_client_error = None

    param_groups: Dict[str, List[Dict[str, Any]]] = {}
    for param in all_cert_params:
        param_name = param.get("param_name", "unknown")
        param_groups.setdefault(param_name, []).append(param)

    batches: List[List[Dict[str, Any]]] = []
    batch_param_names_map: Dict[int, List[str]] = {}
    current_batch: List[Dict[str, Any]] = []
    for param_name, points in param_groups.items():
        if current_batch and len(current_batch) + len(points) > cfg.batch_size:
            batches.append(current_batch)
            batch_param_names_map[len(batches)] = _unique_param_names(current_batch)
            current_batch = []
        current_batch.extend(points)
    if current_batch:
        batches.append(current_batch)
        batch_param_names_map[len(batches)] = _unique_param_names(current_batch)

    total_params = len(param_groups)
    total_measurement_points = len(all_cert_params)

    report_lines = [
        "# CNAS 智能核验报告 (LangGraph Edition)",
        f"- 证书编号: {root.get('证书编号', 'N/A')}",
        f"- 仪器: {instrument_name}",
        f"- 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 参数核验版本: {_build_param_check_version_stamp()}",
        ""
    ]

    document_review_reason = _resolve_document_parameter_review_reason(data, all_cert_params)
    if document_review_reason:
        report_lines.insert(
            len(report_lines) - 1,
            f"- 参数核验策略: 已降级为人工核验（{document_review_reason}）",
        )

    basis_preview_sections: List[str] = []
    basis_audit_sections: List[str] = []
    all_basis_rows: List[ParamCheckRow] = []
    all_planner_traces: List[Dict[str, Any]] = []

    def _append_audit_section(section_text: str) -> None:
        basis_audit_sections.append(section_text)

    if document_review_reason:
        for criterion in criteria_list:
            criterion_rows = _build_review_rows_for_params(
                all_cert_params,
                basis_code=criterion,
                reason=document_review_reason,
            )
            basis_preview_sections.append(
                "\n".join(
                    _render_basis_preview_section(
                        criterion,
                        {
                            0: (
                                "### [人工核验] 参数自动核验已跳过\n"
                                f"- 证书依据: {criterion}\n"
                                f"- 原因: {document_review_reason}\n"
                                "- 处理建议: 请人工复核该文档的参数表后再决定是否重新触发自动核验。"
                            )
                        },
                    )
                )
            )
            _append_audit_section(
                "\n".join(
                    _render_basis_audit_section(
                        criterion=criterion,
                        instrument_name=instrument_name,
                        total_params=total_params,
                        total_measurement_points=total_measurement_points,
                        rows=criterion_rows,
                    )
                )
            )
            all_basis_rows.extend(criterion_rows)

        merged_rows = _merge_param_rows(all_basis_rows)
        if report_lines and report_lines[-1] != "":
            report_lines.append("")
        report_lines.extend(
            _render_merged_summary_section(
                criteria_list=criteria_list,
                instrument_name=instrument_name,
                total_params=total_params,
                total_measurement_points=total_measurement_points,
                merged_rows=merged_rows,
            )
        )

        if basis_audit_sections:
            report_lines.append("")
            report_lines.append("---")
            report_lines.append("")
            report_lines.append("## 依据级明细")
            report_lines.append("")
            for index, section in enumerate(basis_audit_sections, 1):
                if index > 1:
                    report_lines.append("---")
                    report_lines.append("")
                report_lines.append(section)
                report_lines.append("")

        if basis_preview_sections:
            report_lines.append("")
            report_lines.append("---")
            report_lines.append("")
            report_lines.append("# [预览] 各依据 Batch 详细报告")
            report_lines.append("")
            for index, section in enumerate(basis_preview_sections, 1):
                if index > 1:
                    report_lines.append("---")
                    report_lines.append("")
                report_lines.append(section)
                report_lines.append("")

        return "\n".join(report_lines)

    # 按依据循环
    for criterion in criteria_list:
        # 循环间刹车检查
        if stop_event and stop_event.is_set():
            return "[警告] 核验任务已由用户手动终止。"

        # 检索知识库
        global LAST_QUERY_ERROR
        LAST_QUERY_ERROR = None
        results_map: Dict[int, str] = {}
        criterion_rows: List[ParamCheckRow] = []

        try:
            kb_raw_items = search_calibration_data(
                query=criterion,
                cfg=cfg,
                topk=cfg.topk,
                instrument_name=instrument_name,
                embedder_obj=embedder_obj,
            )
        except Exception as e:
            LAST_QUERY_ERROR = str(e)
            kb_raw_items = []

        kb_items = [
            parse_kb_entry(item.get("文档内容", ""), item.get("metadata", {}))
            for item in kb_raw_items
        ]

        if LAST_QUERY_ERROR:
            reason = (
                "知识库访问失败，无法判定该依据下的参数结果；"
                f"索引诊断信息: {LAST_QUERY_ERROR}"
            )
            criterion_rows.extend(
                _build_error_rows_for_params(all_cert_params, basis_code=criterion, reason=reason)
            )
            results_map[0] = (
                "### 核验终止（知识库访问失败）\n"
                f"- 证书依据: {criterion}\n"
                "- 结果: 参数核验所需的向量库无法正常访问，当前不是“无匹配数据”，而是“索引读取失败”。\n"
                f"- 诊断信息: {LAST_QUERY_ERROR}\n"
                f"- 处理建议: 请检查/重建 `{cfg.cnas_db_dir}` 下的向量库索引后再重试。"
            )
            _append_audit_section(
                "\n".join(
                    _render_basis_audit_section(
                        criterion=criterion,
                        instrument_name=instrument_name,
                        total_params=total_params,
                        total_measurement_points=total_measurement_points,
                        rows=criterion_rows,
                    )
                )
            )
            basis_preview_sections.append("\n".join(_render_basis_preview_section(criterion, results_map)))
            all_basis_rows.extend(criterion_rows)
            continue

        # 依据一致性检查
        basis_code = extract_basis_code(criterion)
        basis_code_norm = norm_code(basis_code) if basis_code else None

        if basis_code_norm:
            def _entry_basis_candidates(item: Dict[str, Any]) -> List[str]:
                return [
                    str(item.get("file_code", "") or ""),
                    str(item.get("FILE_CODE", "") or ""),
                    str(item.get("standard_name", "") or ""),
                    str(item.get("FILE_NAME", "") or ""),
                    str(item.get("渚濇嵁鍚嶇О", "") or ""),
                    str(item.get("鏍″噯渚濇嵁", "") or ""),
                ]

            kb_items_same_basis = [
                it for it in kb_items
                if any(norm_code(candidate) == basis_code_norm for candidate in _entry_basis_candidates(it))
            ]

            if not kb_items_same_basis:
                for it in kb_items:
                    std_name = it.get("standard_name", "") or it.get("FILE_NAME", "") or it.get("渚濇嵁鍚嶇О", "") or it.get("鏍″噯渚濇嵁", "")
                    m2 = re.search(r"\b(JJ[GF]|GJB)\s*(\d+)(?:\s*-\s*\d{4})?\b", std_name, re.IGNORECASE)
                    if m2:
                        picked = f"{m2.group(1).upper()} {m2.group(2)}"
                        if norm_code(picked) == basis_code_norm:
                            kb_items_same_basis.append(it)

            if not kb_items_same_basis:
                reason = (
                    f"知识库中找不到与规程 {basis_code} 一致的条目，"
                    "因此该依据下全部参数按 ERROR 记录"
                )
                criterion_rows.extend(
                    _build_error_rows_for_params(all_cert_params, basis_code=criterion, reason=reason)
                )
                results_map[0] = (
                    "### [错误] 核验终止（依据一致性失败）\n"
                    f"- 证书依据: {criterion}\n"
                    f"- 提取规程代号: {basis_code}\n"
                    f"- 结果: 知识库中找不到与该规程一致的条目，因此跳过核验并返回 ERROR。\n"
                    f"- 处理建议: 请补充/导入 {basis_code} 对应的 KB 条目后再核验。"
                )
                _append_audit_section(
                    "\n".join(
                        _render_basis_audit_section(
                            criterion=criterion,
                            instrument_name=instrument_name,
                            total_params=total_params,
                            total_measurement_points=total_measurement_points,
                            rows=criterion_rows,
                        )
                    )
                )
                basis_preview_sections.append("\n".join(_render_basis_preview_section(criterion, results_map)))
                all_basis_rows.extend(criterion_rows)
                continue

            kb_items = kb_items_same_basis
        else:
            reason = "无法从依据中解析 JJG/JJF 规程代号，因此该依据下全部参数按 ERROR 记录"
            criterion_rows.extend(
                _build_error_rows_for_params(all_cert_params, basis_code=criterion, reason=reason)
            )
            results_map[0] = (
                "### [错误] 核验终止（依据代号无法解析）\n"
                f"- 证书依据: {criterion}\n"
                "- 结果: 无法从依据中解析 JJG/JJF 规程代号，系统不允许跨规程自动核验，因此返回 ERROR。"
            )
            _append_audit_section(
                "\n".join(
                    _render_basis_audit_section(
                        criterion=criterion,
                        instrument_name=instrument_name,
                        total_params=total_params,
                        total_measurement_points=total_measurement_points,
                        rows=criterion_rows,
                    )
                )
            )
            basis_preview_sections.append("\n".join(_render_basis_preview_section(criterion, results_map)))
            all_basis_rows.extend(criterion_rows)
            continue

        # 打印检索结果预览
        if kb_items:
            print("\n" + "=" * 60)
            preview_count = min(len(kb_items), 10)
            print(f"[预览] [Preview] 检索到的知识库内容（预览 {preview_count} 条，实际核验使用全部 {len(kb_items)} 条）:")
            print(f"   依据: {criterion}")
            print("-" * 60)
            for i, item in enumerate(kb_items[:preview_count], 1):
                std = item.get('file_code', 'N/A')
                measured = item.get('measured', 'N/A')
                rng = item.get('measure_range_text', '-')
                if len(rng) > 50:
                    rng = rng[:47] + "..."
                print(f"  {i:02d}. [{std}] {measured} | 范围: {rng}")
            if len(kb_items) > preview_count:
                print(f"  ... 其余 {len(kb_items) - preview_count} 条未在控制台展开，但已纳入后续核验。")
            print("=" * 60 + "\n")
        else:
            print(f"\n[警告] [Warning] 未检索到关于 '{criterion}' 的知识库条目！\n")

        total_batches = len(batches)
        if total_batches == 0:
            results_map[0] = "> 无可核验参数"
            _append_audit_section(
                "\n".join(
                    _render_basis_audit_section(
                        criterion=criterion,
                        instrument_name=instrument_name,
                        total_params=total_params,
                        total_measurement_points=total_measurement_points,
                        rows=criterion_rows,
                    )
                )
            )
            basis_preview_sections.append("\n".join(_render_basis_preview_section(criterion, results_map)))
            continue

        # 动态调整线程池大小
        max_w = cfg.max_workers
        if max_w > 5:
            max_w = min(max_w, 5)
            print(f"[警告] 自动优化线程数：从 {cfg.max_workers} 减少到 5，避免API限流")

        print(f"[启动] 启动并发处理: 共 {total_batches} 个批次，线程数: {max_w}")
        print(f"📊 参数分组: {list(param_groups.keys())}")

        batch_start_time = [time.time() for _ in range(total_batches + 1)]
        batch_rows_map: Dict[int, List[ParamCheckRow]] = {}
        with ThreadPoolExecutor(max_workers=max_w) as executor:
            future_to_context: Dict[Any, Tuple[int, List[Dict[str, Any]]]] = {}

            for idx, batch in enumerate(batches):
                batch_start_time[idx + 1] = time.time()
                if stop_event and stop_event.is_set():
                    break

                future = executor.submit(
                    run_agentic_batch,
                    client,
                    llm_client_error,
                    batch,
                    kb_items,
                    instrument_name,
                    criterion,
                    cfg,
                    idx + 1,
                )
                future_to_context[future] = (idx + 1, batch)

            try:
                for future in as_completed(future_to_context):
                    if stop_event and stop_event.is_set():
                        print("[ParamCheck] 接到终止指令，正在强制清理线程池...")
                        executor.shutdown(wait=False, cancel_futures=True)
                        return "[警告] 核验任务已由用户手动终止 (并发阶段)。"

                    idx, batch = future_to_context[future]
                    try:
                        start_time = batch_start_time[idx]
                        batch_result = future.result(timeout=600)
                        duration = time.time() - start_time

                        content = batch_result.markdown
                        content = enforce_kb_missing_fail(content)
                        content = enforce_uncertainty_by_tool(content)
                        content = enforce_batch_summary_from_table(
                            content,
                            expected_param_names=batch_param_names_map.get(idx, []),
                        )

                        results_map[idx] = content
                        batch_rows_map[idx] = batch_result.rows
                        if batch_result.planner_traces:
                            all_planner_traces.extend(batch_result.planner_traces)
                        print(f"   [完成] Batch {idx}/{total_batches} 完成 ({duration:.1f}s)")
                    except Exception as e:
                        error_msg = f"> 🚨 Batch {idx} 失败：{e}"
                        print(error_msg)
                        results_map[idx] = error_msg
                        batch_rows_map[idx] = _build_error_rows_for_params(
                            batch,
                            basis_code=criterion,
                            reason=f"Batch {idx} 失败: {e}",
                            batch_label=f"Batch {idx}",
                            batch_index=idx,
                        )

            except Exception as e:
                print(f"[错误] 线程池异常: {e}")

        # 再次检查，防止组装报告时浪费时间
        if stop_event and stop_event.is_set():
            return "[警告] 任务已终止"

        for i in range(1, total_batches + 1):
            if i not in results_map:
                results_map[i] = "> 任务被取消或执行异常"
            if i not in batch_rows_map:
                batch_rows_map[i] = _build_error_rows_for_params(
                    batches[i - 1],
                    basis_code=criterion,
                    reason=f"Batch {i} 未返回结果",
                    batch_label=f"Batch {i}",
                    batch_index=i,
                )
            criterion_rows.extend(batch_rows_map[i])

        _append_audit_section(
            "\n".join(
                _render_basis_audit_section(
                    criterion=criterion,
                    instrument_name=instrument_name,
                    total_params=total_params,
                    total_measurement_points=total_measurement_points,
                    rows=criterion_rows,
                )
            )
        )
        basis_preview_sections.append("\n".join(_render_basis_preview_section(criterion, results_map)))
        all_basis_rows.extend(criterion_rows)

    merged_rows = _merge_param_rows(all_basis_rows)
    if report_lines and report_lines[-1] != "":
        report_lines.append("")
    report_lines.extend(
        _render_merged_summary_section(
            criteria_list=criteria_list,
            instrument_name=instrument_name,
            total_params=total_params,
            total_measurement_points=total_measurement_points,
            merged_rows=merged_rows,
        )
    )

    if basis_audit_sections:
        report_lines.append("")
        report_lines.append("---")
        report_lines.append("")
        report_lines.append("## 依据级明细")
        report_lines.append("")
        for index, section in enumerate(basis_audit_sections, 1):
            if index > 1:
                report_lines.append("---")
                report_lines.append("")
            report_lines.append(section)
            report_lines.append("")

    if basis_preview_sections:
        report_lines.append("")
        report_lines.append("---")
        report_lines.append("")
        report_lines.append("# [预览] 各依据 Batch 详细报告")
        report_lines.append("")
        for index, section in enumerate(basis_preview_sections, 1):
            if index > 1:
                report_lines.append("---")
                report_lines.append("")
                report_lines.append(section)
                report_lines.append("")

    try:
        _write_planner_trace_sidecar(json_file=json_file, cfg=cfg, traces=all_planner_traces)
    except Exception as exc:
        print(f"[Planner] sidecar trace write failed: {exc}")

    return "\n".join(report_lines)


# ==================== 兼容旧接口 ====================

def parameter_check_wrapper(json_path: str, config):
    """
    兼容性函数，用于直接调用参数与不确定度核验

    Args:
        json_path: JSON 文件路径
        config: 配置对象（原始 AppConfig）

    Returns:
        核验报告
    """
    return check_parameters(json_path, config)


# 为了保持与原始函数名的兼容
def run_llm_mode(
    json_file: str,
    cfg,
    stop_event=None,
    embedder_obj=None,
    llm_client: Optional[LLMClient] = None,
) -> str:
    """
    与原始 param_check.py 中 run_llm_mode 函数兼容的包装函数
    """
    return check_parameters(json_file, cfg, stop_event, embedder_obj, llm_client=llm_client)
