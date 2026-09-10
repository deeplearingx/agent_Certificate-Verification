#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Content-addressed cache identity and provenance for Markdown -> JSON."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from langchain_app.checks.parameter.foundation.contracts import (
    parameter_contract_schema_version,
)
from langchain_app.services.md_parser_pipeline import (
    SYSTEM_CONTEXT_FIELD,
    SYSTEM_CONTEXT_SCHEMA_VERSION,
    md_parser_pipeline_signature,
)


JSON_PARSE_PROVENANCE_KEY = "__parse_provenance"
JSON_CACHE_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class JsonCacheDecision:
    """Result of validating an existing JSON cache."""

    fresh: bool
    code: str
    message: str


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_identity(path: Path) -> dict[str, Any]:
    path = Path(path)
    stat = path.stat()
    return {
        "name": path.name,
        "sha256": _sha256_file(path),
        "size": int(stat.st_size),
    }


def _pdf_identity_from_md_sidecar(md_path: Path) -> Optional[dict[str, Any]]:
    meta_path = md_path.with_name(f"{md_path.name}.meta.json")
    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        cache_schema_version = int(metadata.get("cache_schema_version"))
        sha256 = str(metadata.get("source_sha256") or "").strip()
        size = int(metadata.get("source_size"))
    except Exception:
        return None
    if cache_schema_version <= 0 or not sha256 or size < 0:
        return None
    return {
        "name": str(metadata.get("source_name") or "").strip(),
        "sha256": sha256,
        "size": size,
    }


def _source_pdf_identity(
    pdf_path: Optional[Path],
    md_path: Path,
) -> Optional[dict[str, Any]]:
    if pdf_path is not None:
        candidate = Path(pdf_path)
        if candidate.exists() and candidate.is_file():
            return _file_identity(candidate)
    return _pdf_identity_from_md_sidecar(md_path)


def _parser_dependency_paths() -> tuple[Path, ...]:
    root_dir = Path(__file__).resolve().parents[2]
    return (
        root_dir / "md_parser_no_llm.py",
        root_dir / "langchain_app" / "services" / "md_parser_pipeline.py",
        root_dir / "langchain_app" / "services" / "certificate_cover_meta.py",
        root_dir / "langchain_app" / "services" / "field_normalizer.py",
        root_dir / "langchain_app" / "checks" / "parameter" / "foundation" / "contracts.py",
        root_dir / "langchain_app" / "checks" / "parameter" / "knowledge" / "rules.py",
        Path(__file__).resolve(),
    )


def json_parser_version() -> str:
    """Hash every code dependency that can change canonical JSON output."""

    digest = hashlib.sha256()
    for path in _parser_dependency_paths():
        try:
            digest.update(path.read_bytes())
        except Exception:
            digest.update(str(path).encode("utf-8"))
    return digest.hexdigest()[:16]


def _parser_config(config: Any, llm_client: Optional[Any]) -> dict[str, Any]:
    llm_fallback_active = bool(
        config is not None
        and getattr(config, "use_llm_verification", False)
        and llm_client is not None
    )
    return {
        "llm_fallback_active": llm_fallback_active,
        "llm_model": str(getattr(config, "model", "") or "") if llm_fallback_active else "",
        "llm_temperature": (
            float(getattr(config, "temperature", 0.0)) if llm_fallback_active else 0.0
        ),
        "llm_max_tokens": (
            int(getattr(config, "max_tokens", 0)) if llm_fallback_active else 0
        ),
        "llm_provider": (
            str(getattr(llm_client, "provider_name", "") or "") if llm_fallback_active else ""
        ),
    }


def build_json_parse_provenance(
    *,
    md_path: Path,
    pdf_path: Optional[Path],
    config: Any,
    llm_client: Optional[Any],
    allow_missing_source: bool = False,
) -> dict[str, Any]:
    """Build the stable provenance fields used as the JSON cache identity."""

    md_path = Path(md_path)
    dependencies = _parser_dependency_paths()
    source_pdf = _source_pdf_identity(pdf_path, md_path)
    if source_pdf is None:
        if not allow_missing_source:
            raise FileNotFoundError(
                "Cannot build JSON provenance: source PDF and trusted Markdown sidecar are unavailable"
            )
        # Unit/integration callers may intentionally exercise the MD->JSON
        # node with a synthetic Markdown file and no PDF sidecar.  Keep the
        # cache identity deterministic without pretending that the MD file is
        # a PDF; production PDF uploads continue to use the strict path above.
        source_pdf = {"name": "", "sha256": "", "size": 0}
    return {
        "cache_schema_version": JSON_CACHE_SCHEMA_VERSION,
        "source_pdf": source_pdf,
        "source_md": _file_identity(md_path),
        "parser": {
            "version": json_parser_version(),
            "pipeline_signature": md_parser_pipeline_signature(),
            "parameter_contract_schema_version": parameter_contract_schema_version(),
            "version_inputs": [path.name for path in dependencies],
        },
        "parser_config": _parser_config(config, llm_client),
    }


