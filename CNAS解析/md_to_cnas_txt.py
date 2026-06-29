import re
import json
from pathlib import Path
from collections import defaultdict, Counter
from bs4 import BeautifulSoup

# ===================== 配置：改这里 =====================
MD_PATH  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\text01.md"
OUT_TXT  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\final_output.txt"
OUT_JSON = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\final_output.json"
BAD_ROWS_JSON = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\bad_rows.json"
# =======================================================

EXPECTED_COLS = ["序号","测量仪器名称","被测量","校准规范","测量范围","扩展不确定度 (k=2)","说明","生效日期"]

# ===================== 通用模式 =====================
NOISE_WORDS = ("中国合格评定认可", "合格评定认可", "合格评定", "CNAS", "认可", "委员会", "国家认可", "可确认可")

SPEC_RE = re.compile(r"(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+", re.I)
DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})", re.I)

U_RE = re.compile(
    r"(U(?:_?rel)?\s*\)?\s*=\s*[^，。;\s]+(?:%|dB|Hz|kHz|MHz|GHz|ns|ps|ms|s|V|mV|uV|A|mA|Ω)?)",
    re.I
)

# 覆盖：0.3%~100% (5Hz~10Hz)、(1~2.2)mV (100Hz~10kHz)、0.04%(5Hz~10Hz) 等
RANGE_RE = re.compile(
    r"(\(?\s*[-+]?\d+(?:\.\d+)?\s*(?:%|mV|uV|V|A|mA|Ω|dB)?\s*~\s*[-+]?\d+(?:\.\d+)?\s*(?:%|mV|uV|V|A|mA|Ω|dB)?\s*\)?"
    r"(?:\s*\([^\)]*\))?)",
    re.I
)

SPEC_IN_RANGE_RE = re.compile(
    r"(.{0,60}?(?:校准规范|检定规程|校准规程).{0,120}?(?:JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+)",
    re.I
)
SPEC_WORD_RE = re.compile(r"(校准规范|检定规程|校准规程)", re.I)

# ✅ 关键：测量量推断（贪婪，尽量取“完整短语”）
# - 先匹配一段“可能的测量量短语”(2~40字符)，必须以关键词结尾
# - 关键词集合尽量覆盖常见 CNAS 能力表
MEAS_KEYWORDS = (
    "失真度", "失真", "频响", "频率", "幅度", "电平", "电压", "电流", "电阻", "功率",
    "增益", "驻波比", "相位", "噪声", "谐波", "相噪", "相位噪声", "线性", "非线性",
    "稳定度", "漂移", "分辨力", "灵敏度", "带宽", "时延", "上升时间", "输入阻抗",
    "调幅深度", "调频频偏", "调相相偏", "脉冲调制通断比"
)
MEAS_RE = re.compile(
    rf"([0-9A-Za-z\u4e00-\u9fff（）()·\-/]{{2,40}}(?:{'|'.join(map(re.escape, MEAS_KEYWORDS))}))",
    re.I
)

MOVE_DATE_TO_NOTE_IF_NOTE_EMPTY = True

# ===================== LaTeX 清洗 =====================
SUPERSCRIPTS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")

def clean_latex(s: str) -> str:
    if s is None:
        return ""
    s = str(s)

    s = re.sub(r"\\\((.*?)\\\)", r"\1", s, flags=re.S)
    s = re.sub(r"\\\[(.*?)\\\]", r"\1", s, flags=re.S)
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

    # 统一范围符号为 ~，后续再格式化成 ～ 输出
    s = s.replace("～", "~")
    s = re.sub(r"\s*~\s*", "~", s)

    # 等号空格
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

def looks_like_accreditation(s: str) -> bool:
    s = (s or "").strip()
    if not s:
        return False
    return any(w in s for w in NOISE_WORDS) and (not is_spec(s))

# ✅ 关键：测量量有效性（通用）
def is_valid_meas(meas: str) -> bool:
    if is_blank(meas):
        return False
    m = str(meas).strip()
    if len(m) < 2:
        return False
    if any(w in m for w in NOISE_WORDS):
        return False
    # 纯标点/纯数字这种也不要
    if re.fullmatch(r"[\W_]+", m) or re.fullmatch(r"\d+", m):
        return False
    return True

