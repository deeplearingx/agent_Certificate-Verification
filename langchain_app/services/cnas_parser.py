#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CNAS PDF 解析服务

从 CNAS 官方 PDF（认可校准能力范围）中提取结构化校准能力数据，
并转换为知识库同步所需的 source_records 格式。

用法:
    from langchain_app.services.cnas_parser import parse_cnas_pdf

    records = parse_cnas_pdf(pdf_path, config)
    # records 可直接传给 sync_api.run_sync()
"""

from __future__ import annotations

import json
import re
from collections import defaultdict, Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from langchain_app.services.parsing import pdf_to_md_first_step
from langchain_app.services.cnas_pdfplumber_extractor import extract_cnas_rows
from langchain_app.utils.config import AppConfig

# ── CNAS 能力表标准列 ──────────────────────────────────
CNAS_COLUMNS = [
    "序号",
    "测量仪器名称",
    "被测量",
    "校准规范",
    "测量范围",
    "扩展不确定度 (k=2)",
    "说明",
    "生效日期",
]


@dataclass
class CnasParseResult:
    """Detailed CNAS parse result used by the UI and cache layer."""

    records: List[Tuple[str, str, Dict[str, Any]]]
    backend: str
    quality: Dict[str, Any] = field(default_factory=dict)
    raw_records: List[Dict[str, Any]] = field(default_factory=list)
    cache_hit: bool = False
    intermediate_path: Optional[Path] = None
    fallback_reason: str = ""

NOISE_WORDS = (
    "中国合格评定认可",
    "合格评定认可",
    "合格评定",
    "CNAS",
    "认可",
    "委员会",
    "国家认可",
    "可确认可",
)

SPEC_RE = re.compile(
    r"(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+", re.I
)
DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})", re.I)
U_RE = re.compile(
    r"(U(?:_?rel)?\s*\)?\s*=\s*[^，。;\s]+(?:%|dB|Hz|kHz|MHz|GHz|ns|ps|ms|s|V|mV|uV|A|mA|Ω)?)",
    re.I,
)
RANGE_RE = re.compile(
    r"(\(?\s*[-+]?\d+(?:\.\d+)?\s*(?:%|mV|uV|V|A|mA|Ω|dB)?\s*~\s*[-+]?\d+(?:\.\d+)?"
    r"\s*(?:%|mV|uV|V|A|mA|Ω|dB)?\s*\)?(?:\s*\([^\)]*\))?)",
    re.I,
)
SPEC_IN_RANGE_RE = re.compile(
    r"(.{0,60}?(?:校准规范|检定规程|校准规程).{0,120}?(?:JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+)",
    re.I,
)
SPEC_WORD_RE = re.compile(r"(校准规范|检定规程|校准规程)", re.I)

# 测量量关键词
MEAS_KEYWORDS = (
    "失真度",
    "失真",
    "频响",
    "频率",
    "幅度",
    "电平",
    "电压",
    "电流",
    "电阻",
    "功率",
    "增益",
    "驻波比",
    "相位",
    "噪声",
    "谐波",
    "相噪",
    "相位噪声",
    "线性",
    "非线性",
    "稳定度",
    "漂移",
    "分辨力",
    "灵敏度",
    "带宽",
    "时延",
    "上升时间",
    "输入阻抗",
    "调幅深度",
    "调频频偏",
    "调相相偏",
    "脉冲调制通断比",
)
MEAS_RE = re.compile(
    rf"([0-9A-Za-z\u4e00-\u9fff（）()·\-/]{{2,40}}(?:{'|'.join(map(re.escape, MEAS_KEYWORDS))}))",
    re.I,
)

# ── LaTeX 清洗 ──────────────────────────────────────────
SUPERSCRIPTS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _clean_latex(s: str) -> str:
    if s is None:
        return ""
    s = str(s)
    s = re.sub(r"\\\((.*?)\\\)", r"\1", s, flags=re.S)
    s = re.sub(r"\\\[(.*?)\\\]", r"\1", s, flags=re.S)
    s = re.sub(r"\$(.*?)\$", r"\1", s, flags=re.S)
    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", s)
    s = s.replace(r"\%", "%")

    def _exp_replace(m):
        return f"×10{m.group(1).translate(SUPERSCRIPTS)}"

    s = re.sub(r"\\times\s*10\^\{(-?\d+)\}", _exp_replace, s)
    s = re.sub(r"\^\{(-?\d+)\}", lambda m: m.group(1).translate(SUPERSCRIPTS), s)
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    s = s.replace("{", "").replace("}", "")
    s = s.replace("～", "~")
    s = re.sub(r"\s*~\s*", "~", s)
    s = re.sub(r"\s*=\s*", "=", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _norm_range(s: str) -> str:
    if s is None:
        return ""
    s = str(s).strip()
    if not s:
        return ""
    s = s.replace("–", "~").replace("～", "~")
    s = re.sub(r"\s*~\s*", "~", s)
    s = s.replace("~", "～")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _is_blank(x) -> bool:
    if x is None:
        return True
    s = str(x).strip()
    return s == "" or s.lower() in {"nan", "none", "null"}


def _strip_noise(s: str) -> str:
    if _is_blank(s):
        return ""
    s = str(s)
    for w in NOISE_WORDS:
        s = s.replace(w, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _is_spec(s: str) -> bool:
    return bool(SPEC_RE.search(s or ""))


def _looks_like_range(s: str) -> bool:
    if not s:
        return False
    return bool(RANGE_RE.search(s)) or "~" in s or "～" in s


def _looks_like_u(s: str) -> bool:
    if not s:
        return False
    return bool(U_RE.search(s)) or "U=" in s.upper()


def _looks_like_date(s: str) -> bool:
    return bool(DATE_RE.search(s or ""))


def _looks_like_spec(s: str) -> bool:
    return bool(SPEC_RE.search(s or "")) or bool(SPEC_WORD_RE.search(s or ""))


def _is_valid_meas(meas: str) -> bool:
    if _is_blank(meas):
        return False
    m = str(meas).strip()
    if len(m) < 2:
        return False
    if any(w in m for w in NOISE_WORDS):
        return False
    if re.fullmatch(r"[\W_]+", m) or re.fullmatch(r"\d+", m):
        return False
    return True


def _normalize_meas(meas: str) -> str:
    if _is_blank(meas):
        return ""
    m = _strip_noise(_clean_latex(meas)).strip()
    if len(m) < 2:
        return ""
    m = re.sub(r"\s+", " ", m).strip()
    if any(w in m for w in NOISE_WORDS):
        return ""
    return m


# ── HTML 表格提取 ───────────────────────────────────────


def _extract_html_tables(md_text: str) -> List[str]:
    """从 Markdown 文本中提取 HTML table 标签。"""
    return re.findall(r"<table.*?>.*?</table>", md_text, flags=re.S | re.I)


def _html_table_to_grid(table_html: str) -> List[List[str]]:
    """将 HTML table 解析为二维网格。"""
    soup = BeautifulSoup(table_html, "lxml")
    table = soup.find("table")
    if not table:
        return []

    rows = table.find_all("tr")
    grid: List[List[str]] = []
    span_map: Dict[tuple, dict] = {}
    max_cols = 0

    for r_idx, tr in enumerate(rows):
        row_out: List[str] = []
        c_idx = 0

        def _fill_spans():
            nonlocal c_idx
            while (r_idx, c_idx) in span_map:
                val = span_map[(r_idx, c_idx)]["value"]
                left = span_map[(r_idx, c_idx)]["rows_left"]
                row_out.append(val)
                if left > 1:
                    span_map[(r_idx + 1, c_idx)] = {
                        "value": val,
                        "rows_left": left - 1,
                    }
                span_map.pop((r_idx, c_idx), None)
                c_idx += 1

        _fill_spans()
        cells = tr.find_all(["td", "th"])
        for cell in cells:
            _fill_spans()
            text = cell.get_text(separator=" ", strip=True)
            rowspan = int(cell.get("rowspan", 1))
            colspan = int(cell.get("colspan", 1))
            for _ in range(colspan):
                row_out.append(text)
                if rowspan > 1:
                    span_map[(r_idx + 1, c_idx)] = {
                        "value": text,
                        "rows_left": rowspan - 1,
                    }
                c_idx += 1

        _fill_spans()
        max_cols = max(max_cols, len(row_out))
        grid.append(row_out)

    for r in grid:
        if len(r) < max_cols:
            r.extend([""] * (max_cols - len(r)))
    return grid


def _normalize_to_8cols(grid: List[List[str]]) -> List[List[str]]:
    out = []
    for row in grid:
        row = [_clean_latex(x) for x in row]
        if len(row) >= 8:
            out.append(row[:8])
        else:
            out.append(row + [""] * (8 - len(row)))
    return out


def _rows_to_records(rows8: List[List[str]]) -> List[Dict[str, str]]:
    records = []
    for r in rows8:
        if [x.strip() for x in r] == CNAS_COLUMNS:
            continue
        records.append(dict(zip(CNAS_COLUMNS, r)))
    return records


# ── 记录修复 ────────────────────────────────────────────


def _split_spec_from_range(rec: dict) -> dict:
    spec = (rec.get("校准规范") or "").strip()
    rng = (rec.get("测量范围") or "").strip()
    if not rng:
        return rec
    m = SPEC_IN_RANGE_RE.search(rng)
    if m:
        head = m.group(1).strip()
        tail = rng.replace(head, "").strip()
        if _is_blank(spec):
            rec["校准规范"] = head
        rec["测量范围"] = tail
        return rec
    if SPEC_WORD_RE.search(rng) and _is_blank(spec):
        mm = re.search(r"(.{0,80}?(?:校准规范|检定规程|校准规程).{0,100})", rng)
        if mm:
            head = mm.group(1).strip()
            tail = rng.replace(head, "").strip()
            rec["校准规范"] = head
            rec["测量范围"] = tail
    return rec


def _harvest_from_any_fields(r: dict) -> dict:
    fields = [
        "被测量",
        "校准规范",
        "测量范围",
        "扩展不确定度 (k=2)",
        "说明",
        "生效日期",
    ]
    pool_parts = []
    for k in fields:
        v = (r.get(k) or "").strip()
        if v:
            pool_parts.append(v)
    pool = " ".join(pool_parts)
    pool = _strip_noise(pool)
    pool = _clean_latex(pool)
    pool = pool.replace("～", "~")
    pool = re.sub(r"\s+", " ", pool).strip()

    if _is_blank(r.get("测量范围")):
        m = RANGE_RE.search(pool)
        if m:
            r["测量范围"] = m.group(1).strip()
    if _is_blank(r.get("扩展不确定度 (k=2)")):
        um = U_RE.search(pool)
        if um:
            r["扩展不确定度 (k=2)"] = um.group(1).strip()
    if _is_blank(r.get("生效日期")):
        dm = DATE_RE.search(pool)
        if dm:
            r["生效日期"] = dm.group(1).strip()
    if _is_blank(r.get("校准规范")):
        sm = SPEC_IN_RANGE_RE.search(pool)
        if sm:
            r["校准规范"] = sm.group(1).strip()
        else:
            sm2 = SPEC_RE.search(pool)
            if sm2:
                r["校准规范"] = sm2.group(0).strip()
    return r


def _repair_row_misalignment(rec: dict) -> dict:
    r = dict(rec)
    for k in CNAS_COLUMNS:
        r[k] = _clean_latex(r.get(k, "")).strip()
    r = _split_spec_from_range(r)

    rng = (r.get("测量范围") or "").strip()
    u = (r.get("扩展不确定度 (k=2)") or "").strip()

    # A) range 里只有 U=... → 挪到不确定度列
    if _is_blank(u) and rng:
        um = U_RE.search(rng)
        if um:
            r["扩展不确定度 (k=2)"] = um.group(1).strip()
            r["测量范围"] = re.sub(U_RE, " ", rng).strip()

    # B) U 列夹日期 → 挪到生效日期
    u = (r.get("扩展不确定度 (k=2)") or "").strip()
    if u and _is_blank(r.get("生效日期")):
        dm = DATE_RE.search(u)
        if dm:
            r["生效日期"] = dm.group(1)
            r["扩展不确定度 (k=2)"] = u.replace(dm.group(1), " ").strip()

    # C) range 列夹日期
    rng = (r.get("测量范围") or "").strip()
    if rng and _is_blank(r.get("生效日期")):
        dm = DATE_RE.search(rng)
        if dm:
            r["生效日期"] = dm.group(1)
            r["测量范围"] = rng.replace(dm.group(1), " ").strip()

    # D) 从各字段补齐
    meas_key, spec_key, range_key, u_key, note_key, date_key = (
        CNAS_COLUMNS[2],
        CNAS_COLUMNS[3],
        CNAS_COLUMNS[4],
        CNAS_COLUMNS[5],
        CNAS_COLUMNS[6],
        CNAS_COLUMNS[7],
    )
    meas = (r.get(meas_key) or "").strip()
    if meas:
        if _is_blank(r.get(range_key)) and _looks_like_range(meas):
            r[range_key] = meas
            meas = ""
        if _is_blank(r.get(u_key)) and _looks_like_u(meas):
            r[u_key] = meas
            meas = ""
        if _is_blank(r.get(date_key)) and _looks_like_date(meas):
            dm = DATE_RE.search(meas)
            r[date_key] = dm.group(1) if dm else meas
            meas = ""
        if _is_blank(r.get(spec_key)) and _looks_like_spec(meas):
            r[spec_key] = meas
            meas = ""

    note = (r.get(note_key) or "").strip()
    if note and _is_blank(r.get(date_key)) and _looks_like_date(note):
        dm = DATE_RE.search(note)
        r[date_key] = dm.group(1) if dm else note
        if dm:
            r[note_key] = note.replace(dm.group(1), " ").strip()

    r[meas_key] = _normalize_meas(meas)
    r = _harvest_from_any_fields(r)
    r["被测量"] = _normalize_meas(r.get("被测量", ""))
    return r


# ── 长文本拆分 ──────────────────────────────────────────


def _looks_like_blob(rec: dict) -> bool:
    text = " ".join(
        [
            rec.get("被测量", "") or "",
            rec.get("校准规范", "") or "",
            rec.get("测量范围", "") or "",
            rec.get("扩展不确定度 (k=2)", "") or "",
            rec.get("说明", "") or "",
            rec.get("生效日期", "") or "",
        ]
    )
    text = _strip_noise(text)
    if len(DATE_RE.findall(text)) >= 2:
        return True
    if len(re.findall(r"U(?:_?rel)?\s*=", text, flags=re.I)) >= 2:
        return True
    return False


def _explode_long_blob(text: str) -> List[dict]:
    t = _strip_noise(text)
    if not t:
        return []
    t = t.replace("～", "~")
    t = re.sub(r"\s+", " ", t).strip()

    triple_re = re.compile(
        r"(?P<range>" + RANGE_RE.pattern + r")\s*(?P<u>" + U_RE.pattern + r")\s*(?P<date>" + DATE_RE.pattern + r")",
        re.I,
    )
    items = []
    for m in triple_re.finditer(t):
        items.append(
            {
                "range": (m.group("range") or "").strip(),
                "uncertainty": (m.group("u") or "").strip(),
                "date": (m.group("date") or "").strip(),
                "start": m.start(),
            }
        )
    return items


def _infer_meas(left_ctx: str, current_meas: str) -> str:
    ctx = _clean_latex(_strip_noise(left_ctx or ""))
    ctx = re.sub(SPEC_RE, " ", ctx)
    ctx = re.sub(DATE_RE, " ", ctx)
    ctx = re.sub(U_RE, " ", ctx)
    ctx = ctx.replace("～", "~")
    ctx = re.sub(RANGE_RE, " ", ctx)
    ctx = re.sub(r"\s+", " ", ctx).strip()
    if not ctx:
        return current_meas
    hits = list(MEAS_RE.finditer(ctx))
    if hits:
        cand = hits[-1].group(1).strip()
        cand = _normalize_meas(cand)
        if _is_valid_meas(cand):
            return cand
    return current_meas


def _expand_blob_records(records: List[dict]) -> List[dict]:
    out = []
    for r in records:
        rr = dict(r)
        if _looks_like_blob(rr):
            blob = " ".join(
                [
                    rr.get("被测量", "") or "",
                    rr.get("校准规范", "") or "",
                    rr.get("测量范围", "") or "",
                    rr.get("扩展不确定度 (k=2)", "") or "",
                    rr.get("说明", "") or "",
                    rr.get("生效日期", "") or "",
                ]
            )
            items = _explode_long_blob(blob)
            if items:
                current_meas = _normalize_meas(rr.get("被测量") or "")
                for it in items:
                    left_ctx = blob[max(0, it["start"] - 160) : it["start"]]
                    meas = _infer_meas(left_ctx, current_meas)
                    if _is_valid_meas(meas):
                        current_meas = meas
                    r2 = dict(rr)
                    r2["被测量"] = current_meas
                    r2["测量范围"] = it["range"]
                    r2["扩展不确定度 (k=2)"] = it["uncertainty"]
                    r2["生效日期"] = it["date"]
                    out.append(r2)
                continue
        out.append(rr)
    return out


def _fix_records(records: List[dict]) -> List[dict]:
    fixed = []
    last_idx = ""
    last_inst = ""
    current_inst = ("", "")
    current_spec = ""
    current_meas = ""

    for rec in records:
        r = dict(rec)

        if _is_blank(r["序号"]):
            r["序号"] = last_idx
        else:
            last_idx = r["序号"]

        if _is_blank(r["测量仪器名称"]):
            r["测量仪器名称"] = last_inst
        else:
            last_inst = r["测量仪器名称"]

        for k in CNAS_COLUMNS:
            r[k] = _clean_latex(r.get(k, "")).strip()
        r = _repair_row_misalignment(r)

        inst_key = (r["序号"].strip(), r["测量仪器名称"].strip())
        if inst_key != current_inst:
            current_inst = inst_key
            current_spec = r["校准规范"] if _is_spec(r["校准规范"]) else ""
            current_meas = ""

        if _is_spec(r["校准规范"]):
            current_spec = r["校准规范"]
        else:
            if current_spec and _is_blank(r["校准规范"]):
                r["校准规范"] = current_spec

        meas_raw = _normalize_meas(r.get("被测量") or "")
        if _is_valid_meas(meas_raw):
            current_meas = meas_raw
            r["被测量"] = meas_raw
        else:
            r["被测量"] = current_meas

        fixed.append(r)
    return fixed


# ── 构建文本（用于向量嵌入） ───────────────────────────


def _build_record_text(rec: dict) -> str:
    """构建用于向量化的文本描述。"""
    inst = rec.get("测量仪器名称", "").strip()
    meas = rec.get("被测量", "").strip()
    spec = rec.get("校准规范", "").strip()
    rng = _norm_range(rec.get("测量范围", "") or "")
    u = _clean_latex(rec.get("扩展不确定度 (k=2)", "") or "")
    note = (rec.get("说明") or "").strip()
    date = (rec.get("生效日期") or "").strip()

    parts = [f"仪器名称: {inst}"]
    if meas:
        parts.append(f"被测量: {meas}")
    if spec:
        parts.append(f"校准依据: {spec}")
    if rng:
        parts.append(f"测量范围: {rng}")
    if u:
        parts.append(f"不确定度: {u}")
    if note:
        parts.append(f"说明: {note}")
    if date:
        parts.append(f"生效日期: {date}")

    return " | ".join(parts)


# ── 主入口 ──────────────────────────────────────────────


def _extract_file_code(specification: str) -> str:
    match = re.search(
        r"(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*(\d+(?:\.\d+)?)"
        r"(?:\s*[-—]\s*(\d{4}))?",
        specification or "",
        re.I,
    )
    if not match:
        return ""
    code = f"{match.group(1).upper()} {match.group(2)}"
    if match.group(3):
        code += f"-{match.group(3)}"
    return code


def _join_split_cjk(text: str) -> str:
    """Join whitespace inserted inside Chinese words by PDF character grouping."""
    previous = None
    value = str(text or "")
    while value != previous:
        previous = value
        value = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _normalize_scientific_exponents(text: str) -> str:
    value = str(text or "")
    return re.sub(
        r"(?<=10)([+-]\d+)",
        lambda match: match.group(1).translate(SUPERSCRIPTS),
        value,
    )


def _normalize_specification(text: str) -> str:
    value = _join_split_cjk(_clean_latex(text))
    value = re.sub(
        r"([\u4e00-\u9fff）)])\s*(JJF|JJG|GJB|GB/T|GB|ISO|IEC)",
        r"\1 \2",
        value,
        flags=re.I,
    )
    value = re.sub(
        r"\b(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*(\d)",
        r"\1 \2",
        value,
        flags=re.I,
    )
    return value.strip()


def _normalize_effective_date(text: str) -> str:
    value = _clean_latex(text)
    value = re.sub(r"(?<=\d)\s*-\s*(?=\d)", "-", value)
    return re.sub(r"\s+", "", value)


def _normalize_uncertainty(text: str) -> str:
    value = _normalize_scientific_exponents(_clean_latex(text))
    has_relative = bool(re.search(r"\brel\b", value, re.I))
    has_x = bool(re.search(r"\bx\b", value, re.I))
    value = re.sub(r"\brel\b", "", value, flags=re.I)
    value = re.sub(r"\bx\b", "", value, flags=re.I)
    value = re.sub(r"\s+", "", value)
    if has_x:
        value = value.replace("%U+", "%Ux+").replace("U+", "Ux+")
    if has_relative and re.match(r"^U=", value, re.I):
        value = re.sub(r"^U=", "Urel=", value, flags=re.I)
    return value


def _parse_rows_with_mineru(
    pdf_path: Path,
    config: AppConfig,
    *,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Keep the existing MinerU/HTML parser as an explicit fallback."""
    md_path = pdf_to_md_first_step(
        pdf_path,
        config,
        hooks=hooks,
        stop_event=stop_event,
        lang=lang,
    )
    if md_path is None:
        raise RuntimeError(f"PDF 解析失败: {pdf_path.name}")
    md_text = md_path.read_text(encoding="utf-8", errors="ignore")
    tables = _extract_html_tables(md_text)
    if not tables:
        raise RuntimeError(
            f"未在 MinerU 解析结果中找到 HTML 表格，请确认 {pdf_path.name} 是 CNAS 能力范围 PDF。"
        )

    all_records: List[Dict[str, Any]] = []
    raw_row_count = 0
    for table_index, table in enumerate(tables, start=1):
        grid = _html_table_to_grid(table)
        if not grid:
            continue
        rows8 = _normalize_to_8cols(grid)
        records = _rows_to_records(rows8)
        for row_index, record in enumerate(records, start=1):
            record["__source_table"] = table_index
            record["__source_row"] = row_index
            record["__parser_warnings"] = []
        raw_row_count += len(grid)
        all_records.extend(records)
    if not all_records:
        raise RuntimeError("MinerU 解析表格后未提取到任何有效记录。")
    return all_records, {
        "parser_backend": "mineru",
        "accepted_tables": len(tables),
        "raw_rows": raw_row_count,
        "candidate_records": len(all_records),
        "warnings": [],
        "errors": [],
    }