def _decision(code: str, message: str) -> JsonCacheDecision:
    return JsonCacheDecision(False, code, message)


def _meta_contains_embedded_label(value: object) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    return bool(
        re.search(
            r"(?:委托单位|委托方地址|仪器名称|型号规格|制造商|制造厂|机身号|管理号)\s*[：:]",
            text,
        )
    )


def _row_has_only_channel(details: dict[str, Any]) -> bool:
    if len(details) != 1:
        return False
    key_text = str(next(iter(details), "")).lower()
    return "channel" in key_text or "通道" in key_text or "閫氶亾" in key_text


_KNOWN_VALUE_UNITS = (
    "GHz",
    "MHz",
    "kHz",
    "Hz",
    "dBm",
    "dB",
    "ps",
    "ns",
    "μs",
    "us",
    "ms",
    "mV",
    "μV",
    "uV",
    "kV",
    "V",
    "mA",
    "μA",
    "uA",
    "A",
    "m/s",
    "m/s2",
    "m/s3",
    "m/s²",
    "m/s³",
    "Ω",
    "%",
)


def _values_include_any_unit(
    details: dict[str, Any],
    candidate_keys: tuple[str, ...],
) -> bool:
    for key, value in details.items():
        key_text = str(key).lower()
        if any(token in key_text for token in candidate_keys):
            value_text = str(value)
            if any(unit in value_text for unit in _KNOWN_VALUE_UNITS):
                return True
    return False


def _motion_row_needs_refresh(
    title: str,
    details: dict[str, Any],
    parser_meta: Optional[dict[str, Any]],
) -> bool:
    lowered_title = str(title or "").lower()
    if not any(
        token in lowered_title
        for token in ("accelerated speed", "stacking velocity", "加速度", "加加速度", "速度")
    ):
        return False
    if isinstance(parser_meta, dict) and parser_meta.get("unit_inherited"):
        return False
    return not _values_include_any_unit(
        details,
        ("nominal", "reference", "indicated", "error", "limit", "u"),
    )


def _looks_like_condition_frequency(value: object) -> bool:
    text = str(value or "").strip().lower()
    if not text or "dbc/hz" in text or "/hz" in text:
        return False
    return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:g|m|k)?hz\b", text))


def _signal_quality_row_needs_refresh(
    title: str,
    normalized: dict[str, Any],
    parser_meta: Optional[dict[str, Any]],
) -> bool:
    section_rule = str((parser_meta or {}).get("section_rule") or "").strip().lower()
    lowered_title = str(title or "").lower()
    is_signal_quality = (
        section_rule in {"modulation_quality", "phase_noise", "spectral_purity"}
        or any(
            token in lowered_title
            for token in (
                "信号质量",
                "signal quality",
                "相位噪声",
                "phase noise",
                "信号纯度",
                "spectral purity",
            )
        )
    )
    if not is_signal_quality:
        return False
    measure_value = str(normalized.get("measure_value") or "").strip()
    reference_value = str(normalized.get("reference_value") or "").strip()
    if not measure_value or not reference_value:
        return False
    return _looks_like_condition_frequency(measure_value) and not _looks_like_condition_frequency(
        reference_value
    )


_CHANNEL_IDENTIFIER_RE = re.compile(
    r"(?:(?:channel|ch|通道)\s*[-_:]?\s*)?(?:[A-Za-z]?\d+[A-Za-z]?|[A-Za-z])",
    re.IGNORECASE,
)


def _is_valid_channel_identifier(value: object) -> bool:
    """Accept identifiers such as 1, 3, CH3, A1, or B; reject values such as 10.0000000."""

    text = str(value or "").strip()
    if not text:
        return True
    return _CHANNEL_IDENTIFIER_RE.fullmatch(text) is not None


