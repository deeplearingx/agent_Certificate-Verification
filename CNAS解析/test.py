# cnas_clean_to_narrative_v2.py
# Windows 本地可直接运行：pip install beautifulsoup4 lxml
import re
import json
from pathlib import Path
from bs4 import BeautifulSoup

# ===================== 配置：改这里 =====================
MD_PATH  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\text01.md"
OUT_TXT  = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\output.txt"
OUT_JSON = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\output.json"
# （可选）输出“疑似异常行”方便排查
OUT_BAD_JSON = r"D:\workspace\ai大模型开发课\文档核验\work_pdf\CNAS解析\bad_rows.json"
# =======================================================

EXPECTED_COLS = ["序号","测量仪器名称","被测量","校准规范","测量范围","扩展不确定度 (k=2)","说明","生效日期"]

# ---------- LaTeX 清洗：一次性去掉 ----------
SUPERSCRIPTS = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")

def clean_latex(s: str) -> str:
    if s is None:
        return ""
    s = str(s)

    # 去掉 \(...\) \[...\] $...$
    s = re.sub(r"\\\((.*?)\\\)", r"\1", s, flags=re.S)
    s = re.sub(r"\\\[(.*?)\\\]", r"\1", s, flags=re.S)
    s = re.sub(r"\$(.*?)\$", r"\1", s, flags=re.S)

    # \text{...} / \mathrm{...}
    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", s)

    # \% -> %
    s = s.replace(r"\%", "%")

    # \times10^{-9} -> ×10⁻⁹
    def exp_replace(m):
        exp = m.group(1).translate(SUPERSCRIPTS)
        return f"×10{exp}"
    s = re.sub(r"\\times\s*10\^\{(-?\d+)\}", exp_replace, s)

    # ^{n} -> ⁿ（只处理纯数字）
    s = re.sub(r"\^\{(-?\d+)\}", lambda m: m.group(1).translate(SUPERSCRIPTS), s)

    # 去掉残留的反斜杠命令（保守）
    s = re.sub(r"\\[a-zA-Z]+", "", s)

    # 去掉花括号
    s = s.replace("{", "").replace("}", "")

    # 工程范围符号：~ -> –（避免 LaTeX ~ 被当空格）
    s = re.sub(r"\s*~\s*", " – ", s)

    # 等号空格规范
    s = re.sub(r"\s*=\s*", " = ", s)

    # 单位前补空格（可按需扩展）
    s = re.sub(r"(\d)(Hz|kHz|MHz|GHz|dB|ns|ps|ms|s|V|mV|uV|A|mA|Ω|ohm|Ohm)", r"\1 \2", s)

    # 多空格压缩
    s = re.sub(r"\s+", " ", s).strip()
    return s

def norm_text(s: str) -> str:
    s = clean_latex(s)
    # 常见脏词归一化/去重（按需扩展）
    s = s.replace("中国合格评定认可认可", "中国合格评定认可")
    s = re.sub(r"(认可){2,}", r"\1", s)  # 连续“认可认可”->“认可”
    return s.strip()

def is_blank(s: str) -> bool:
    return (s is None) or (str(s).strip() == "") or (str(s).strip().lower() in {"nan","none","null"})

# ---------- 规范识别：白名单 ----------
SPEC_RE = re.compile(
    r"(?:(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*[\(\（]?[^\s]*\s*\d+)",
    re.IGNORECASE
)

def is_spec(s: str) -> bool:
    s = (s or "").strip()
    return bool(SPEC_RE.search(s))

# ---------- 噪声/污染识别 ----------
NOISE_WORDS = ("合格评定", "中国合格评定", "CNAS", "认可", "委员会", "国家认可", "国家认", "评定")
DATE_RE = re.compile(r"(20\d{2}[-/\.]\d{2}[-/\.]\d{2})")

def looks_like_accreditation(s: str) -> bool:
    """认可/声明类文本（非规范）"""
    s = (s or "").strip()
    if not s:
        return False
    return any(w in s for w in NOISE_WORDS) and (not is_spec(s))

def strip_noise_tail(s: str) -> str:
    """把像 'U = 1.2%委员会' 这种尾巴噪声截断掉"""
    if not s:
        return s
    for w in NOISE_WORDS:
        idx = s.find(w)
        if idx != -1:
            s = s[:idx].strip()
    return s

def sanitize_cell(s: str) -> str:
    """对任意单元格做基础清理：nan、噪声、尾巴截断"""
    if is_blank(s):
        return ""
    s = norm_text(s)

    # 极短的认可/水印类噪声（且不是真规范）直接清空
    if looks_like_accreditation(s) and len(s) <= 20:
        return ""

    # 截断尾巴噪声
    s2 = strip_noise_tail(s)
    return s2.strip()

