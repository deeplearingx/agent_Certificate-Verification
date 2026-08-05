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
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from langchain_app.services.parsing import pdf_to_md_first_step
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


def parse_cnas_pdf(
    pdf_path: Path,
    config: AppConfig,
    *,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """
    解析 CNAS PDF 文件，返回知识库同步所需的 source_records。

    Args:
        pdf_path: CNAS PDF 文件路径
        config: 应用配置
        hooks: PipelineHooks（可选）
        stop_event: 停止事件（可选）
        lang: 语言

    Returns:
        List[Tuple[str, str, Dict[str, Any]]]:
            [(business_key, text, metadata), ...]
            可直接传给 sync_api.run_sync(source_records=records, source_type="cnas")
    """
    # 1. PDF → Markdown
    md_path = pdf_to_md_first_step(pdf_path, config, hooks=hooks, stop_event=stop_event, lang=lang)
    if md_path is None:
        raise RuntimeError(f"PDF 解析失败: {pdf_path.name}")

    md_text = md_path.read_text(encoding="utf-8", errors="ignore")

    # 2. 提取 HTML 表格
    tables = _extract_html_tables(md_text)
    if not tables:
        raise RuntimeError(f"未在解析结果中找到 HTML 表格，请确认 {pdf_path.name} 是 CNAS 能力范围 PDF。")

    # 3. 解析所有表格
    all_records: List[Dict[str, str]] = []
    for t in tables:
        grid = _html_table_to_grid(t)
        if not grid:
            continue
        rows8 = _normalize_to_8cols(grid)
        records = _rows_to_records(rows8)
        all_records.extend(records)

    if not all_records:
        raise RuntimeError("解析表格后未提取到任何有效记录。")

    # 4. 修复/继承/拆分
    fixed1 = _fix_records(all_records)
    expanded = _expand_blob_records(fixed1)
    fixed2 = _fix_records(expanded)

    # 5. 转为 sync 格式
    source_records: List[Tuple[str, str, Dict[str, Any]]] = []
    seen_keys: set = set()

    for rec in fixed2:
        inst = rec.get("测量仪器名称", "").strip()
        meas = rec.get("被测量", "").strip()
        if _is_blank(inst):
            continue

        # 生成唯一 business_key
        spec = rec.get("校准规范", "").strip()
        rng = _norm_range(rec.get("测量范围", "") or "")
        u = _clean_latex(rec.get("扩展不确定度 (k=2)", "") or "")
        date = (rec.get("生效日期") or "").strip()

        # 去重
        dedup_key = f"{inst}|{meas}|{spec}|{rng}|{u}|{date}"
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        # 构建 metadata（与现有 CNAS 知识库 schema 对齐）
        metadata: Dict[str, Any] = {
            "仪器名称": inst,
            "校准依据": spec or "",
            "被测量": meas or "",
            "测量范围": rng or "",
            "不确定度": u or "",
        }
        # file_code 与校准规范同源，满足 sync SOURCE_SCHEMAS["cnas"] 必填要求
        if spec:
            metadata["file_code"] = spec
        note = (rec.get("说明") or "").strip()
        if note:
            metadata["说明"] = note
        if date:
            metadata["生效日期"] = date

        # 构建 text（用于向量嵌入的纯文本）
        text = _build_record_text(rec)

        # business_key
        business_key = dedup_key

        source_records.append((business_key, text, metadata))

    return source_records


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