def _build_source_records(
    raw_records: List[Dict[str, Any]],
    *,
    parser_backend: str,
) -> Tuple[List[Tuple[str, str, Dict[str, Any]]], Dict[str, Any]]:
    fixed_first = _fix_records(raw_records)
    expanded = _expand_blob_records(fixed_first)
    fixed_records = _fix_records(expanded)

    source_records: List[Tuple[str, str, Dict[str, Any]]] = []
    seen_keys: Dict[str, Dict[str, Any]] = {}
    duplicate_count = 0
    missing = {
        "instrument": 0,
        "measurand": 0,
        "specification": 0,
        "range": 0,
        "uncertainty": 0,
        "effective_date": 0,
    }
    markers = {marker: 0 for marker in ("*", "＊", "△", "▽", "▼")}
    watermark_suspected = 0

    for record in fixed_records:
        instrument = _join_split_cjk(record.get("测量仪器名称", "") or "")
        measurand = _join_split_cjk(record.get("被测量", "") or "")
        if _is_blank(instrument):
            missing["instrument"] += 1
            continue

        specification = _normalize_specification(record.get("校准规范", "") or "")
        measure_range = _normalize_scientific_exponents(
            _norm_range(record.get("测量范围", "") or "")
        )
        uncertainty = _normalize_uncertainty(
            record.get("扩展不确定度 (k=2)", "") or ""
        )
        effective_date = _normalize_effective_date(record.get("生效日期", "") or "")
        note = _join_split_cjk(record.get("说明", "") or "")

        missing["measurand"] += int(not measurand)
        missing["specification"] += int(not specification)
        missing["range"] += int(not measure_range)
        missing["uncertainty"] += int(not uncertainty)
        missing["effective_date"] += int(not effective_date)
        for marker in markers:
            markers[marker] += instrument.count(marker)
        combined = " ".join(
            (instrument, measurand, specification, measure_range, uncertainty, note)
        )
        if any(word in combined for word in NOISE_WORDS):
            watermark_suspected += 1

        business_key = (
            f"{instrument}|{measurand}|{specification}|{measure_range}|"
            f"{uncertainty}|{effective_date}"
        )
        if business_key in seen_keys:
            duplicate_count += 1
            continue
        seen_keys[business_key] = record

        metadata: Dict[str, Any] = {
            "仪器名称": instrument,
            "校准依据": specification,
            "file_code": _extract_file_code(specification) or specification,
            "被测量": measurand,
            "测量范围": measure_range,
            "不确定度": uncertainty,
            "parser_backend": parser_backend,
        }
        if note:
            metadata["说明"] = note
        if effective_date:
            metadata["生效日期"] = effective_date
        for source_key, metadata_key in (
            ("__source_page", "source_page"),
            ("__source_table", "source_table"),
            ("__source_row", "source_row"),
        ):
            value = record.get(source_key)
            if value not in (None, ""):
                metadata[metadata_key] = value
        marker_values = [marker for marker in markers if marker in instrument]
        if marker_values:
            metadata["instrument_markers"] = "".join(marker_values)

        canonical_record = dict(record)
        canonical_record.update(
            {
                "测量仪器名称": instrument,
                "被测量": measurand,
                "校准规范": specification,
                "测量范围": measure_range,
                "扩展不确定度 (k=2)": uncertainty,
                "说明": note,
                "生效日期": effective_date,
            }
        )
        text = _build_record_text(canonical_record)
        source_records.append((business_key, text, metadata))

    warnings: List[str] = []
    for field_name, count in missing.items():
        if count:
            warnings.append(f"{field_name} 缺失 {count} 条")
    if duplicate_count:
        warnings.append(f"合并了 {duplicate_count} 条完全相同 business_key 的记录")
    if watermark_suspected:
        warnings.append(f"有 {watermark_suspected} 条记录仍包含疑似认可水印文字")

    return source_records, {
        "record_count": len(source_records),
        "duplicate_business_keys": duplicate_count,
        "missing_fields": missing,
        "restrictive_markers": markers,
        "watermark_suspected": watermark_suspected,
        "warnings": warnings,
        "errors": [] if source_records else ["没有生成可同步的 CNAS 能力记录"],
    }