def _parameter_rows(data: dict[str, Any]) -> Optional[list[Any]]:
    rows = data.get("依据参数_中间数据")
    if isinstance(rows, list):
        return rows
    return next((value for value in data.values() if isinstance(value, list)), None)


def inspect_json_quality(data: dict[str, Any]) -> JsonCacheDecision:
    """Run explainable structural and known-regression checks on canonical JSON."""

    contract_version = parameter_contract_schema_version()
    if int(data.get("__parameter_contract_schema_version") or 0) != contract_version:
        return _decision(
            "QUALITY_CONTRACT_SCHEMA_MISMATCH",
            "Top-level parameter contract schema version is missing or stale",
        )
    if str(data.get("__md_parser_pipeline_signature") or "").strip() != md_parser_pipeline_signature():
        return _decision(
            "QUALITY_PIPELINE_SIGNATURE_MISMATCH",
            "Markdown parser pipeline signature is missing or stale",
        )

    rows = _parameter_rows(data)
    if not isinstance(rows, list):
        return _decision("QUALITY_PARAMETER_ROWS_MISSING", "Parameter row list is missing")
    if not rows:
        return _decision("QUALITY_PARAMETER_ROWS_EMPTY", "Parameter row list is empty")

    document_meta = data.get("__document_parser_meta", {})
    if not isinstance(document_meta, dict):
        document_meta = {}
    detected_systems = document_meta.get("detected_system_contexts", [])
    system_count = int(document_meta.get("system_context_count") or 0)
    has_system_context = bool(system_count or detected_systems)
    if has_system_context and int(
        document_meta.get("system_context_schema_version") or 0
    ) != SYSTEM_CONTEXT_SCHEMA_VERSION:
        return _decision(
            "QUALITY_SYSTEM_CONTEXT_SCHEMA_MISMATCH",
            "Detected system context uses a missing or stale schema version",
        )
    if has_system_context and not isinstance(detected_systems, list):
        return _decision(
            "QUALITY_SYSTEM_CONTEXT_INVALID",
            "Detected system context summary is not a list",
        )

    props = (
        data.get("properties", {})
        .get("证书列表", {})
        .get("items", {})
        .get("properties", {})
    )
    for key in ("委托单位", "委托方地址", "制造商", "制造厂"):
        if _meta_contains_embedded_label(props.get(key)):
            return _decision(
                "QUALITY_META_LABEL_LEAK",
                f"Certificate metadata field {key!r} contains another embedded field label",
            )

    for row_index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        title = str(row.get("测量值", row.get("标题", "")))
        details = row.get("数据明细", row.get("详细数据", {}))
        parser_meta = row.get("__parser_meta", {})
        normalized = row.get("__normalized_fields", {})
        contract = row.get("__parameter_contract", {})
        row_context = f"row {row_index} ({title or 'untitled'})"

        expects_system_context = bool(
            isinstance(parser_meta, dict)
            and parser_meta.get("system_context_expected")
        )
        system_context = row.get(SYSTEM_CONTEXT_FIELD)
        if expects_system_context and not isinstance(system_context, dict):
            return _decision(
                "QUALITY_SYSTEM_CONTEXT_MISSING",
                f"{row_context} lost its expected system context",
            )
        if isinstance(system_context, dict):
            system_name = str(system_context.get("系统名称") or "").strip()
            system_identifier = str(system_context.get("系统标识") or "").strip()
            if not system_name or not system_identifier:
                return _decision(
                    "QUALITY_SYSTEM_CONTEXT_INVALID",
                    f"{row_context} has an incomplete system context",
                )

        if not isinstance(details, dict):
            continue
        if not isinstance(contract, dict):
            return _decision(
                "QUALITY_ROW_CONTRACT_MISSING",
                f"{row_context} has no parameter contract",
            )
        if int(contract.get("schema_version") or 0) != contract_version:
            return _decision(
                "QUALITY_ROW_CONTRACT_SCHEMA_MISMATCH",
                f"{row_context} uses a stale parameter contract schema",
            )
        if _row_has_only_channel(details):
            return _decision(
                "QUALITY_CHANNEL_ONLY_ROW",
                f"{row_context} contains only a channel field",
            )
        if _motion_row_needs_refresh(title, details, parser_meta):
            return _decision(
                "QUALITY_MOTION_UNIT_MISSING",
                f"{row_context} is missing motion units",
            )
        if isinstance(normalized, dict) and _signal_quality_row_needs_refresh(
            title,
            normalized,
            parser_meta,
        ):
            return _decision(
                "QUALITY_SIGNAL_VALUE_MISBOUND",
                f"{row_context} appears to bind a condition frequency as the measured value",
            )

        if "Frequency Measurement Error" in title:
            channel = str(details.get("通道 (Channel)", details.get("Channel", ""))).strip()
            if not _is_valid_channel_identifier(channel):
                return _decision(
                    "QUALITY_CHANNEL_VALUE_INVALID",
                    f"{row_context} has a suspicious channel value {channel!r}",
                )
            if not _values_include_any_unit(
                details,
                ("reference", "indicated", "error", "limit"),
            ):
                return _decision(
                    "QUALITY_FREQUENCY_UNIT_MISSING",
                    f"{row_context} is missing frequency/error units",
                )

        if "Period Measurement Error" in title:
            channel = str(details.get("通道 (Channel)", details.get("Channel", ""))).strip()
            if not _is_valid_channel_identifier(channel):
                return _decision(
                    "QUALITY_CHANNEL_VALUE_INVALID",
                    f"{row_context} has a suspicious channel value {channel!r}",
                )
            if not _values_include_any_unit(
                details,
                ("reference", "indicated", "error"),
            ):
                return _decision(
                    "QUALITY_PERIOD_UNIT_MISSING",
                    f"{row_context} is missing period/error units",
                )

        if "Input Sensitivity Check" in title and not _values_include_any_unit(
            details,
            ("frequency", "sensitivity"),
        ):
            return _decision(
                "QUALITY_SENSITIVITY_UNIT_MISSING",
                f"{row_context} is missing frequency/sensitivity units",
            )

    return JsonCacheDecision(True, "QUALITY_OK", "JSON passed all quality checks")