# ---------- HTML table 解析：严格展开 rowspan/colspan（更稳版本） ----------
def extract_tables(md_text: str):
    return re.findall(r"<table.*?>.*?</table>", md_text, flags=re.S|re.I)

def html_table_to_grid(table_html: str):
    """
    更稳的 rowspan/colspan 展开：占位网格法
    - 对 rowspan 的格子在后续行预占位
    - 避免 span_map 覆盖冲突导致列漂移
    """
    soup = BeautifulSoup(table_html, "lxml")
    table = soup.find("table")
    if not table:
        return []

    rows = table.find_all("tr")
    grid = []
    pending = {}  # (row_idx, col_idx) -> value

    for r_idx, tr in enumerate(rows):
        row_out = []
        col = 0

        def ensure_len(n):
            while len(row_out) < n:
                row_out.append("")

        # 先把本行 pending 填出来
        while (r_idx, col) in pending:
            ensure_len(col + 1)
            row_out[col] = pending[(r_idx, col)]
            col += 1

        cells = tr.find_all(["td", "th"])
        for cell in cells:
            # 找下一个可用列
            while (r_idx, col) in pending:
                ensure_len(col + 1)
                row_out[col] = pending[(r_idx, col)]
                col += 1

            text = cell.get_text(separator=" ", strip=True)
            rowspan = int(cell.get("rowspan", 1))
            colspan = int(cell.get("colspan", 1))

            for _ in range(colspan):
                ensure_len(col + 1)
                row_out[col] = text

                if rowspan > 1:
                    for rr in range(1, rowspan):
                        pending[(r_idx + rr, col)] = text
                col += 1

        # 行尾继续补 pending（减少列宽抖动）
        while (r_idx, col) in pending:
            ensure_len(col + 1)
            row_out[col] = pending[(r_idx, col)]
            col += 1

        grid.append(row_out)

    max_cols = max((len(r) for r in grid), default=0)
    for r in grid:
        if len(r) < max_cols:
            r.extend([""] * (max_cols - len(r)))
    return grid

def normalize_to_8cols(grid):
    out = []
    for r in grid:
        r = [sanitize_cell(x) for x in r]  # 先清洗再截断
        if len(r) >= 8:
            out.append(r[:8])
        else:
            out.append(r + [""] * (8 - len(r)))
    return out

def is_section_row(row8):
    """像 '六、无线电测量仪器' 这种章节行：通常只有第1列有字，其他为空，且包含 '、' """
    non_empty = [x for x in row8 if (x or "").strip()]
    return len(non_empty) == 1 and "、" in non_empty[0]

def rows_to_records(rows8):
    records = []
    for r in rows8:
        if r == EXPECTED_COLS:
            continue
        records.append(dict(zip(EXPECTED_COLS, r)))
    return records

# ---------- 粘连字段拆分 ----------
def split_glued_fields(rec: dict) -> dict:
    """
    处理“单元格粘连”：
    - 校准规范里粘了范围/单位/其他字段 → 保留规范片段，剩余挪到测量范围
    - U 列或 测量范围 列粘了日期 → 提取到生效日期
    """
    spec = rec.get("校准规范", "").strip()
    rng  = rec.get("测量范围", "").strip()
    u    = rec.get("扩展不确定度 (k=2)", "").strip()
    date = rec.get("生效日期", "").strip()

    # 1) 规范粘连：截取规范匹配片段
    if spec and is_spec(spec):
        m = SPEC_RE.search(spec)
        if m:
            spec_keep = m.group(0).strip()
            rest = spec.replace(spec_keep, "").strip()
            rec["校准规范"] = spec_keep
            if rest:
                if not rng:
                    rec["测量范围"] = rest
                else:
                    rec["测量范围"] = (rest + " " + rng).strip()

    # 2) U 列粘日期
    if u:
        dm = DATE_RE.search(u)
        if dm and not date:
            rec["生效日期"] = dm.group(1)
            rec["扩展不确定度 (k=2)"] = DATE_RE.sub("", u).strip()

    # 3) 测量范围粘日期
    rng2 = rec.get("测量范围", "").strip()
    if rng2:
        dm = DATE_RE.search(rng2)
        if dm and not rec.get("生效日期"):
            rec["生效日期"] = dm.group(1)
            rec["测量范围"] = DATE_RE.sub("", rng2).strip()

    return rec

