import re
import json
import os
from pathlib import Path
from collections import defaultdict, Counter
from bs4 import BeautifulSoup

from tqdm import tqdm
import time

# ===================== DeepSeek (OpenAI-compatible) =====================
# pip install openai
from openai import OpenAI

# ===================== 配置：改这里 =====================
MD_PATH  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\text01.md"
OUT_TXT  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\final_output.txt"
OUT_JSON = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\final_output.json"
BAD_ROWS_JSON = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\bad_rows.json"

# 新增：LLM修复后的输出
OUT_JSON_REPAIRED = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\final_output.repaired.json"
OUT_TXT_REPAIRED  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\final_output.repaired.txt"
REPAIR_LOG_JSON   = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\repair_log.json"

# DeepSeek配置（建议把 key 放环境变量里，不要写死在代码）
API_KEY  = os.getenv("DEEPSEEK_API_KEY", "")
API_BASE = os.getenv("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1")
MODEL    = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
# =======================================================

EXPECTED_COLS = ["序号","测量仪器名称","被测量","校准规范","测量范围","扩展不确定度 (k=2)","说明","生效日期"]

# ===================== 通用模式 =====================
NOISE_WORDS = ("中国合格评定认可", "合格评定认可", "合格评定", "CNAS", "认可", "委员会", "国家认可", "可确认可")

SPEC_RE = re.compile(r"(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+", re.I)
DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")

U_RE = re.compile(
    r"(U(?:_?rel)?\s*\)?\s*=\s*[^，。;\s]+(?:%|dB|Hz|kHz|MHz|GHz|ns|ps|ms|s|V|mV|uV|A|mA|Ω)?)",
    re.I
)

RANGE_RE = re.compile(
    r"(\(?\s*[-+]?\d+(?:\.\d+)?\s*(?:%|mV|uV|V|A|mA|Ω|dB)?\s*~\s*[-+]?\d+(?:\.\d+)?\s*(?:%|mV|uV|V|A|mA|Ω|dB)?\s*\)?"
    r"(?:\s*\([^\)]*\))?)"
)

SPEC_IN_RANGE_RE = re.compile(
    r"(.{0,60}?(?:校准规范|检定规程|校准规程).{0,120}?(?:JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+)",
    re.I
)
SPEC_WORD_RE = re.compile(r"(校准规范|检定规程|校准规程)", re.I)

MEAS_RE = re.compile(
    r"("
    r"(?:\S{1,24}?)"
    r"(?:测量|误差|不确定度|稳定度|分辨力|灵敏度|线性|非线性|漂移|噪声|相噪|相位噪声|谐波|失真|失真度|频响|频率|幅度|电平|电压|电流|电阻|功率|增益|驻波比|频谱纯度|时延|上升时间|带宽|输入阻抗|校准信号频率|校准信号电平)"
    r")"
)

MEAS_RE_EXTRA = re.compile(
    r"([0-9A-Za-z\\u4e00-\\u9fff（）()\\-\\/]{{2,40}}?(频谱纯度|时基|频带宽度|上升时间|输入阻抗|校准信号频率|校准信号电平))",
    re.I
)

MOVE_DATE_TO_NOTE_IF_NOTE_EMPTY = True

# ========== LLM修复开关与参数 ==========
ENABLE_LLM_REPAIR = True
LLM_MAX_BLOCK_ROWS = 60
LLM_CONTEXT_HEAD = 10
LLM_CONTEXT_TAIL = 10
LLM_RETRY = 2
# =====================================

# ===================== LaTeX 清洗 =====================
SUPERSCRIPTS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")

def clean_latex(s: str) -> str:
    if s is None:
        return ""
    s = str(s)

    s = re.sub(r"\\\((.*?)\\\)", r"\1", s, flags=re.S)
    s = re.sub(r"\\\[(.*?)\\\)", r"\1", s, flags=re.S)
    s = re.sub(r"\$(.*?)\$", r"\1", s, flags=re.S)

    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", s)

    s = s.replace(r"\%", "%")

    def exp_replace(m):
        exp = m.group(1).translate(SUPERSCRIPTS)
        return f"×10{exp}"
    s = re.sub(r"\\times\s*10\^\{(-?\d+)\}", exp_replace, s)

    s = re.sub(r"\^\{(-?\d+)\}", lambda m: m.group(1).translate(SUPERSCRIPTS), s)

    s = re.sub(r"\\[a-zA-Z]+", "", s)

    s = s.replace("{", "").replace("}", "")

    s = s.replace("～", "~")
    s = re.sub(r"\s*~\s*", "~", s)

    s = re.sub(r"\s*=\s*", "=", s)

    s = re.sub(r"\s+", " ", s).strip()
    return s

