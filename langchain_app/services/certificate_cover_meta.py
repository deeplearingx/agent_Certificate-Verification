#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic metadata recovery for text-layer certificate covers.

MinerU remains the primary PDF parser.  This module only inspects the first PDF
page and recovers values that are geometrically attached to well-known cover
labels.  It deliberately does not interpret parameter tables or later pages.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
import re
from typing import Any, Iterable, Sequence


COVER_META_PARSER_VERSION = 1
COVER_META_BACKEND = "pymupdf_text_geometry"
_ROW_CENTER_TOLERANCE = 7.0
_CERTIFICATE_NUMBER_RE = re.compile(r"\b[0-9A-Z]{2,24}-[0-9A-Z]{2,12}\b", re.IGNORECASE)
_DATE_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")


@dataclass(frozen=True)
class CoverTextSpan:
    text: str
    bbox: tuple[float, float, float, float]

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def y_center(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass(frozen=True)
class CoverFieldEvidence:
    value: str
    label: str
    page: int
    bbox: tuple[float, float, float, float]
    parse_source: str = COVER_META_BACKEND
    confidence: float = 0.99


@dataclass
class CertificateCoverMeta:
    fields: dict[str, CoverFieldEvidence] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    backend: str = COVER_META_BACKEND
    parser_version: int = COVER_META_PARSER_VERSION

    @property
    def values(self) -> dict[str, str]:
        return {name: evidence.value for name, evidence in self.fields.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "parser_version": self.parser_version,
            "fields": {
                name: asdict(evidence) for name, evidence in self.fields.items()
            },
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class _CoverFieldSpec:
    field: str
    labels: tuple[str, ...]
    value_kind: str = "text"


_FIELD_SPECS: tuple[_CoverFieldSpec, ...] = (
    _CoverFieldSpec("证书编号", ("证书编号",), "certificate_number"),
    _CoverFieldSpec("委托单位", ("委托单位", "委托单位名称")),
    _CoverFieldSpec("委托方地址", ("委托方地址", "客户地址")),
    _CoverFieldSpec("仪器名称", ("仪器名称",)),
    _CoverFieldSpec("型号规格", ("型号规格", "型号/规格")),
    _CoverFieldSpec("制造商", ("制造商", "制造厂")),
    _CoverFieldSpec("机身号", ("机身号", "出厂编号", "序列号")),
    _CoverFieldSpec("管理号", ("管理号", "设备编号", "资产编号")),
    _CoverFieldSpec("接收日期", ("接收日期",), "date"),
    _CoverFieldSpec("校准日期", ("校准日期",), "date"),
    _CoverFieldSpec("签发日期", ("签发日期",), "date"),
    _CoverFieldSpec("建议校准周期", ("建议校准周期",)),
    _CoverFieldSpec("结论", ("结论",)),
    _CoverFieldSpec("校准人", ("校准",), "person"),
    _CoverFieldSpec("核验人", ("核验",), "person"),
    _CoverFieldSpec("签发人", ("签发",), "person"),
    # Boundary-only label: it prevents the printed approver name from absorbing
    # the adjacent stamp label on two-column signature rows.
    _CoverFieldSpec("_boundary_stamp", ("印章",), "boundary"),
)


@dataclass(frozen=True)
class _LabelAnchor:
    spec: _CoverFieldSpec
    label: str
    span: CoverTextSpan
    inline_value: str = ""


def _normalize_label(text: str) -> str:
    value = str(text or "").strip().lower()
    value = value.replace("（", "(").replace("）", ")")
    value = value.rstrip("：: ")
    return re.sub(r"\s+", "", value)


def _split_label_value(text: str, alias: str) -> tuple[bool, str]:
    raw = str(text or "").strip()
    if not raw:
        return False, ""
    if _normalize_label(raw) == _normalize_label(alias):
        return True, ""
    # Inline values require an explicit colon.  Without this guard a phrase
    # such as "校准结果使用" could be mistaken for the "校准" person label.
    pattern = rf"^\s*{re.escape(alias)}\s*[：:]\s*(.*)$"
    match = re.match(pattern, raw, flags=re.IGNORECASE)
    if not match:
        return False, ""
    return True, str(match.group(1) or "").strip()


def _find_label_anchors(spans: Sequence[CoverTextSpan]) -> list[_LabelAnchor]:
    anchors: list[_LabelAnchor] = []
    for span in spans:
        for spec in _FIELD_SPECS:
            match: tuple[str, str] | None = None
            for alias in spec.labels:
                matched, inline_value = _split_label_value(span.text, alias)
                if matched:
                    match = (alias, inline_value)
                    break
            if match is None:
                continue
            anchors.append(
                _LabelAnchor(
                    spec=spec,
                    label=match[0],
                    span=span,
                    inline_value=match[1],
                )
            )
            break
    return anchors


def _join_value_spans(spans: Iterable[CoverTextSpan]) -> str:
    ordered = sorted(spans, key=lambda item: (item.x0, item.y0))
    if not ordered:
        return ""
    parts: list[str] = []
    previous: CoverTextSpan | None = None
    for span in ordered:
        text = str(span.text or "")
        if not text:
            continue
        if previous is not None:
            gap = span.x0 - previous.x1
            if (
                gap > 2.0
                and parts
                and not parts[-1].endswith((" ", "\t"))
                and not text.startswith((" ", "\t", ")", "）", ",", "，"))
            ):
                parts.append(" ")
        parts.append(text)
        previous = span
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _clean_field_value(spec: _CoverFieldSpec, value: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip(" ：:")
    if not cleaned or "\ufffd" in cleaned:
        return ""
    if spec.value_kind == "certificate_number":
        match = _CERTIFICATE_NUMBER_RE.search(cleaned)
        return match.group(0) if match else ""
    if spec.value_kind == "date":
        match = _DATE_RE.search(cleaned)
        return match.group(0) if match else ""
    if spec.value_kind == "person":
        match = re.search(r"[\u4e00-\u9fa5]{2,4}", cleaned)
        return match.group(0) if match else ""
    if _normalize_label(cleaned) in {
        _normalize_label(alias)
        for field_spec in _FIELD_SPECS
        for alias in field_spec.labels
    }:
        return ""
    return cleaned


def _bbox_union(spans: Sequence[CoverTextSpan]) -> tuple[float, float, float, float]:
    return (
        min(span.x0 for span in spans),
        min(span.y0 for span in spans),
        max(span.x1 for span in spans),
        max(span.y1 for span in spans),
    )


def extract_cover_meta_from_spans(
    spans: Sequence[CoverTextSpan],
    *,
    page_width: float,
    page_number: int = 1,
) -> CertificateCoverMeta:
    """Recover cover fields from first-page text spans and their geometry."""

    result = CertificateCoverMeta()
    anchors = _find_label_anchors(spans)
    anchor_span_ids = {id(anchor.span) for anchor in anchors}

    for anchor in anchors:
        if anchor.spec.value_kind == "boundary":
            continue
        if anchor.spec.field in result.fields:
            result.warnings.append(f"封面字段 {anchor.spec.field} 出现多个标签，保留首个高置信结果")
            continue

        same_row_right_anchors = [
            candidate
            for candidate in anchors
            if candidate.span.x0 > anchor.span.x0 + 4.0
            and abs(candidate.span.y_center - anchor.span.y_center) <= _ROW_CENTER_TOLERANCE
        ]
        right_boundary = min(
            (candidate.span.x0 - 2.0 for candidate in same_row_right_anchors),
            default=max(float(page_width) - 18.0, anchor.span.x1 + 1.0),
        )
        value_spans = [
            span
            for span in spans
            if id(span) not in anchor_span_ids
            and span.x0 >= anchor.span.x1 - 1.0
            and span.x0 < right_boundary
            and abs(span.y_center - anchor.span.y_center) <= _ROW_CENTER_TOLERANCE
        ]

        raw_value = anchor.inline_value or _join_value_spans(value_spans)
        value = _clean_field_value(anchor.spec, raw_value)
        if not value:
            continue

        evidence_spans = value_spans or [anchor.span]
        result.fields[anchor.spec.field] = CoverFieldEvidence(
            value=value,
            label=anchor.label,
            page=page_number,
            bbox=_bbox_union(evidence_spans),
            confidence=0.99 if value_spans else 0.97,
        )

    if not result.fields:
        result.warnings.append("第一页字符层未提取到可确认的证书封面字段")
    return result


def _collect_first_page_spans(pdf_path: Path) -> tuple[list[CoverTextSpan], float]:
    import fitz  # PyMuPDF

    with fitz.open(pdf_path) as document:
        if int(document.page_count or 0) <= 0:
            return [], 0.0
        page = document.load_page(0)
        spans: list[CoverTextSpan] = []
        for block in page.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                for raw_span in line.get("spans", []):
                    text = str(raw_span.get("text") or "")
                    bbox = raw_span.get("bbox")
                    if not text.strip() or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                        continue
                    spans.append(
                        CoverTextSpan(
                            text=text,
                            bbox=tuple(float(value) for value in bbox),
                        )
                    )
        return spans, float(page.rect.width)


def extract_certificate_cover_meta(pdf_path: Path) -> CertificateCoverMeta:
    """Extract high-confidence metadata from the first page of a certificate PDF."""

    source_path = Path(pdf_path)
    result = CertificateCoverMeta()
    if not source_path.is_file():
        result.warnings.append(f"证书 PDF 不存在: {source_path}")
        return result
    try:
        spans, page_width = _collect_first_page_spans(source_path)
        if not spans or page_width <= 0:
            result.warnings.append("第一页不存在可用的 PDF 字符层，保留 MinerU 结果")
            return result
        return extract_cover_meta_from_spans(spans, page_width=page_width)
    except Exception as exc:
        result.warnings.append(f"封面字符层提取失败，保留 MinerU 结果: {exc}")
        return result