# ---------- 核心修复：继承/防污染 ----------
def fix_records(records):
    fixed = []
    bad_rows = []

    current_section = ""
    current_inst = ("", "")
    current_spec = ""

    last_idx = ""
    last_inst = ""

    for r in records:
        # 全字段清理（防止先污染再继承）
        for k in EXPECTED_COLS:
            r[k] = sanitize_cell(r.get(k, ""))

        row8 = [r[c] for c in EXPECTED_COLS]
        if is_section_row(row8):
            current_section = row8[0].strip()
            current_inst = ("", "")
            current_spec = ""
            continue

        # row-span 继承：序号/仪器名
        if is_blank(r["序号"]):
            r["序号"] = last_idx
        else:
            last_idx = r["序号"]

        if is_blank(r["测量仪器名称"]):
            r["测量仪器名称"] = last_inst
        else:
            last_inst = r["测量仪器名称"]

        # 校准规范：认可污染清除
        if looks_like_accreditation(r["校准规范"]):
            r["校准规范"] = ""

        inst_key = (r["序号"].strip(), r["测量仪器名称"].strip())

        # 新仪器块：只接受真规范作为起始
        if inst_key != current_inst:
            current_inst = inst_key
            current_spec = r["校准规范"] if is_spec(r["校准规范"]) else ""
        else:
            # 同仪器块：真规范才允许更新；否则继承
            if is_spec(r["校准规范"]):
                current_spec = r["校准规范"]
            else:
                if current_spec:
                    r["校准规范"] = current_spec

        r["章节"] = current_section

        # 粘连拆分
        r = split_glued_fields(r)

        # 记录疑似异常行（便于你定位源 md 哪些行本身就切坏了）
        # 判定规则：范围里出现规范关键词 / U 里没有 U 且像范围 / 含噪声词
        suspicious = False
        if any(w in r.get("测量范围","") for w in ("JJF","JJG","GJB","ISO","IEC","GB")):
            suspicious = True
        u_val = r.get("扩展不确定度 (k=2)","")
        if u_val and ("U" not in u_val) and (("GHz" in u_val) or ("MHz" in u_val) or ("dB" in u_val) or ("~" in u_val) or ("–" in u_val)):
            suspicious = True
        if any(w in (r.get("被测量","") + r.get("测量范围","") + r.get("扩展不确定度 (k=2)","")) for w in NOISE_WORDS):
            suspicious = True

        if suspicious:
            bad_rows.append(r.copy())

        fixed.append(r)

    return fixed, bad_rows

# ---------- 输出：叙述结构 ----------
def to_narrative(records):
    lines = []
    groups = {}
    for r in records:
        key = (r.get("章节",""), r.get("序号",""), r.get("测量仪器名称",""))
        if not key[2].strip():
            continue
        groups.setdefault(key, []).append(r)

    for (sec, idx, inst), items in groups.items():
        lines.append(f"关于测量仪器“{inst}”（序号：{idx or '—'}），其校准能力详情如下：\n")
        if sec:
            lines.append(f"所属章节：{sec}\n")

        main_spec = ""
        for it in items:
            if it.get("校准规范","").strip():
                main_spec = it["校准规范"].strip()
                break
        if main_spec:
            lines.append(f"遵循的主要校准规范是“{main_spec}”。\n")

        for it in items:
            meas = it.get("被测量","").strip()
            rng  = it.get("测量范围","").strip()
            u    = it.get("扩展不确定度 (k=2)","").strip()
            note = it.get("说明","").strip()
            date = it.get("生效日期","").strip()

            if not any([meas, rng, u, note, date]):
                continue

            s = f"对于被测量“{meas or '—'}”，测量范围是“{rng or '—'}”，扩展不确定度(k=2)为“{u or '—'}”。"
            if note:
                s += f" 特别说明为：“{note}”。"
            if date:
                s += f" 生效日期为“{date}”。"
            lines.append(s)

        lines.append("\n---\n")

    return "\n".join(lines)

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

    fixed, bad_rows = fix_records(all_records)

    Path(OUT_JSON).parent.mkdir(parents=True, exist_ok=True)
    Path(OUT_JSON).write_text(json.dumps(fixed, ensure_ascii=False, indent=2), encoding="utf-8")

    narrative = to_narrative(fixed)
    Path(OUT_TXT).write_text(narrative, encoding="utf-8")

    if OUT_BAD_JSON:
        Path(OUT_BAD_JSON).write_text(json.dumps(bad_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    print("DONE")
    print("TXT :", OUT_TXT)
    print("JSON:", OUT_JSON)
    print("BAD :", OUT_BAD_JSON)

if __name__ == "__main__":
    main()
