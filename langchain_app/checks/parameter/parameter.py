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
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

# 本地导入
from langchain_app.utils import get_app_config, AppConfig, coerce_app_config
from langchain_app.core import LLMClient, VerificationReport
from langchain_app.core.llm_client import describe_llm_exception
from langchain_app.retrieval.types import DiagnosticCode
from .parsing import parser_core as _parser_core_module
from .parsing import parser_domain as _parser_domain_module
from .knowledge import retrieval as _retrieval_module
from .knowledge import semantic as _semantic_module
from .knowledge import rules as _rules_module
from .llm_assist import planner as _planner_module
from .knowledge import selector as _selector_module
from .judgment import validator as _validator_module
from .reporting import reporter as _reporter_module
from .parsing.parser_core import (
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
from .parsing.parser_domain import (
    _parse_frequency_range,
    _parse_frequency_point_list,
    _is_power_unit,
    _is_voltage_unit,
)
from .foundation.contracts import (
    contract_source_header,
    contract_source_value,
    infer_semantic_subtype,
    normalize_parameter_contract,
    subtype_agent_eligible,
    subtype_text_option,
    subtype_comparison_mode,
    subtype_probe_role,
)
from .knowledge.retrieval import (
    search_calibration_data,
    select_best_kb_entries,
    filter_kb_entries,
    parse_kb_entry,
)
from .knowledge.semantic import (
    infer_param_semantics,
    KbCapability,
    select_basis_with_audit,
    semantic_filter_basis_entries,
    _extract_frequency_hz_from_text,
)
from .llm_assist.planner import (
    SemanticAuditorRequestResult,
    assess_replay_improvement,
    parameter_semantic_auditor_candidate_limit,
    parameter_semantic_auditor_confidence_threshold,
    parameter_semantic_auditor_max_calls,
    parameter_semantic_auditor_mode,
    build_candidate_summaries,
    build_raw_field_summary,
    live_mode_allows_takeover,
    model_dump_compat,
    planner_candidate_limit,
    planner_mode,
    request_semantic_auditor_decision,
    PlannerRequestResult,
    request_planner_decision,
    should_trigger_planner,
    validate_semantic_auditor_decision,
    validate_planner_decision,
)
from .knowledge.rules import FALLBACK_SCORE_RULES
from .knowledge.rules import SEMANTIC_RULE_REGISTRY, SEMANTIC_TARGET_WHITELIST
from .judgment.validator import (
    extract_primary_unit_token,
    verify_range_logic,
    verify_error_logic,
    verify_uncertainty_logic,
)
from .reporting.reporter import (
    build_param_table,
    build_batch_summary_table,
    enforce_kb_missing_fail,
    enforce_uncertainty_by_tool,
    enforce_batch_summary_from_table,
    extract_param_names_from_table,
)
from .rule_sets import ParameterRuleContext, resolve_parameter_rule_context
from .rule_sets.adapters import (
    resolve_instrument_parameter_adapter,
    uses_specialized_parameter_path,
)
from .foundation.text_utils import coerce_text as _coerce_text
from .foundation.param_access import (
    _normalize_key_for_match,
    _extract_alias_value,
    _get_detail_mapping,
    _get_normalized_mapping,
    _sanitize_cert_u_text,
    _repair_legacy_reference_oscillator_contract,
    _get_parameter_contract,
    _get_parser_meta,
    _normalize_point_value,
    _is_point_only_value,
)


def _console_safe_text(value: Any, *, encoding: Optional[str] = None) -> str:
    """Return text that can be written to the active Windows console safely.

    Parameter KB entries may legitimately include Unicode superscript exponents
    (for example ``10⁻¹¹``).  A GBK console cannot encode those glyphs; logging
    must never abort the verification after the KB has already been selected.
    """

    text = str(value)
    target_encoding = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(target_encoding)
    except UnicodeEncodeError:
        return text.encode(target_encoding, errors="backslashreplace").decode(target_encoding)
    except LookupError:
        return text
    return text
# 输入灵敏度业务 override 仍在主流程内联调用；其余 input_sensitivity 规则已由
# rule_sets.semantic_rules 派发，无需在此导入。
from .rule_sets.input_sensitivity_rules import (
    _resolve_input_sensitivity_business_override,
)
# reference_oscillator 的探针歧义与范围 override 已由 rule_sets.semantic_rules 派发；
# 此处仅导入主流程仍直接使用的字段探针/识别函数。
from .rule_sets.reference_oscillator_rules import (
    _is_structured_flat_reference_oscillator_param,
    _is_reference_oscillator_param_name,
    _is_plausible_reference_oscillator_frequency,
    _extract_reference_oscillator_frequency_value,
    _is_reference_frequency_param,
    _reference_oscillator_explicit_frequency_probes,
    _is_carrier_frequency_error_capability,
)
from .rule_sets.power_rules import (
    _is_power_like_param_name,
    _looks_like_power_value,
)
from .rule_sets.semantic_rules import RangeEvalContext, evaluate_range
from .parsing.param_fields import (
    _build_measure_context_from_detail,
    _extract_param_condition_text,
    _extract_param_measure_value,
    _header_looks_like_condition_axis,
    _value_looks_like_condition_axis,
    _point_value_can_serve_as_measure,
    _extract_param_reference_value,
    _extract_frequency_token_from_text,
    _extract_param_error_value,
    _extract_param_point_value,
    _looks_like_condition_frequency_value,
    _format_delta_value,
    _derive_power_error_from_point_and_reference,
    _extract_param_limit_value,
    _extract_param_cert_u,
)
from .judgment.probe_resolution import (
    _is_plain_hz_error,
    _is_plain_cert_u_header,
    _resolve_effective_probe_subtype,
    _resolve_uncertainty_probe_value,
    _uncertainty_representation_kind,
    _resolve_uncertainty_comparability,
    _absolute_probe_text,
    _resolve_range_probe_value,
)
from .knowledge.kb_adapter import (
    _candidate_matches_frequency_point,
    _format_kb_measured_display,
    _fallback_select_kb_entry,
    _extract_kb_error_limit,
    _format_uncertainty_text,
    _format_normalized_axis_value,
    _format_candidate_band_summary,
    _audit_axis_labels_for_candidate,
    _format_cert_axis_for_candidate,
)
from .reporting.report_render import (
    _escape_markdown_table_cell,
    _format_explanation_block,
    _format_reason_summary,
    _simplify_review_reason_text,
    _extract_comparison_from_reason,
    _format_scalar_or_interval,
    _summarize_range_check,
    _summarize_error_check,
    _summarize_uncertainty_check,
    _summarize_check_result,
    _summarize_source_anomaly,
    _summarize_semantic_ambiguity,
    _resolve_match_display_value,
    _build_table_row_dict,
    _normalize_review_reason_text,
    _classify_review_reason,
    _render_summary_lines,
    _render_basis_preview_section,
    PARAM_RESULT_TABLE_HEADER,
    _row_evaluation_record,
    _row_review_reason_type,
    _row_anomaly_flags,
    _row_to_markdown_line,
    _render_param_rows_table,
    _resolve_review_reason_type,
    _summarize_structured_rows,
    _render_basis_audit_section,
    _render_merged_summary_section,
)
from .foundation.param_types import (
    EvaluationRecord,
    ParamCheckRow,
    BatchExecutionResult,
    PlannerExecutionResult,
    SemanticAuditorExecutionResult,
    LLMAuditorBudget,
)
from .judgment.evaluation import (
    _evaluate_reference_measure_error_consistency,
    _evaluate_nominal_reference_error_consistency,
    _evaluate_warmup_heading_nominal_frequency_consistency,
    _relative_frequency_cert_u_for_comparison,
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
    _normalize_merge_token,
    _param_signature_payload,
    _build_point_key,
    _normalize_record_anomaly_flags,
    _resolve_structured_review_reason_type,
    _build_evaluation_record,
    _record_to_param_check_row,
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
        "SemanticAuditorRequestResult",
        "build_candidate_summaries",
        "build_raw_field_summary",
        "live_mode_allows_takeover",
        "model_dump_compat",
        "parameter_semantic_auditor_candidate_limit",
        "parameter_semantic_auditor_confidence_threshold",
        "parameter_semantic_auditor_max_calls",
        "parameter_semantic_auditor_mode",
        "planner_candidate_limit",
        "planner_mode",
        "request_semantic_auditor_decision",
        "request_planner_decision",
        "should_trigger_planner",
        "validate_semantic_auditor_decision",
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



# 数据类已抽至 param_types.py，并在文件顶部导入。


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

    边界说明（解耦后）：本快速路径只 reload `_RUNTIME_RELOAD_ORDER` 中的深层
    依赖模块，并把符号重绑定到 parameter.py 自身命名空间。已抽出的同级模块
    （batch / evaluation / report_render / kb_adapter / probe_resolution /
    param_fields / llm_assist.runtime 等）在各自 import 时绑定深层依赖，其内部
    绑定不在本热重载快路径覆盖范围内——对单次正常运行无影响，长驻进程改动这些
    模块需整进程重启方可生效（完整跨模块热重载属独立任务）。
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


# 注：_coerce_text 已移至 text_utils.coerce_text，并在文件顶部以别名导入。


# planner / semantic-auditor 运行时已抽至 llm_assist/runtime.py（Phase 14）。
from .llm_assist.runtime import (
    _normalized_fields_for_llm,
    _write_planner_trace_sidecar,
    _run_parameter_planner,
    _run_parameter_semantic_auditor,
)






# 批处理编排已抽至 batch.py（Phase 15）。
from .reporting.batch import (
    STANDARD_PARAMETER_PARSE_SOURCES,
    _resolve_document_parameter_review_reason,
    _build_error_rows_for_params,
    _build_review_rows_for_params,
    _merge_param_rows,
    collect_certificate_params,
    _unique_param_names,
    run_agentic_batch,
)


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


def _resolve_cnas_scope(response: Any, basis_code_norm: str) -> tuple[str, str]:
    """Classify CNAS scope without confusing an unavailable KB with out-of-scope.

    Returns ``(state, note)`` where state is one of ``in_scope``,
    ``out_of_scope`` or ``unknown``.  Only an ``OK`` retrieval with no same-basis
    hit can prove that a criterion is out of scope.  Empty collections and
    retrieval diagnostics must continue to the parameter-KB path, which will
    render a traceable REVIEW rather than silently skipping the certificate.
    """
    diagnostic = getattr(response, "diagnostic", None)
    code = getattr(diagnostic, "code", None)
    if code is not DiagnosticCode.OK:
        code_value = getattr(code, "value", str(code or "UNKNOWN"))
        message = str(getattr(diagnostic, "message", "") or "")
        return "unknown", f"CNAS 适用范围无法确认 [{code_value}]: {message}".strip()

    for hit in response:
        metadata = getattr(hit, "metadata", {}) or {}
        hit_basis = extract_basis_code(
            str(metadata.get("校准依据", "") or metadata.get("file_code", "") or "")
        )
        if hit_basis and norm_code(hit_basis) == basis_code_norm:
            return "in_scope", ""
    return "out_of_scope", "CNAS 检索正常，但未找到同一规程号的能力记录"


def _filter_non_accredited_criteria(criteria: list, excluded: list) -> tuple[list, list]:
    def matches(criterion: str, entry: str) -> bool:
        if not extract_basis_code(entry) or norm_code(criterion) != norm_code(entry):
            return False
        criterion_year = re.search(r"-\s*(\d{4})\b", str(criterion))
        entry_year = re.search(r"-\s*(\d{4})\b", str(entry))
        return not (criterion_year and entry_year and criterion_year.group(1) != entry_year.group(1))

    eligible = [item for item in criteria if not any(matches(item, entry) for entry in excluded)]
    return eligible, [item for item in criteria if item not in eligible]


def _feedback_document_key(data: Dict[str, Any], root: Dict[str, Any], json_file: str) -> str:
    provenance = data.get("__parse_provenance", {}) if isinstance(data, dict) else {}
    source = provenance.get("source_pdf", {}) if isinstance(provenance, dict) else {}
    digest = _coerce_text(source.get("sha256"), "") if isinstance(source, dict) else ""
    if re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        return digest.lower()
    certificate_id = _coerce_text(root.get("证书编号"), "") if isinstance(root, dict) else ""
    if certificate_id:
        return certificate_id
    try:
        source_path = Path(json_file)
        if source_path.is_file():
            return hashlib.sha256(source_path.read_bytes()).hexdigest()
    except OSError:
        pass
    return Path(json_file).stem


def check_parameters(
    json_file: str,
    cfg: Optional[AppConfig] = None,
    stop_event=None,
    embedder_obj=None,
    llm_client: Optional[LLMClient] = None,
    pdf_category: str = "",
) -> str:
    """
    参数与不确定度核验主入口（与原始函数兼容）

    Args:
        json_file: JSON 文件路径
        cfg: 配置对象
        stop_event: 停止事件
        embedder_obj: 嵌入模型对象
        pdf_category: PDF 所属分类目录；批量流程中用于覆盖受损元数据的路由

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
    non_accredited = root.get("非CNAS认可范围的技术依据") or []
    if isinstance(non_accredited, str):
        non_accredited = [non_accredited]
    eligible_criteria, excluded_criteria = _filter_non_accredited_criteria(criteria_list, non_accredited)
    if eligible_criteria:
        criteria_list = eligible_criteria
    all_cert_params = collect_certificate_params(data)
    for cert_index, param in enumerate(all_cert_params, 1):
        if isinstance(param, dict):
            param["__cert_index"] = cert_index
            param["__calibration_date"] = root.get("校准日期") or root.get("CALIBRATION_DATE") or ""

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

    overview_rule_context = resolve_parameter_rule_context(
        instrument_name=instrument_name,
        criterion=" ".join(_coerce_text(item) for item in criteria_list),
        pdf_category=pdf_category,
    )
    if uses_specialized_parameter_path(overview_rule_context):
        overview_adapter = resolve_instrument_parameter_adapter(
            overview_rule_context,
            " ".join(_coerce_text(item) for item in criteria_list),
        )
        # Structural unit/rowspan rows are parser artifacts, not measurement
        # points.  The summary denominator must use the same prepared sequence
        # consumed by the specialized evaluator.
        overview_params = overview_adapter.prepare_parameters(all_cert_params)
        total_measurement_points = len(overview_params)
        total_params = len(
            {
                _coerce_text(param.get("param_name"), "unknown") or "unknown"
                for param in overview_params
            }
        )
    else:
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

    report_lines[len(report_lines) - 1:len(report_lines) - 1] = overview_rule_context.report_lines()

    document_review_reason = _resolve_document_parameter_review_reason(data, all_cert_params)
    if excluded_criteria:
        report_lines.insert(-1, "- 证书列出的非认可技术依据: " + "、".join(excluded_criteria))
        if not eligible_criteria:
            document_review_reason = "证书列出的技术依据均不在其 CNAS 认可范围内，需人工核验"
    if document_review_reason:
        report_lines.insert(
            len(report_lines) - 1,
            f"- 参数核验策略: 已降级为人工核验（{document_review_reason}）",
        )

    basis_preview_sections: List[str] = []
    basis_audit_sections: List[str] = []
    all_basis_rows: List[ParamCheckRow] = []
    all_planner_traces: List[Dict[str, Any]] = []
    semantic_auditor_budget = LLMAuditorBudget(
        max_calls=parameter_semantic_auditor_max_calls(cfg)
    )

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
        rule_context = resolve_parameter_rule_context(
            instrument_name=instrument_name,
            criterion=criterion,
            pdf_category=pdf_category,
        )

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
            parse_kb_entry(
                item.get("page_content") or item.get("文档内容", ""),
                item.get("metadata", {}),
            )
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
            # ── CNAS 规程范围预检 ──
            # 只有在 CNAS 检索正常且明确无同规程记录时，才可判定非本部门范围。
            # 空集合、索引异常或降级检索均不能证明“非本部门负责”。
            _cnas_scope_state = "unknown"
            _cnas_scope_note = "CNAS 适用范围未查询"
            try:
                # CNAS 检索依赖向量库；保持该可选依赖在运行期加载，
                # 使解析、纯规则和 fixture 测试不需要初始化 chromadb。
                from langchain_app.retrieval.cnas import search_calibration_by_criterion

                _cnas_resp = search_calibration_by_criterion(
                    criterion, cfg, k=1, embedding_function=embedder_obj
                )
                _cnas_scope_state, _cnas_scope_note = _resolve_cnas_scope(
                    _cnas_resp,
                    basis_code_norm,
                )
            except Exception as exc:
                _cnas_scope_note = f"CNAS 适用范围预检异常: {exc}"

            if _cnas_scope_state == "out_of_scope":
                # 规程不在 CNAS 认可范围内 → 跳过核验，仅做说明
                skip_note = (
                    f"规程 {basis_code} 不在 CNAS 认可范围（非本部门负责），跳过参数核验"
                )
                print(f"  [跳过] {skip_note}")
                results_map[0] = (
                    "### [跳过] 非本部门认可范围\n"
                    f"- 证书依据: {criterion}\n"
                    f"- 提取规程代号: {basis_code}\n"
                    f"- 结果: {skip_note}。\n"
                )
                criterion_rows = []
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

            if _cnas_scope_state == "unknown":
                print(f"  [复核] {_cnas_scope_note}；继续检查参数知识库覆盖情况")

            # ── 参数知识库同依据条目匹配 ──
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
                scope_context = (
                    "该规程在 CNAS 认可范围内但参数 KB 未覆盖"
                    if _cnas_scope_state == "in_scope"
                    else f"{_cnas_scope_note}；参数 KB 也未返回同规程条目"
                )
                reason = (
                    f"知识库中找不到与规程 {basis_code} 一致的条目，"
                    f"因此该依据下全部参数按 REVIEW 处理（{scope_context}）"
                )
                criterion_rows.extend(
                    _build_review_rows_for_params(all_cert_params, basis_code=criterion, reason=reason)
                )
                results_map[0] = (
                    "### [REVIEW] KB 缺项\n"
                    f"- 证书依据: {criterion}\n"
                    f"- 提取规程代号: {basis_code}\n"
                    f"- 结果: 知识库中找不到与该规程一致的条目，{scope_context}，"
                    "跳过核验并返回 REVIEW/kb_coverage_gap。\n"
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
                print(_console_safe_text(f"  {i:02d}. [{std}] {measured} | 范围: {rng}"))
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
        # Windows 控制台可能仍使用 GBK，日志保持 ASCII/中文以避免 emoji 导致核验中断。
        print(f"参数分组: {list(param_groups.keys())}")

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
                    semantic_auditor_budget,
                    rule_context,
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

    source_document_key = _feedback_document_key(data, root, json_file)
    for trace in all_planner_traces:
        trace.setdefault("source_document_key", source_document_key)
        if isinstance(root, dict):
            trace.setdefault("certificate_id", _coerce_text(root.get("证书编号"), ""))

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