def _merge_quality(
    extraction_quality: Dict[str, Any],
    record_quality: Dict[str, Any],
) -> Dict[str, Any]:
    quality = dict(extraction_quality)
    quality.update(
        {key: value for key, value in record_quality.items() if key not in {"warnings", "errors"}}
    )
    quality["warnings"] = list(extraction_quality.get("warnings", [])) + list(
        record_quality.get("warnings", [])
    )
    quality["errors"] = list(extraction_quality.get("errors", [])) + list(
        record_quality.get("errors", [])
    )
    quality["is_acceptable"] = not quality["errors"]
    return quality


def parse_cnas_pdf_detailed(
    pdf_path: Path,
    config: AppConfig,
    *,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
    force_reparse: bool = False,
    use_cache: Optional[bool] = None,
    persist_intermediate: bool = False,
) -> CnasParseResult:
    """Parse a CNAS PDF and optionally reuse/publish the v2 artifact cache."""
    from langchain_app.services.cnas_intermediate import (
        build_cnas_cache_identity,
        load_fresh_cnas_cache,
        save_cnas_records,
    )

    pdf_path = Path(pdf_path)
    requested_backend = str(
        getattr(config, "cnas_parser_backend", "auto") or "auto"
    ).strip().lower()
    if requested_backend not in {"auto", "pdfplumber", "mineru"}:
        raise ValueError(f"不支持的 CNAS 解析后端: {requested_backend}")
    fallback_allowed = bool(getattr(config, "cnas_allow_mineru_fallback", True))
    cache_enabled = (
        bool(getattr(config, "cnas_parse_cache_enabled", True))
        if use_cache is None
        else bool(use_cache)
    )

    if cache_enabled and persist_intermediate and not force_reparse:
        cached = load_fresh_cnas_cache(
            pdf_path,
            config,
            requested_backend=requested_backend,
            lang=lang,
        )
        if cached is not None:
            cache_path, cached_file = cached
            if hooks and hasattr(hooks, "emit_info"):
                hooks.emit_info(f"CNAS 结构化缓存命中: {cache_path.name}")
            return CnasParseResult(
                records=cached_file.records,
                backend=str(cached_file.provenance.get("actual_backend") or requested_backend),
                quality=cached_file.quality,
                raw_records=cached_file.raw_records,
                cache_hit=True,
                intermediate_path=cache_path,
                fallback_reason=str(cached_file.provenance.get("fallback_reason") or ""),
            )

    fallback_reason = ""
    raw_records: List[Dict[str, Any]]
    extraction_quality: Dict[str, Any]
    actual_backend: str

    if requested_backend in {"auto", "pdfplumber"}:
        try:
            extracted = extract_cnas_rows(
                pdf_path,
                hooks=hooks,
                stop_event=stop_event,
            )
            raw_records = extracted.rows
            extraction_quality = extracted.quality
            records, record_quality = _build_source_records(
                raw_records, parser_backend="pdfplumber"
            )
            quality = _merge_quality(extraction_quality, record_quality)
            actual_backend = "pdfplumber"
            if not quality["is_acceptable"]:
                raise RuntimeError("; ".join(quality["errors"]))
        except Exception as exc:
            if requested_backend == "pdfplumber" or not fallback_allowed:
                raise RuntimeError(f"pdfplumber CNAS 解析失败: {exc}") from exc
            fallback_reason = str(exc)
            if hooks and hasattr(hooks, "emit_warning"):
                hooks.emit_warning(f"pdfplumber 质量门未通过，回退 MinerU: {exc}")
            raw_records, extraction_quality = _parse_rows_with_mineru(
                pdf_path,
                config,
                hooks=hooks,
                stop_event=stop_event,
                lang=lang,
            )
            records, record_quality = _build_source_records(
                raw_records, parser_backend="mineru"
            )
            quality = _merge_quality(extraction_quality, record_quality)
            actual_backend = "mineru"
    else:
        raw_records, extraction_quality = _parse_rows_with_mineru(
            pdf_path,
            config,
            hooks=hooks,
            stop_event=stop_event,
            lang=lang,
        )
        records, record_quality = _build_source_records(
            raw_records, parser_backend="mineru"
        )
        quality = _merge_quality(extraction_quality, record_quality)
        actual_backend = "mineru"

    if not quality.get("is_acceptable"):
        raise RuntimeError("CNAS 解析质量门未通过: " + "; ".join(quality.get("errors", [])))

    result = CnasParseResult(
        records=records,
        backend=actual_backend,
        quality=quality,
        raw_records=raw_records,
        fallback_reason=fallback_reason,
    )
    if persist_intermediate:
        identity = build_cnas_cache_identity(
            pdf_path,
            config,
            requested_backend=requested_backend,
            lang=lang,
        )
        result.intermediate_path = save_cnas_records(
            records,
            pdf_path=pdf_path,
            config=config,
            requested_backend=requested_backend,
            actual_backend=actual_backend,
            fallback_reason=fallback_reason,
            quality=quality,
            raw_records=raw_records,
            cache_identity=identity,
            lang=lang,
        )
    return result