def normalize_meas(meas: str) -> str:
    """把“认可噪声/过短/脏尾巴”清掉，返回干净测量量；无法修复返回空"""
    if is_blank(meas):
        return ""
    m = strip_noise(clean_latex(meas)).strip()
    # 清掉明显残片（比如单字“电”）
    if len(m) < 2:
        return ""
    # 去掉多余空格
    m = re.sub(r"\s+", " ", m).strip()
    # 如果仍然像认可噪声
    if any(w in m for w in NOISE_WORDS):
        return ""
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
    """
    通用：从任意字段里“抠”出 range / U / date / spec
    注意：这里不填被测量（避免误把噪声当测量量）
    """
    fields = ["被测量","校准规范","测量范围","扩展不确定度 (k=2)","说明","生效日期"]
    pool_parts = []
    for k in fields:
        v = (r.get(k) or "").strip()
        if v:
            pool_parts.append(v)

    pool = " ".join(pool_parts)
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
    """
    通用错列修复：range/u/date/spec 修复 + 被测量不乱清空
    """
    r = dict(rec)

    for k in EXPECTED_COLS:
        r[k] = clean_latex(r.get(k, "")).strip()

    r = split_spec_from_range(r)

    rng = (r.get("测量范围") or "").strip()
    u   = (r.get("扩展不确定度 (k=2)") or "").strip()

    # A) range 里只有 U=... → 挪到不确定度列
    if is_blank(u) and rng:
        um = U_RE.search(rng)
        if um:
            r["扩展不确定度 (k=2)"] = um.group(1).strip()
            r["测量范围"] = re.sub(U_RE, " ", rng).strip()

    # B) U 列夹日期 → 挪到生效日期
    u = (r.get("扩展不确定度 (k=2)") or "").strip()
    if u and is_blank(r.get("生效日期")):
        dm = DATE_RE.search(u)
        if dm:
            r["生效日期"] = dm.group(1)
            r["扩展不确定度 (k=2)"] = u.replace(dm.group(1), " ").strip()

    # C) range 列夹日期 → 挪到生效日期
    rng = (r.get("测量范围") or "").strip()
    if rng and is_blank(r.get("生效日期")):
        dm = DATE_RE.search(rng)
        if dm:
            r["生效日期"] = dm.group(1)
            r["测量范围"] = rng.replace(dm.group(1), " ").strip()

    # D) 从所有字段补齐 range/u/date/spec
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

    # E) 被测量清洗（只做“去噪/过短”，不做“强推断”）
    r["被测量"] = normalize_meas(r.get("被测量", ""))

    return r

# ===================== blob 判定 & 拆分 =====================
def looks_like_blob(rec: dict) -> bool:
    text = " ".join([
        rec.get("被测量","") or "",
        rec.get("校准规范","") or "",
        rec.get("测量范围","") or "",
        rec.get("扩展不确定度 (k=2)","") or "",
        rec.get("说明","") or "",
        rec.get("生效日期","") or "",
    ])
    text = strip_noise(text)
    if len(DATE_RE.findall(text)) >= 2:
        return True
    if len(re.findall(r"U(?:_?rel)?\s*=", text, flags=re.I)) >= 2:
        return True
    return False