def norm_range(s: str) -> str:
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

def is_blank(x) -> bool:
    if x is None:
        return True
    s = str(x).strip()
    return s == "" or s.lower() in {"nan", "none", "null"}

def strip_noise(s: str) -> str:
    if is_blank(s):
        return ""
    s = str(s)
    for w in NOISE_WORDS:
        s = s.replace(w, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s

def is_spec(s: str) -> bool:
    return bool(SPEC_RE.search(s or ""))

# ===================== 测量字段判定/修复 =====================
def looks_like_range(s: str) -> bool:
    if not s:
        return False
    return bool(RANGE_RE.search(s)) or ("~" in s) or ("～" in s)

def looks_like_u(s: str) -> bool:
    if not s:
        return False
    return bool(U_RE.search(s)) or ("U=" in s.upper())

def looks_like_date(s: str) -> bool:
    return bool(DATE_RE.search(s or ""))

def looks_like_spec(s: str) -> bool:
    return bool(SPEC_RE.search(s or "")) or bool(SPEC_WORD_RE.search(s or ""))

def normalize_meas(meas: str) -> str:
    if is_blank(meas):
        return ""
    m = strip_noise(clean_latex(meas)).strip()
    if len(m) < 2:
        return ""
    if looks_like_range(m) or looks_like_u(m) or looks_like_date(m) or looks_like_spec(m):
        return ""
    m = re.sub(r"\s+", " ", m).strip()
    return m

# ===================== HTML table 提取与展开 =====================
def extract_tables(md_text: str):
    return re.findall(r"<table.*?>.*?</table>", md_text, flags=re.S | re.I)

def html_table_to_grid(table_html: str):
    soup = BeautifulSoup(table_html, "lxml")
    table = soup.find("table")
    if not table:
        return []

    rows = table.find_all("tr")
    grid = []
    span_map = {}
    max_cols = 0

    for r_idx, tr in enumerate(rows):
        row_out = []
        c_idx = 0

        def fill_spans():
            nonlocal c_idx
            while (r_idx, c_idx) in span_map:
                val = span_map[(r_idx, c_idx)]["value"]
                left = span_map[(r_idx, c_idx)]["rows_left"]
                row_out.append(val)
                if left > 1:
                    span_map[(r_idx + 1, c_idx)] = {"value": val, "rows_left": left - 1}
                span_map.pop((r_idx, c_idx), None)
                c_idx += 1

        fill_spans()
        cells = tr.find_all(["td", "th"])
        for cell in cells:
            fill_spans()
            text = cell.get_text(separator=" ", strip=True)
            rowspan = int(cell.get("rowspan", 1))
            colspan = int(cell.get("colspan", 1))

            for _ in range(colspan):
                row_out.append(text)
                if rowspan > 1:
                    span_map[(r_idx + 1, c_idx)] = {"value": text, "rows_left": rowspan - 1}
                c_idx += 1

        fill_spans()
        max_cols = max(max_cols, len(row_out))
        grid.append(row_out)

    for r in grid:
        if len(r) < max_cols:
            r.extend([""] * (max_cols - len(r)))
    return grid

def normalize_to_8cols(grid):
    out = []
    for row in grid:
        row = [clean_latex(x) for x in row]
        if len(row) >= 8:
            out.append(row[:8])
        else:
            out.append(row + [""] * (8 - len(row)))
    return out

def rows_to_records(rows8):
    records = []
    for r in rows8:
        if [x.strip() for x in r] == EXPECTED_COLS:
            continue
        records.append(dict(zip(EXPECTED_COLS, r)))
    return records

# ===================== 从范围列剥离规范 =====================
def split_spec_from_range(rec: dict) -> dict:
    spec = (rec.get("校准规范") or "").strip()
    rng  = (rec.get("测量范围") or "").strip()
    if not rng:
        return rec

    m = SPEC_IN_RANGE_RE.search(rng)
    if m:
        head = m.group(1).strip()
        tail = rng.replace(head, "").strip()
        if is_blank(spec):
            rec["校准规范"] = head
        rec["测量范围"] = tail
        return rec

    if SPEC_WORD_RE.search(rng) and is_blank(spec):
        mm = re.search(r"(.{0,80}?(?:校准规范|检定规程|校准规程).{0,100})", rng)
        if mm:
            head = mm.group(1).strip()
            tail = rng.replace(head, "").strip()
            rec["校准规范"] = head
            rec["测量范围"] = tail
    return rec

def harvest_from_any_fields(r: dict):
    fields = ["被测量","校准规范","测量范围","扩展不确定度 (k=2)","说明","生效日期"]
    pool = " ".join([(r.get(k) or "").strip() for k in fields if (r.get(k) or "").strip()])
    pool = strip_noise(pool)
    pool = clean_latex(pool)
    pool = pool.replace("～", "~")
    pool = re.sub(r"\s+", " ", pool).strip()

    if is_blank(r.get("测量范围")):
        m = RANGE_RE.search(pool)
        if m:
            r["测量范围"] = m.group(1).strip()

    if is_blank(r.get("扩展不确定度 (k=2)")):
        um = U_RE.search(pool)
        if um:
            r["扩展不确定度 (k=2)"] = um.group(1).strip()

    if is_blank(r.get("生效日期")):
        dm = DATE_RE.search(pool)
        if dm:
            r["生效日期"] = dm.group(1).strip()

    if is_blank(r.get("校准规范")):
        sm = SPEC_IN_RANGE_RE.search(pool)
        if sm:
            r["校准规范"] = sm.group(1).strip()
        else:
            sm2 = SPEC_RE.search(pool)
            if sm2:
                r["校准规范"] = sm2.group(0).strip()

    return r

def repair_row_misalignment(rec: dict) -> dict:
    r = dict(rec)
    for k in EXPECTED_COLS:
        r[k] = clean_latex(r.get(k, "")).strip()

    r = split_spec_from_range(r)

    rng = (r.get("测量范围") or "").strip()
    u   = (r.get("扩展不确定度 (k=2)") or "").strip()

    if is_blank(u) and rng:
        um = U_RE.search(rng)
        if um:
            r["扩展不确定度 (k=2)"] = um.group(1).strip()
            r["测量范围"] = re.sub(U_RE, " ", rng).strip()

    u = (r.get("扩展不确定度 (k=2)") or "").strip()
    if u and is_blank(r.get("生效日期")):
        dm = DATE_RE.search(u)
        if dm:
            r["生效日期"] = dm.group(1)
            r["扩展不确定度 (k=2)"] = u.replace(dm.group(1), " ").strip()

    rng = (r.get("测量范围") or "").strip()
    if rng and is_blank(r.get("生效日期")):
        dm = DATE_RE.search(rng)
        if dm:
            r["生效日期"] = dm.group(1)
            r["测量范围"] = rng.replace(dm.group(1), " ").strip()

    meas_key, spec_key, range_key, u_key, note_key, date_key = (
        EXPECTED_COLS[2], EXPECTED_COLS[3], EXPECTED_COLS[4], EXPECTED_COLS[5], EXPECTED_COLS[6], EXPECTED_COLS[7]
    )

    meas = (r.get(meas_key) or "").strip()
    if meas:
        if is_blank(r.get(range_key)) and looks_like_range(meas):
            r[range_key] = meas
            meas = ""
        if is_blank(r.get(u_key)) and looks_like_u(meas):
            r[u_key] = meas
            meas = ""
        if is_blank(r.get(date_key)) and looks_like_date(meas):
            dm = DATE_RE.search(meas)
            r[date_key] = dm.group(1) if dm else meas
            meas = ""
        if is_blank(r.get(spec_key)) and looks_like_spec(meas):
            r[spec_key] = meas
            meas = ""

    note = (r.get(note_key) or "").strip()
    if note and is_blank(r.get(date_key)) and looks_like_date(note):
        dm = DATE_RE.search(note)
        r[date_key] = dm.group(1) if dm else note
        if dm:
            r[note_key] = note.replace(dm.group(1), " ").strip()

    r[meas_key] = normalize_meas(meas)

    r = harvest_from_any_fields(r)
    return r

# ===================== blob 判定 & 拆分 =====================
def looks_like_blob(rec: dict) -> bool:
    text = " ".join([rec.get(k,"") or "" for k in EXPECTED_COLS])
    text = strip_noise(text)
    if len(DATE_RE.findall(text)) >= 2:
        return True
    if len(re.findall(r"U(?:_?rel)?\s*=", text, flags=re.I)) >= 2:
        return True
    return False

def infer_meas(left_ctx: str, current_meas: str) -> str:
    left_ctx = strip_noise(left_ctx or "")
    if not left_ctx:
        return current_meas
    left_ctx = re.sub(r"(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+", " ", left_ctx, flags=re.I)
    left_ctx = re.sub(r"\b\d+\*", " ", left_ctx)
    left_ctx = re.sub(r"\s+", " ", left_ctx).strip()

    hits = list(MEAS_RE.finditer(left_ctx))
    if hits:
        return hits[-1].group(1).strip()
    return current_meas

def _clean_ctx_for_meas(ctx: str) -> str:
    s = clean_latex(strip_noise(ctx or ""))
    s = re.sub(SPEC_RE, " ", s)
    s = re.sub(DATE_RE, " ", s)
    s = re.sub(U_RE, " ", s)
    s = s.replace("锝?, "~")
    s = re.sub(RANGE_RE, " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def infer_meas(left_ctx: str, current_meas: str) -> str:
    ctx = _clean_ctx_for_meas(left_ctx)
    if not ctx:
        return current_meas

    hits = list(MEAS_RE.finditer(ctx))
    if not hits:
        hits = list(MEAS_RE_EXTRA.finditer(ctx))
    if hits:
        cand = hits[-1].group(1).strip()
        cand = normalize_meas(cand)
        if cand:
            return cand
    return current_meas

def explode_long_blob_with_pos(text: str):
    t = strip_noise(text)
    if not t:
        return []
    t = t.replace("～", "~")
    t = re.sub(r"\s+", " ", t).strip()

    triple_re = re.compile(
        r"(?P<range>" + RANGE_RE.pattern + r")\s*(?P<u>" + U_RE.pattern + r")\s*(?P<date>" + DATE_RE.pattern + r")",
        re.I
    )

    items = []
    for m in triple_re.finditer(t):
        items.append({
            "range": (m.group("range") or "").strip(),
            "uncertainty": (m.group("u") or "").strip(),
            "date": (m.group("date") or "").strip(),
            "start": m.start()
        })
    return items

def expand_blob_records_v2(records):
    out = []
    for r in records:
        rr = dict(r)
        if looks_like_blob(rr):
            blob = " ".join([rr.get(k,"") or "" for k in EXPECTED_COLS])
            items = explode_long_blob_with_pos(blob)
            if items:
                current_meas = (rr.get("被测量") or "").strip()
                for it in items:
                    left_ctx = blob[max(0, it["start"] - 120):it["start"]]
                    meas = infer_meas(left_ctx, current_meas)
                    if meas:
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

# ===================== 继承/防污染 =====================
def fix_records(records):
    fixed = []
    last_idx = ""
    last_inst = ""
    current_inst = ("", "")
    current_spec = ""
    current_meas = ""

    for rec in records:
        r = dict(rec)

        if is_blank(r["序号"]):
            r["序号"] = last_idx
        else:
            last_idx = r["序号"]

        if is_blank(r["测量仪器名称"]):
            r["测量仪器名称"] = last_inst
        else:
            last_inst = r["测量仪器名称"]

        for k in EXPECTED_COLS:
            r[k] = clean_latex(r.get(k, "")).strip()

        r = repair_row_misalignment(r)

        inst_key = (r["序号"].strip(), r["测量仪器名称"].strip())

        if inst_key != current_inst:
            current_inst = inst_key
            current_spec = r["校准规范"] if is_spec(r["校准规范"]) else ""
            current_meas = ""

        if is_spec(r["校准规范"]):
            current_spec = r["校准规范"]
        else:
            if current_spec and is_blank(r["校准规范"]):
                r["校准规范"] = current_spec

        meas_raw = (r.get("被测量") or "").strip()
        # ✅ 噪声/太短 不进入缓存
        if meas_raw and (not any(w in meas_raw for w in NOISE_WORDS)) and (len(meas_raw) > 1):
            current_meas = meas_raw
        elif is_blank(meas_raw) and current_meas:
            r["被测量"] = current_meas

        # Normalize/override "被测量" after rule fixes to avoid noise carry-over.
        meas_key = EXPECTED_COLS[2]
        current_meas = normalize_meas(current_meas)
        meas_raw2 = normalize_meas(r.get(meas_key))
        if meas_raw2:
            current_meas = meas_raw2
            r[meas_key] = meas_raw2
        elif current_meas:
            r[meas_key] = current_meas

        fixed.append(r)

    return fixed

# ===================== 输出 TXT =====================
def pick_main_spec(rows):
    specs = [x.get("校准规范", "").strip() for x in rows if not is_blank(x.get("校准规范", ""))]
    if not specs:
        return ""
    return Counter(specs).most_common(1)[0][0]

def build_txt(records):
    groups = defaultdict(list)
    for r in records:
        idx = (r.get("序号") or "").strip()
        inst = (r.get("测量仪器名称") or "").strip()
        if is_blank(inst):
            continue
        groups[(idx, inst)].append(r)

    def sort_key(k):
        idx = k[0] or ""
        m = re.match(r"^\d+", idx)
        num = int(m.group(0)) if m else 10**9
        return (num, k[1])

    keys_sorted = sorted(groups.keys(), key=sort_key)

    out_lines = []
    for (idx, inst) in keys_sorted:
        rows = groups[(idx, inst)]

        out_lines.append("---")
        out_lines.append("")
        out_lines.append(f"关于测量仪器“{inst}”（序号：{idx or '—'}），其校准能力详情如下：")
        out_lines.append("")
        main_spec = pick_main_spec(rows)
        out_lines.append(f"遵循的主要校准规范是“{main_spec or ''}”。")
        out_lines.append("")

        current_meas = ""
        for r in rows:
            meas = (r.get("被测量") or "").strip()
            rng  = norm_range(r.get("测量范围", ""))
            u    = clean_latex(r.get("扩展不确定度 (k=2)", "") or "")
            note = (r.get("说明") or "").strip()
            date = (r.get("生效日期") or "").strip()

            if is_blank(meas):
                meas = current_meas
            else:
                current_meas = meas

            if all(is_blank(x) for x in [meas, rng, u, note, date]):
                continue

            if MOVE_DATE_TO_NOTE_IF_NOTE_EMPTY and is_blank(note) and not is_blank(date):
                note_to_print = date
                date_to_print = ""
            else:
                note_to_print = note
                date_to_print = date

            out_lines.append(
                f"对于被测量“{meas or ''}”，测量范围是“{rng or ''}”，扩展不确定度(k=2)为“{u or ''}”。 "
                f"特别说明为：“{note_to_print or ''}”。 生效日期为“{date_to_print or ''}”。"
            )

        out_lines.append("")
        out_lines.append("")

    return "\n".join(out_lines)

# ===================== 质量检查：输出 bad_rows.json =====================
def row_bad_reasons(r: dict):
    reasons = []
    meas = (r.get("被测量") or "").strip()
    spec = (r.get("校准规范") or "").strip()
    rng  = (r.get("测量范围") or "").strip()
    u    = (r.get("扩展不确定度 (k=2)") or "").strip()
    d    = (r.get("生效日期") or "").strip()

    if rng and U_RE.search(rng):
        reasons.append("RANGE_HAS_U")

    if is_blank(u) and rng and (RANGE_RE.search(rng) or "~" in rng or "～" in rng):
        reasons.append("U_MISSING_BUT_RANGE_PRESENT")

    if is_blank(d):
        joined = " ".join([r.get(k, "") or "" for k in EXPECTED_COLS])
        if DATE_RE.search(joined):
            reasons.append("DATE_MISSING_BUT_FOUND_ELSEWHERE")

    if is_blank(spec):
        joined = " ".join([r.get(k, "") or "" for k in EXPECTED_COLS])
        if SPEC_RE.search(joined) or SPEC_WORD_RE.search(joined):
            reasons.append("SPEC_MISSING_BUT_HINT_EXISTS")

    if is_blank(meas):
        reasons.append("MEAS_MISSING")

    joined = " ".join([r.get(k, "") or "" for k in EXPECTED_COLS])
    if any(w in joined for w in NOISE_WORDS):
        reasons.append("NOISE_WORD_REMAINS")

    if meas and any(w in meas for w in NOISE_WORDS):
        reasons.append("MEAS_IS_NOISE")
    if meas and len(meas) <= 1:
        reasons.append("MEAS_TOO_SHORT")

    if is_blank(rng) and (not is_blank(u) or not is_blank(d)):
        reasons.append("RANGE_MISSING_BUT_U_OR_DATE_PRESENT")

    return reasons

def collect_bad_rows(records):
    bad = []
    for i, r in enumerate(records):
        reasons = row_bad_reasons(r)
        if reasons:
            bad.append({
                "_idx": i,
                "_reasons": reasons,
                **{k: r.get(k, "") for k in EXPECTED_COLS}
            })
    return bad

# ===================== LLM Repair (DeepSeek) =====================
def llm_client():
    if not API_KEY or API_KEY == "":
        raise RuntimeError("缺少 DEEPSEEK_API_KEY：建议放到环境变量里。")
    return OpenAI(api_key=API_KEY, base_url=API_BASE)

def validate_record(r: dict) -> bool:
    if not isinstance(r, dict):
        return False
    for k in EXPECTED_COLS:
        if k not in r:
            return False

    meas = (r.get("被测量") or "").strip()
    spec = (r.get("校准规范") or "").strip()
    rng  = (r.get("测量范围") or "").strip()
    u    = (r.get("扩展不确定度 (k=2)") or "").strip()
    d    = (r.get("生效日期") or "").strip()

    if meas and any(w in meas for w in NOISE_WORDS):
        return False
    if meas and len(meas) == 1:
        return False

    if rng and U_RE.search(rng):
        return False

    # u 允许多样，只要包含 U 和 =（更稳，不容易误杀）
    if u and (("=" not in u) or ("U" not in u.upper())):
        return False

    if d and (not DATE_RE.fullmatch(d.strip())):
        return False

    if spec and (not SPEC_RE.search(spec)) and (not SPEC_WORD_RE.search(spec)):
        return False

    return True

def validate_records(records) -> bool:
    if not isinstance(records, list) or len(records) == 0:
        return False
    return all(validate_record(r) for r in records)

def make_llm_prompt(inst_key, block_rows, bad_row_indexes_in_block):
    idx, inst = inst_key

    if bad_row_indexes_in_block:
        lo = max(0, min(bad_row_indexes_in_block) - LLM_CONTEXT_HEAD)
        hi = min(len(block_rows), max(bad_row_indexes_in_block) + 1 + LLM_CONTEXT_TAIL)
    else:
        lo, hi = 0, min(len(block_rows), LLM_MAX_BLOCK_ROWS)

    window = block_rows[lo:hi]
    if len(window) > LLM_MAX_BLOCK_ROWS:
        window = window[:LLM_MAX_BLOCK_ROWS]

    payload = {
        "instrument": {"序号": idx, "测量仪器名称": inst},
        "columns": EXPECTED_COLS,
        "rows": window,
        "task": {
            "goal": "修复表格错列/断行/噪声污染；必要时拆分一行中的多组能力；尤其修复“被测量”字段。",
            "constraints": [
                "Do not use range/U/date/spec/noise as 被测量; if missing, inherit the nearest valid 被测量 within the same instrument block.",
                "只能从给定rows内容抽取/重排/拆分，不得编造新的数值/单位/日期。",
                "输出必须是 JSON，且顶层为 list，每个元素都包含8个固定字段。",
                "如果发现“被测量”被拆成碎片（例如 '电' 或 '表频响'），应结合上下文合并成完整测量量短语（例如 '不平衡电压表电压'、'不平衡电压表频响'）。",
                "如果某段出现噪声词（如 中国合格评定认可/CNAS/认可 等），不得把它当作被测量。",
                "每条记录尽量满足：测量范围像范围，扩展不确定度像 U_rel=...，日期像 YYYY-MM-DD。",
            ]
        }
    }

    system = (
        "你是一个“表格纠错器”，负责把已解析但错列/断行的计量能力表修正为规范结构。"
        "你必须严格输出 JSON，不要输出任何解释性文字。"
    )
    user = (
        "请修复下面这个仪器块的 rows，返回修复后的 records（list[dict]）。\n"
        "注意：重点修复“被测量”字段（例如把 '电'/'表频响' 等补全为上下文合理的完整短语）。\n"
        "输入：\n" + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n\n输出：只输出 JSON（list[dict]），不要包裹在markdown代码块里。"
    )
    return system, user, (lo, hi)

def call_llm_repair(inst_key, block_rows, bad_row_indexes_in_block, progress_cb=None):
    client = llm_client()
    system, user, window_span = make_llm_prompt(inst_key, block_rows, bad_row_indexes_in_block)

    last_err = None
    for attempt in range(LLM_RETRY + 1):
        if progress_cb:
            progress_cb({"try": f"{attempt+1}/{LLM_RETRY+1}"})

        try:
            resp = client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.0,
            )
            content = resp.choices[0].message.content.strip()
            repaired = json.loads(content)

            if validate_records(repaired):
                normed = []
                for r in repaired:
                    rr = {k: clean_latex(r.get(k, "")).strip() for k in EXPECTED_COLS}
                    rr["测量范围"] = rr["测量范围"].replace("~", "～")
                    normed.append(rr)
                return True, normed, {"window_span": window_span, "raw": content, "attempts": attempt + 1}

            last_err = f"LLM 输出未通过校验（attempt={attempt+1}）"
        except Exception as e:
            last_err = f"LLM 调用/解析失败（attempt={attempt+1}）：{e}"

    return False, None, {"error": last_err, "window_span": window_span, "attempts": LLM_RETRY + 1}

def group_by_instrument(records):
    groups = defaultdict(list)
    for i, r in enumerate(records):
        key = ((r.get("序号") or "").strip(), (r.get("测量仪器名称") or "").strip())
        groups[key].append((i, r))
    return groups

def instrument_key_of_record(r):
    return ((r.get("序号") or "").strip(), (r.get("测量仪器名称") or "").strip())

# ✅ 关键：一次性 patch 重建（允许 LLM 改变块行数，且不索引漂移）
def apply_llm_repairs(records, bad_rows):
    if not bad_rows:
        return records, []

    bad_idxs = sorted({b["_idx"] for b in bad_rows})

    inst_to_bad = defaultdict(list)
    for bi in bad_idxs:
        if 0 <= bi < len(records):
            inst_to_bad[instrument_key_of_record(records[bi])].append(bi)

    groups = group_by_instrument(records)
    logs = []

    patches = []  # [(start, end, replacement_rows)]
    items = list(inst_to_bad.items())
    pbar = tqdm(items, total=len(items), ncols=120, desc="LLM 修复仪器块")

    for inst_key, bad_abs_idxs in pbar:
        idx, inst = inst_key
        pbar.set_description(f"LLM修复 idx={idx} {inst[:22]}")

        if inst_key not in groups:
            pbar.set_postfix({"skip": "no_group"})
            continue

        pairs = groups[inst_key]
        abs_indices = [p[0] for p in pairs]
        block_rows = [p[1] for p in pairs]

        start = min(abs_indices)
        end = max(abs_indices)
        if abs_indices != list(range(start, end + 1)):
            logs.append({
                "instrument_key": {"序号": idx, "测量仪器名称": inst},
                "bad_abs_idxs": bad_abs_idxs,
                "llm_ok": False,
                "skipped_reason": "instrument block indices not contiguous; skip replace",
            })
            pbar.set_postfix({"skip": "non_contig"})
            continue

        abs_to_block = {ai: j for j, ai in enumerate(abs_indices)}
        bad_in_block = [abs_to_block[x] for x in bad_abs_idxs if x in abs_to_block]

        # ✅ 合并 postfix，避免覆盖抖动
        postfix_state = {"try": "-", "ok": "-", "sec": "-", "rows": len(block_rows), "attempts": "-"}
        def merge_postfix(d):
            postfix_state.update(d)
            pbar.set_postfix(postfix_state)

        t0 = time.time()
        ok, repaired_block, meta = call_llm_repair(
            inst_key, block_rows, bad_in_block,
            progress_cb=merge_postfix
        )
        cost = time.time() - t0

        merge_postfix({"ok": ok, "sec": f"{cost:.1f}", "attempts": meta.get("attempts", "-")})

        logs.append({
            "instrument_key": {"序号": idx, "测量仪器名称": inst},
            "bad_abs_idxs": bad_abs_idxs,
            "bad_in_block": bad_in_block,
            "llm_ok": ok,
            "meta": meta,
            "before_block": block_rows,
            "after_block": repaired_block if ok else None,
            "span": {"start": start, "end": end},
        })

        if ok:
            patches.append((start, end, repaired_block))

    pbar.close()

    # ✅ 从后往前应用 patch，避免前面替换改变后面区间
    patched = list(records)
    patches.sort(key=lambda x: x[0], reverse=True)
    for start, end, rep in patches:
        patched = patched[:start] + rep + patched[end+1:]

    return patched, logs

# ===================== main =====================
def main():
    md_file = Path(MD_PATH)
    assert md_file.exists(), f"MD_PATH 不存在：{MD_PATH}"

    text = md_file.read_text(encoding="utf-8", errors="ignore")
    tables = extract_tables(text)
    if not tables:
        raise RuntimeError("未在 MD 中找到 <table>...</table>，请确认输入文件格式。")

    all_records = []
    for t in tqdm(tables, desc="解析HTML表格", ncols=110):
        grid = html_table_to_grid(t)
        if not grid:
            continue
        rows8 = normalize_to_8cols(grid)
        records = rows_to_records(rows8)
        all_records.extend(records)

    fixed1 = fix_records(all_records)
    expanded = expand_blob_records_v2(fixed1)
    fixed2 = fix_records(expanded)

    Path(OUT_JSON).parent.mkdir(parents=True, exist_ok=True)
    Path(OUT_JSON).write_text(json.dumps(fixed2, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(OUT_TXT).write_text(build_txt(fixed2), encoding="utf-8")

    bad = collect_bad_rows(fixed2)
    Path(BAD_ROWS_JSON).write_text(json.dumps(bad, ensure_ascii=False, indent=2), encoding="utf-8")

    print("RULE DONE")
    print("MD       :", MD_PATH)
    print("TXT      :", OUT_TXT)
    print("JSON     :", OUT_JSON)
    print("BAD_ROWS :", BAD_ROWS_JSON, f"(count={len(bad)})")

    if ENABLE_LLM_REPAIR and bad:
        repaired, logs = apply_llm_repairs(fixed2, bad)

        # LLM修复后再跑一次规则fix（保证字段规范、继承一致）
        repaired2 = fix_records(repaired)

        bad2 = collect_bad_rows(repaired2)

        Path(OUT_JSON_REPAIRED).write_text(json.dumps(repaired2, ensure_ascii=False, indent=2), encoding="utf-8")
        Path(OUT_TXT_REPAIRED).write_text(build_txt(repaired2), encoding="utf-8")
        Path(REPAIR_LOG_JSON).write_text(json.dumps({
            "llm_model": MODEL,
            "api_base": API_BASE,
            "before_bad_count": len(bad),
            "after_bad_count": len(bad2),
            "repairs": logs
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        print("LLM REPAIR DONE")
        print("JSON_REPAIRED:", OUT_JSON_REPAIRED)
        print("TXT_REPAIRED :", OUT_TXT_REPAIRED)
        print("REPAIR_LOG  :", REPAIR_LOG_JSON)
        print("BAD_COUNT   :", len(bad), "->", len(bad2))
    else:
        print("LLM REPAIR SKIPPED (no bad rows or disabled)")

if __name__ == "__main__":
    main()