def parse_cnas_pdf(
    pdf_path: Path,
    config: AppConfig,
    *,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """Return the stable ``source_records`` contract used by ``run_sync``."""
    return parse_cnas_pdf_detailed(
        pdf_path,
        config,
        hooks=hooks,
        stop_event=stop_event,
        lang=lang,
    ).records


def preview_cnas_records(
    pdf_path: Path,
    config: AppConfig,
    *,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> Dict[str, Any]:
    """
    预览 CNAS PDF 解析结果（不执行同步）。

    Returns:
        dict: {total, records_preview: [...], fields_detected: [...]}
    """
    records = parse_cnas_pdf(pdf_path, config, hooks=hooks, stop_event=stop_event, lang=lang)
    return build_cnas_preview(records)


def build_cnas_preview(records: List[Tuple[str, str, Dict[str, Any]]]) -> Dict[str, Any]:
    """根据解析结果构建预览统计（不解析 PDF）。"""
    # 统计检测到的仪器列表
    instruments = set()
    for _, _, meta in records:
        name = meta.get("仪器名称", "")
        if name:
            instruments.add(name)

    return {
        "total": len(records),
        "instrument_count": len(instruments),
        "instruments": sorted(instruments)[:50],
        "records_preview": [
            {
                "仪器名称": meta.get("仪器名称", ""),
                "被测量": meta.get("被测量", ""),
                "测量范围": meta.get("测量范围", ""),
                "不确定度": meta.get("不确定度", ""),
                "校准依据": meta.get("校准依据", ""),
                "生效日期": meta.get("生效日期", ""),
            }
            for _, _, meta in records[:10]
        ],
    }