def _clean_ctx_for_meas(ctx: str) -> str:
    """把上下文里会干扰测量量识别的东西都抹掉"""
    s = clean_latex(strip_noise(ctx or ""))
    s = re.sub(SPEC_RE, " ", s)
    s = re.sub(DATE_RE, " ", s)
    s = re.sub(U_RE, " ", s)
    # 抹掉范围块（避免把“0.3%～100%”这种当测量量的一部分）
    s = s.replace("～", "~")
    s = re.sub(RANGE_RE, " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def infer_meas(left_ctx: str, current_meas: str) -> str:
    """
    ✅ 通用测量量推断：从 left_ctx 里找最后一个“长短语 + 关键词”
    """
    ctx = _clean_ctx_for_meas(left_ctx)
    if not ctx:
        return current_meas

    hits = list(MEAS_RE.finditer(ctx))
    if hits:
        cand = hits[-1].group(1).strip()
        cand = normalize_meas(cand)
        if is_valid_meas(cand):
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
            blob = " ".join([
                rr.get("被测量","") or "",
                rr.get("校准规范","") or "",
                rr.get("测量范围","") or "",
                rr.get("扩展不确定度 (k=2)","") or "",
                rr.get("说明","") or "",
                rr.get("生效日期","") or "",
            ])

            items = explode_long_blob_with_pos(blob)
            if items:
                current_meas = normalize_meas(rr.get("被测量") or "")
                for it in items:
                    left_ctx = blob[max(0, it["start"] - 160):it["start"]]
                    meas = infer_meas(left_ctx, current_meas)
                    if is_valid_meas(meas):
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

        # rowspan 继承：序号/仪器名
        if is_blank(r["序号"]):
            r["序号"] = last_idx
        else:
            last_idx = r["序号"]

        if is_blank(r["测量仪器名称"]):
            r["测量仪器名称"] = last_inst
        else:
            last_inst = r["测量仪器名称"]

        # 清洗
        for k in EXPECTED_COLS:
            r[k] = clean_latex(r.get(k, "")).strip()

        # 通用列修复
        r = repair_row_misalignment(r)

        inst_key = (r["序号"].strip(), r["测量仪器名称"].strip())

        # 新仪器块：重置缓存
        if inst_key != current_inst:
            current_inst = inst_key
            current_spec = r["校准规范"] if is_spec(r["校准规范"]) else ""
            current_meas = ""

        # 规范继承
        if is_spec(r["校准规范"]):
            current_spec = r["校准规范"]
        else:
            if current_spec and is_blank(r["校准规范"]):
                r["校准规范"] = current_spec

        # ✅ 被测量继承（核心：无效值不允许污染 current_meas）
        meas_raw = normalize_meas(r.get("被测量") or "")
        if is_valid_meas(meas_raw):
            current_meas = meas_raw
            r["被测量"] = meas_raw
        else:
            r["被测量"] = current_meas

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
            meas = normalize_meas(r.get("被测量") or "")
            rng  = norm_range(r.get("测量范围", ""))
            u    = clean_latex(r.get("扩展不确定度 (k=2)", "") or "")
            note = (r.get("说明") or "").strip()
            date = (r.get("生效日期") or "").strip()

            if is_valid_meas(meas):
                current_meas = meas
            else:
                meas = current_meas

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

    # ✅ 新增：测量量无效（长度过短/噪声）
    if not is_valid_meas(meas):
        reasons.append("MEAS_INVALID_OR_MISSING")

    joined = " ".join([r.get(k, "") or "" for k in EXPECTED_COLS])
    if any(w in joined for w in NOISE_WORDS):
        reasons.append("NOISE_WORD_REMAINS")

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
                "序号": r.get("序号",""),
                "测量仪器名称": r.get("测量仪器名称",""),
                "被测量": r.get("被测量",""),
                "校准规范": r.get("校准规范",""),
                "测量范围": r.get("测量范围",""),
                "扩展不确定度 (k=2)": r.get("扩展不确定度 (k=2)",""),
                "说明": r.get("说明",""),
                "生效日期": r.get("生效日期",""),
            })
    return bad

# ===================== main =====================
def main():
    md_file = Path(MD_PATH)
    assert md_file.exists(), f"MD_PATH 不存在：{MD_PATH}"

    text = md_file.read_text(encoding="utf-8", errors="ignore")
    tables = extract_tables(text)
    if not tables:
        raise RuntimeError("未在 MD 中找到 <table>...</table>，请确认输入文件格式。")

    all_records = []
    for t in tables:
        grid = html_table_to_grid(t)
        if not grid:
            continue
        rows8 = normalize_to_8cols(grid)
        records = rows_to_records(rows8)
        all_records.extend(records)

    # 1) 继承 + 列修复
    fixed1 = fix_records(all_records)

    # 2) 拆 blob
    expanded = expand_blob_records_v2(fixed1)

    # 3) 再跑一遍 fix（拆出来的行也做列修复/继承）
    fixed2 = fix_records(expanded)

    # 落 JSON
    Path(OUT_JSON).parent.mkdir(parents=True, exist_ok=True)
    Path(OUT_JSON).write_text(json.dumps(fixed2, ensure_ascii=False, indent=2), encoding="utf-8")

    # 落 TXT
    txt = build_txt(fixed2)
    Path(OUT_TXT).write_text(txt, encoding="utf-8")

    # 输出 bad_rows
    bad = collect_bad_rows(fixed2)
    Path(BAD_ROWS_JSON).write_text(json.dumps(bad, ensure_ascii=False, indent=2), encoding="utf-8")

    print("DONE")
    print("MD       :", MD_PATH)
    print("TXT      :", OUT_TXT)
    print("JSON     :", OUT_JSON)
    print("BAD_ROWS :", BAD_ROWS_JSON, f"(count={len(bad)})")

if __name__ == "__main__":
    main()