def inspect_json_cache(
    json_path: Path,
    expected_provenance: dict[str, Any],
) -> JsonCacheDecision:
    """Validate source identity, parser identity, configuration, and output quality."""

    json_path = Path(json_path)
    if not json_path.exists():
        return _decision("JSON_MISSING", "JSON cache does not exist")

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return _decision("JSON_UNREADABLE", "JSON cache is unreadable or invalid")

    cached = data.get(JSON_PARSE_PROVENANCE_KEY)
    if not isinstance(cached, dict):
        return _decision(
            "PROVENANCE_MISSING",
            "JSON cache has no parse provenance and must be rebuilt once",
        )

    if cached.get("cache_schema_version") != expected_provenance.get("cache_schema_version"):
        return _decision("CACHE_SCHEMA_CHANGED", "JSON cache schema version changed")
    if cached.get("source_pdf") != expected_provenance.get("source_pdf"):
        return _decision("SOURCE_PDF_CHANGED", "Source PDF identity changed")
    if cached.get("source_md") != expected_provenance.get("source_md"):
        return _decision("SOURCE_MD_CHANGED", "Source Markdown identity changed")
    if cached.get("parser") != expected_provenance.get("parser"):
        return _decision("PARSER_CHANGED", "Markdown-to-JSON parser dependencies changed")
    if cached.get("parser_config") != expected_provenance.get("parser_config"):
        return _decision("PARSER_CONFIG_CHANGED", "Markdown-to-JSON parser configuration changed")
    quality_decision = inspect_json_quality(data)
    if not quality_decision.fresh:
        return quality_decision

    return JsonCacheDecision(True, "CACHE_HIT", "JSON cache identity and quality checks passed")


def publish_json_with_provenance(
    source_json_path: Path,
    destination_json_path: Path,
    provenance: dict[str, Any],
) -> Path:
    """Atomically publish a normalized JSON artifact with embedded provenance."""

    source_json_path = Path(source_json_path)
    destination_json_path = Path(destination_json_path)
    data = json.loads(source_json_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("MD parser JSON output must be an object")

    payload_provenance = dict(provenance)
    payload_provenance["generated_at"] = datetime.now(timezone.utc).isoformat()
    data[JSON_PARSE_PROVENANCE_KEY] = payload_provenance

    destination_json_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination_json_path.parent,
            prefix=f".{destination_json_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            json.dump(data, temp_file, ensure_ascii=False, indent=2)
            temp_file.flush()
            os.fsync(temp_file.fileno())
            temp_path = Path(temp_file.name)
        temp_path.replace(destination_json_path)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()

    return destination_json_path
