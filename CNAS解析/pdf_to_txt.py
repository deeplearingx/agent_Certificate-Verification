import argparse
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

try:
    import pdfplumber  # optional
except ImportError:
    pdfplumber = None

from pdfminer.high_level import extract_text

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pdf_md
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "output"

TABLE_SETTINGS_CANDIDATES = [
    {
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "snap_tolerance": 3,
        "join_tolerance": 3,
        "intersection_tolerance": 5,
    },
    {
        "vertical_strategy": "text",
        "horizontal_strategy": "text",
        "text_x_tolerance": 2,
        "text_y_tolerance": 2,
    },
    {
        "vertical_strategy": "lines",
        "horizontal_strategy": "text",
        "snap_tolerance": 3,
        "join_tolerance": 3,
        "text_y_tolerance": 2,
    },
]


# ── 工具函数 ──────────────────────────────────────────────────────────

SUPERSCRIPT_MAP = str.maketrans('0123456789-+', '⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺')

def to_superscript(s):
    return s.translate(SUPERSCRIPT_MAP)

def fix_exponents(text):
    """10-9 → 10⁻⁹，10-4 → 10⁻⁴ 等科学计数法指数转 Unicode 上标"""
    return re.sub(r'10([+\-]\d+)', lambda m: '10' + to_superscript(m.group(1)), text)

def add_spec_spaces(text):
    """
    规范名称中补全空格，使其符合标准格式：
      数字示波器检定规程GJB7691  →  数字示波器检定规程 GJB 7691
      信号发生器校准规范JJF1931  →  信号发生器校准规范 JJF 1931
    """
    # 汉字后紧跟大写字母 → 插入空格
    text = re.sub(r'([\u4e00-\u9fff])([A-Z])', r'\1 \2', text)
    # 连续大写字母（≥2）后紧跟数字 → 插入空格（排除连字符连接的编号如 CP-001）
    text = re.sub(r'(?<![A-Z\-])([A-Z]{2,})(\d)', r'\1 \2', text)
    return text

def get_output_path(pdf_path, output_dir):
    """
    基于输入文件名生成输出路径，重复运行自动加 _1, _2, _3 ... 后缀避免覆盖。
    """
    base_name = os.path.splitext(os.path.basename(str(pdf_path)))[0]
    candidate = os.path.join(str(output_dir), base_name + ".txt")
    if not os.path.exists(candidate):
        return Path(candidate)
    index = 1
    while True:
        candidate = os.path.join(str(output_dir), f"{base_name}_{index}.txt")
        if not os.path.exists(candidate):
            return Path(candidate)
        index += 1

def clean_text(text):
    if text is None:
        return ""
    text = str(text).replace("\r", "\n")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n+", "\n", text)
    return text.strip()

def compact_text(text):
    """按历史输出要求，去掉字段中多余空白，便于后续拼接。"""
    return re.sub(r"\s+", "", clean_text(text))

def normalize_row(raw_row, target_cols=8):
    """
    将不稳定列数的行统一到 8 列：
    序号/仪器/被测量/规范/范围/不确定度/说明/生效日期
    """
    row = [clean_text(cell) if cell is not None else "" for cell in raw_row]
    if len(row) < target_cols:
        row += [""] * (target_cols - len(row))
        return row
    if len(row) == target_cols:
        return row

    fixed = row[:6]
    date_cell = row[-1]
    note_cell = "".join(row[6:-1])
    return fixed + [note_cell, date_cell]

def is_header_row(row):
    joined = "".join(compact_text(c) for c in row if c)
    header_keys = ["序号", "测量仪器", "被测量", "校准规范", "测量范围", "不确定度", "生效日期"]
    hits = sum(1 for k in header_keys if k in joined)
    return hits >= 3

def looks_like_cnas_table(table):
    if not table or len(table) < 2:
        return False
    probe_rows = table[:3]
    return any(is_header_row(normalize_row(r)) for r in probe_rows)

def extract_page_tables(page):
    for settings in TABLE_SETTINGS_CANDIDATES:
        tables = page.extract_tables(table_settings=settings) or []
        good = [tb for tb in tables if looks_like_cnas_table(tb)]
        if good:
            return good

    fallback = page.extract_tables() or []
    return [tb for tb in fallback if tb and len(tb) >= 2]

def normalize_plain_text(text):
    """
    纯文本兜底清洗：
    - 统一空白
    - 合并断裂日期（2025-11-\n27 -> 2025-11-27）
    - 修复常见科学计数法指数显示
    """
    if not text:
        return ""
    text = text.replace("\x0c", "\n\n")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"(\d{4}-\d{2})-\s*\n\s*(\d{2})", r"\1-\2", text)
    lines = [ln.strip() for ln in text.split("\n")]

    cleaned = []
    for ln in lines:
        if not ln:
            cleaned.append("")
            continue
        if re.match(r"^ISO/IEC\s*17025\s*认可证书$", ln):
            continue
        if re.match(r"^No\.\s*CNAS\s*L\d+$", ln, re.IGNORECASE):
            continue
        if re.match(r"^第\s*\d+\s*页\s*共\s*\d+\s*页$", ln):
            continue
        cleaned.append(ln)

    merged = []
    i = 0
    while i < len(cleaned):
        cur = cleaned[i]
        if cur and i + 1 < len(cleaned):
            nxt = cleaned[i + 1]
            # 合并明显中文断行：前后均为中文短片段且前一行无句末符号
            if (
                nxt
                and re.search(r"[\u4e00-\u9fff]$", cur)
                and re.search(r"^[\u4e00-\u9fff]", nxt)
                and not re.search(r"[。；：:，,）)]$", cur)
                and len(cur) <= 40
            ):
                cur = cur + nxt
                i += 1
        merged.append(cur)
        i += 1

    text = "\n".join(merged)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = fix_exponents(text)
    return text.strip() + "\n"

def extract_plain_text_fallback(pdf_path):
    text = extract_text(str(pdf_path))
    return normalize_plain_text(text)

def find_md_by_stem(root_dir: Path, stem: str):
    cands = list(root_dir.rglob(f"{stem}.md"))
    return cands[0] if cands else None

def normalize_target_style(text: str) -> str:
    """将 md_to_cnas_txt 的输出转成用户要求的模板风格。"""
    text = text.replace("遵循的主要校准规范是", "遵循的标准规范是")
    text = text.replace("（序号：—）", "")

    # 去掉“特别说明为...”
    text = re.sub(
        r"”。\s*特别说明为：“[^”]*”。\s*生效日期为“([^”]*)”。",
        r"，生效日期为“\1”。",
        text,
    )

    # md_to_cnas_txt 的分隔符是 '---'
    lines = [ln.rstrip() for ln in text.splitlines()]
    blocks = []
    cur = []
    for ln in lines:
        if ln.strip() == "---":
            if cur and any(x.strip() for x in cur):
                blocks.append("\n".join(cur).strip())
            cur = []
            continue
        cur.append(ln)
    if cur and any(x.strip() for x in cur):
        blocks.append("\n".join(cur).strip())

    return "\n\n-------------------\n".join(blocks).strip() + "\n"

def try_generate_by_mineru_md(pdf_path: Path):
    """
    高精度路径：
    1) MinerU 解析 PDF -> MD（保留 html table）
    2) 复用 md_to_cnas_txt 的表格修复与结构化逻辑输出文本
    """
    try:
        import importlib.util

        mpath = SCRIPT_DIR / "md_to_cnas_txt.py"
        spec = importlib.util.spec_from_file_location("md_to_cnas_txt_mod", mpath)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        local_tmp_root = SCRIPT_DIR / ".tmp_work"
        local_tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(local_tmp_root)) as td:
            tdir = Path(td)
            safe_pdf = tdir / "input.pdf"
            shutil.copy2(pdf_path, safe_pdf)
            pdf_md.parse_doc_md_only(
                path_list=[safe_pdf],
                output_dir=str(tdir),
                lang="ch",
                backend="hybrid-auto-engine",
                method="ocr",
                server_url=None,
                start_page_id=0,
                end_page_id=None,
            )

            md_path = find_md_by_stem(tdir, "input")
            if not md_path or not md_path.exists():
                return "", 0

            text = md_path.read_text(encoding="utf-8", errors="ignore")
            tables = mod.extract_tables(text)
            if not tables:
                return "", 0

            all_records = []
            for tb in tables:
                grid = mod.html_table_to_grid(tb)
                if not grid:
                    continue
                rows8 = mod.normalize_to_8cols(grid)
                recs = mod.rows_to_records(rows8)
                all_records.extend(recs)

            if not all_records:
                return "", 0

            fixed1 = mod.fix_records(all_records)
            expanded = mod.expand_blob_records_v2(fixed1)
            fixed2 = mod.fix_records(expanded)
            txt = mod.build_txt(fixed2)
            txt = normalize_target_style(txt)
            block_count = txt.count("关于测量仪器")
            return txt, block_count
    except Exception as e:
        print(f"MinerU+MD 结构化链路失败，回退纯文本：{e}")
        return "", 0

DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")
UNC_RE = re.compile(r"\bU(?:rel)?\s*=", re.I)
UNIT_HINT_RE = re.compile(r"(Hz|kHz|MHz|GHz|dBm|dB|V|mV|uV|A|mA|Ω|mT|mol|cd/lx|mJ|%)", re.I)
STRICT_HIGH_CONFIDENCE = True
MIN_CONF_SCORE = 3
MIN_MEAS_UPDATE_SCORE = 3

def is_seq_line(s):
    return bool(re.fullmatch(r"\d{1,4}", s.strip()))

def is_section_title(s):
    return bool(re.match(r"^[一二三四五六七八九十]+、", s.strip()))

def is_spec_line(s):
    t = s.strip()
    # 标准规范行可能是：
    # 1. 只包含"规范"或"规程"
    # 2. 只包含标准代码（JJF、JJG等）
    # 3. 两者都有
    has_spec_word = ("规范" in t or "规程" in t)
    has_standard_code = bool(re.search(r"\b(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-]?\s*\d+", t, re.I))
    return has_spec_word or has_standard_code

def is_standard_code_line(s):
    return bool(re.search(r"\b(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-]?\s*\d+", s, re.I))

def is_unc_line(s):
    return bool(UNC_RE.search(s.strip()))

def is_date_line(s):
    return bool(DATE_RE.search(s.strip()))

def extract_date_value(s):
    m = DATE_RE.search((s or "").strip())
    return m.group(0) if m else ""

def is_header_or_noise(s):
    t = s.strip()
    if not t:
        return True
    if t in {"序号 测量仪器名称 被测量", "校准规范", "测量范围", "扩展不确定度（k=2） 说明 生效日期"}:
        return True
    return False

def split_meas_and_range(line):
    """
    例如：
      电阻测量:10Ω～100kΩ -> (电阻测量, 10Ω～100kΩ)
      频率输出:1Hz～50kHz -> (频率输出, 1Hz～50kHz)
    """
    m = re.match(r"^([^:：]{1,30})[:：]\s*(.+)$", line.strip())
    if not m:
        return None, line.strip()
    left = m.group(1).strip()
    right = m.group(2).strip()

    # 严格验证左右两部分
    if left and right and len(left) >= 2 and len(right) >= 4:
        # 确保右侧包含有效的测量范围模式：数字+单位或范围符号
        if re.search(r"\d+", right) and (re.search(r"[~～]", right) or re.search(r"(Hz|kHz|MHz|GHz|dBm|dB|V|mV|uV|A|mA|Ω|mT|mol|cd/lx|mJ|%)", right, re.I)):
            return left, right
    return None, line.strip()

def is_range_line(s):
    t = s.strip()
    if not t:
        return False
    if is_unc_line(t) or is_date_line(t) or is_spec_line(t) or is_seq_line(t):
        return False
    # 严格识别测量范围：必须包含数字和有效单位或范围符号
    if ":" in t or "：" in t:
        _, rng = split_meas_and_range(t)
        return bool(re.search(r"\d+[~～]\d+", rng)) or bool(re.search(r"\d+(Hz|kHz|MHz|GHz|dBm|dB|V|mV|uV|A|mA|Ω|mT|%)", rng, re.I))
    return bool(re.search(r"\d+[~～]\d+", t)) or bool(re.search(r"\d+(Hz|kHz|MHz|GHz|dBm|dB|V|mV|uV|A|mA|Ω|mT|%)", t, re.I))

def is_meas_label(s):
    t = s.strip()
    if not t:
        return False
    if is_unc_line(t) or is_date_line(t) or is_spec_line(t) or is_seq_line(t) or is_range_line(t):
        return False
    if len(t) > 28:
        return False
    if re.search(r"[。；;，,]", t):
        return False
    # 测量仪器名称通常包含以下关键词
    if "仪器" in t or "仪" in t or "设备" in t or "装置" in t or "系统" in t or "*" in t:
        return True
    # 被测量名称通常包含 MEAS_SUFFIX_HINTS 中的关键词
    if any(keyword in t for keyword in MEAS_SUFFIX_HINTS):
        return True
    return False

def is_bad_meas_fragment(s):
    t = (s or "").strip()
    if not t:
        return True
    # 明显半截/噪声
    if t.startswith(("(", "（", ")", "）", ":", "：")):
        return True
    if len(t) <= 1:
        return True
    if re.search(r"(Hz|kHz|MHz|GHz|dBm|dB|mV|uV|V|A|mA|Ω|mT|%)", t, re.I):
        return True
    if re.search(r"[~～]", t):
        return True
    if t in {"频率", "电平", "电压", "电流", "功率", "相位", "噪声"}:
        # 纯通用词不单独作为更新触发
        return True
    # 括号不平衡通常是断裂词
    if t.count("(") != t.count(")") or t.count("（") != t.count("）"):
        return True
    return False

def normalize_meas_candidate(s):
    t = re.sub(r"\s+", " ", (s or "").strip())
    # 去除尾部明显断裂标记
    t = re.sub(r"[：:;，,。]+$", "", t)
    return t

MEAS_SUFFIX_HINTS = [
    "频率", "电平", "调幅深度", "调频频偏", "调相相偏", "调制解调失真", "脉冲调制通断比",
    "相位噪声", "内调制信号电平", "内调制频率", "信号频谱纯度", "载波剩余调幅", "载波剩余调频",
    "伴随调频", "伴随调幅", "上升/下降时间", "电压", "时基", "上升时间", "频带宽度", "输入阻抗",
    "校准信号频率", "校准信号电平", "功率", "电阻", "电流", "电容", "电感", "波长", "亮度", "色温",
]

MEAS_CANONICAL_MAP = {
    "制频率": "内调制频率",
    "调频频率调制": "调频频偏",
    "下的伴随调幅": "频率调制下的伴随调幅",
    "幅度调制下的伴随": "幅度调制下的伴随调频",
    "脉冲调制上升/下": "脉冲调制上升/下降时间",
    "降时间": "脉冲调制上升/下降时间",
}

def canonicalize_meas(m):
    t = normalize_meas_candidate(m)
    if not t:
        return t
    if t in MEAS_CANONICAL_MAP:
        return MEAS_CANONICAL_MAP[t]
    # 常见截断：xxx频率 但以“制频率”收尾
    if t.endswith("制频率") and len(t) <= 4:
        return "内调制频率"
    return t

def meas_confidence_score(m):
    t = (m or "").strip()
    if not t:
        return 0
    if is_bad_meas_fragment(t):
        return 0
    score = 0
    if len(t) >= 3:
        score += 1
    if re.search(r"[\u4e00-\u9fff]", t):
        score += 1
    if any(t.endswith(h) or h in t for h in MEAS_SUFFIX_HINTS):
        score += 2
    if "调" in t or "测量" in t or "频率" in t:
        score += 1
    return score

def maybe_push_meas_candidate(buf, cand, current):
    t = canonicalize_meas(cand)
    if meas_confidence_score(t) < MIN_MEAS_UPDATE_SCORE:
        return
    # 若是当前值的截断尾巴（如“制频率”），不更新
    if current and t != current and (current.endswith(t) or t.endswith(current)):
        if len(t) < len(current):
            return
    if (not buf) or t != buf[-1]:
        buf.append(t)

def split_name_and_tail_meas(s):
    """
    处理“仪器名 + 测量量残片”粘在一行的情况，如：
    磁力式磁强计 磁感应强度基本误
    """
    t = re.sub(r"\s+", " ", s.strip())
    if " " not in t:
        return t, ""
    left, right = t.split(" ", 1)
    right = right.strip()
    # 右侧像测量量关键词时，拆开；否则整行作为仪器名
    if re.search(r"(误差|频率|电平|调幅|调频|相偏|噪声|失真|通断比|功率|电阻|电压|电流)", right):
        return left.strip(), right
    return t, ""

def normalize_unc(s):
    return fix_exponents(s.strip()).replace(" ", "")

def normalize_range(s):
    t = s.strip()
    t = re.sub(r"\s+", " ", t)
    t = t.replace("~", "～")
    return fix_exponents(t)

def is_valid_unc_value(u):
    if not u:
        return False
    t = u.strip()
    if not re.search(r"^U(?:rel)?=", t, re.I):
        return False
    if not re.search(r"\d", t):
        return False
    return True

def is_valid_range_value(r):
    if not r:
        return False
    t = r.strip()
    # 至少要有数字
    if not re.search(r"\d", t):
        return False
    # 有量纲或范围关系之一
    if not (re.search(r"[～~]", t) or UNIT_HINT_RE.search(t)):
        return False
    if len(t) < 4:
        return False
    if t.count("(") != t.count(")") or t.count("（") != t.count("）"):
        return False
    return True

def is_valid_meas_value(m):
    if not m:
        return False
    t = m.strip()
    if is_bad_meas_fragment(t):
        return False
    # 过短词在高置信模式下丢弃
    if len(t) <= 2:
        return False
    # 严格过滤：不允许包含仪器/设备名称的关键词作为被测量
    invalid_keywords = [
        "测量仪", "功率计", "信号源", "电压表", "示波器", "频谱仪",
        "抖晃", "中功率计", "半导体", "可调谐光源", "光测量系统",
        "电压表电压", "电压表频响"  # 如"不平衡电压表电压"这种格式
    ]
    if any(keyword in t for keyword in invalid_keywords):
        return False
    # 不允许以*开头的被测量（通常是仪器名称）
    if t.startswith("*"):
        return False
    return True

def range_confidence_score(r):
    t = (r or "").strip()
    if not t:
        return 0
    score = 0
    if re.search(r"[～~]", t):
        score += 2
    if UNIT_HINT_RE.search(t):
        score += 1
    if re.search(r"\d", t):
        score += 1
    if t.count("(") == t.count(")") and t.count("（") == t.count("）"):
        score += 1
    if len(t) >= 8:
        score += 1
    return score

def unc_confidence_score(u):
    t = (u or "").strip()
    if not t:
        return 0
    score = 0
    if re.search(r"^U(?:rel)?=", t, re.I):
        score += 2
    if re.search(r"\d", t):
        score += 1
    if re.search(r"(%|dB|Hz|mV|uV|V|A|mA|Ω|mT|ns|ps|ms|s)", t):
        score += 1
    return score

def parse_plain_text_to_blocks(text):
    raw_lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in raw_lines if ln and not is_header_or_noise(ln)]

    blocks = []
    cur = {
        "seq": "",
        "name": "未知仪器",
        "spec": "未知规范",
        "rows": [],  # [{"meas","range","unc","date"}]
        "dates": [],
        "spec_set": False,  # 标记是否已设置规范
    }
    pending_seq = ""

    def push_current():
        nonlocal cur
        if cur["rows"] or cur["name"] != "未知仪器":
            blocks.append(cur)
        cur = {
            "seq": "",
            "name": "未知仪器",
            "spec": "未知规范",
            "rows": [],
            "dates": [],
            "spec_set": False,
        }

    # 核心思路：候选队列 + 状态变量
    # - 识别到新值先入队
    # - 生成行时优先消耗新值；若无新值才沿用前值
    current_meas = ""
    current_range = ""
    current_unc = ""
    meas_buffer = []
    range_buffer = []
    pending_unc_buffer = []
    current_date = ""

    def should_merge_ranges(prev_rng, cur_rng):
        p = prev_rng.strip()
        c = cur_rng.strip()
        if not p or not c:
            return False
        # 限制合并长度，防止跨多行串成超长范围
        if len(p) >= 45:
            return False
        # 明确续行才合并，避免把多个参数误拼成一条
        if p.endswith(("～", "~", "(", "（", ":", "：", ";")):
            return True
        # 值 + 条件 组合：如 "(0~30)dBm" + "(9kHz~26.5GHz)"
        if re.search(r"(dBm|dB|V|mV|uV|A|mA|Ω|mT|%)$", p, re.I) and c.startswith("("):
            return True
        # 已经完整闭合，不再合并
        if p.endswith(")") and c.startswith("("):
            return False
        # “值 + 条件”常见续接
        if re.search(r"(dBm|dB|mV|uV|V|A|mA|Ω|mT|%)$", p, re.I) and c.startswith(("(", "（")):
            return True
        if p.endswith(("GHz", "MHz", "kHz", "Hz")) and c.startswith(("(", "（")):
            return True
        return False

    def push_row(unc_value=""):
        nonlocal current_meas, current_range, current_unc, current_date
        nonlocal meas_buffer, range_buffer
        if not unc_value and not current_range and not range_buffer and not current_unc:
            return
        # 仅接受由明确 U 行触发的记录，避免状态刷写造成的虚增
        if not unc_value:
            return

        meas_updated = False
        range_updated = False
        if meas_buffer:
            m = meas_buffer.pop(0)
            if m:
                m = canonicalize_meas(m)
                if is_valid_meas_value(m):
                    meas_updated = (m != current_meas)
                    current_meas = m
        if range_buffer:
            r = range_buffer.pop(0)
            if r:
                if is_valid_range_value(r):
                    range_updated = (r != current_range)
                    current_range = r

        if unc_value:
            u = normalize_unc(unc_value)
            if not is_valid_unc_value(u):
                return
            current_unc = u

        cur["rows"].append({
            "meas": current_meas,
            "range": current_range,
            "unc": current_unc,
            "date": current_date,
            "unc_source": True,
        })
        # 一个不确定度对应一条记录，range 在下一条优先取新候选，否则沿用

    i = 0
    while i < len(lines):
        ln = lines[i]
        if is_section_title(ln):
            i += 1
            continue

        if is_seq_line(ln):
            pending_seq = ln
            # 看下一行是否是仪器名
            if i + 1 < len(lines):
                n1 = lines[i + 1]
                if is_meas_label(n1) and ("仪器" in n1 or "*" in n1 or len(n1) >= 3):
                    # 新块 - 重置所有状态变量
                    push_row("")
                    if cur["rows"] or cur["name"] != "未知仪器":
                        push_current()
                    cur["seq"] = pending_seq
                    inst_name, tail_meas = split_name_and_tail_meas(n1)
                    cur["name"] = inst_name or n1
                    cur["spec"] = "未知规范"  # 重置标准规范
                    pending_unc_buffer.clear()
                    meas_buffer.clear()  # 重置被测量缓冲
                    range_buffer.clear()  # 重置测量范围缓冲
                    current_meas = ""  # 重置当前被测量
                    current_range = ""  # 重置当前测量范围
                    current_unc = ""  # 重置当前不确定度
                    current_date = ""  # 重置当前日期
                    if tail_meas:
                        meas_buffer.append(tail_meas)
                    pending_seq = ""
                    i += 2
                    continue
            i += 1
            continue

        if is_spec_line(ln) and not cur["spec_set"]:
            spec = ln
            if i + 1 < len(lines) and (
                is_standard_code_line(lines[i + 1])
                or (
                    re.search(r"\b(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\b", spec, re.I)
                    and re.fullmatch(r"\d{3,5}(?:-\d{4})?", lines[i + 1].strip())
                )
            ):
                spec = f"{spec} {lines[i + 1]}".strip()
                i += 1
            cur["spec"] = re.sub(r"\s+", " ", spec).strip()
            cur["spec_set"] = True  # 标记规范已设置
            i += 1
            continue

        if is_unc_line(ln):
            m_u = re.search(r"(U(?:rel)?\s*=\s*.+)$", ln, re.I)
            u_text = m_u.group(1).strip() if m_u else ln
            # 若当前尚无可用范围，先缓存 U，待后续范围出现再配对
            if not current_range and not range_buffer:
                pending_unc_buffer.append(u_text)
            else:
                push_row(u_text)
            i += 1
            continue

        if is_date_line(ln):
            d = extract_date_value(ln)
            if d:
                current_date = d
                cur["dates"].append(d)
                # 日期晚到时，回填到最近一条未绑定日期的记录
                if cur["rows"]:
                    last = cur["rows"][-1]
                    if not (last.get("date", "") or "").strip():
                        last["date"] = d
            i += 1
            continue

        if is_range_line(ln):
            maybe_meas, rng = split_meas_and_range(ln)
            if maybe_meas:
                # 参数粘性策略：
                # 仅在当前还没有有效参数时，才用 "被测量:范围" 的前缀去初始化参数；
                # 后续参数切换只接受“独立参数行”触发，避免跨行错位导致误更新。
                if not current_meas and not meas_buffer:
                    maybe_push_meas_candidate(meas_buffer, maybe_meas, current_meas)

            # 行内已经带 U 值，直接拆分成一条完整记录
            inline_u = re.search(r"(U(?:rel)?\s*=\s*.+)$", rng, re.I)
            if inline_u:
                u_text = inline_u.group(1).strip()
                r_text = rng[: inline_u.start()].strip()
                r_text = normalize_range(r_text)
                if range_buffer and should_merge_ranges(range_buffer[-1], r_text):
                    range_buffer[-1] = normalize_range(range_buffer[-1] + " " + r_text)
                else:
                    range_buffer.append(r_text)
                push_row(u_text)
            else:
                rng = normalize_range(rng)
                if range_buffer and should_merge_ranges(range_buffer[-1], rng):
                    range_buffer[-1] = normalize_range(range_buffer[-1] + " " + rng)
                else:
                    range_buffer.append(rng)
                # 处理“U 在前，range 在后”的倒序场景
                while pending_unc_buffer and (range_buffer or current_range):
                    push_row(pending_unc_buffer.pop(0))
            i += 1
            continue

        if is_meas_label(ln):
            # “磁力式磁强计 磁感应强度基本误差”这种行，优先拆测量量
            if cur["name"] != "未知仪器" and ln.startswith(cur["name"]):
                tail = ln[len(cur["name"]):].strip()
                if tail:
                    maybe_push_meas_candidate(meas_buffer, tail, current_meas)
            else:
                maybe_push_meas_candidate(meas_buffer, ln, current_meas)
            i += 1
            continue

        i += 1

    # 末尾兜底：有 range 没有 U 时，也保留
    while pending_unc_buffer and (range_buffer or current_range):
        push_row(pending_unc_buffer.pop(0))
    while range_buffer:
        # 残余 range 无法与明确 U 配对时不再强行输出，避免跨段错配
        range_buffer.pop(0)
    push_current()
    return blocks


# 规范与仪器名称映射表 - 用于纠正常见的不匹配问题
SPEC_TO_INST_MAP = {
    "数字存储示波器": ["示波器校准规范", "数字示波器校准规范", "数字存储示波器校准规范"],
    "信号发生器": ["信号发生器校准规范"],
    "频谱分析仪": ["频谱分析仪校准规范", "频谱仪校准规范"],
    "功率指示器": ["功率指示器校准规范", "中功率计校准规范"],
    "功率放大器": ["射频和微波功率放大器校准规范"],
    "高速串行误码仪": ["高速串行误码仪校准规范"],
    "低频电压表": ["低频电压表校准规范"],
    "数字多用表": ["数字多用表校准规范"],
    "直流电位差计": ["直流电位差计校准规范"],
    "直流电阻箱": ["直流电阻箱校准规范"],
    "标准电阻": ["标准电阻校准规范"],
    "数字式声级计": ["数字式声级计校准规范"],
    "声校准器": ["声校准器校准规范"],
    "振动台": ["振动台校准规范"],
    "加速度计": ["加速度计校准规范"],
    "电子秒表": ["电子秒表校准规范"],
    "秒表": ["秒表校准规范"],
}

def format_blocks_to_target_text(blocks):
    # 对规范进行后处理，纠正不匹配的问题
    processed_blocks = []
    for block in blocks:
        # 复制块数据以避免修改原始列表
        processed_block = block.copy()
        name = processed_block["name"]

        # 检查是否有已知的规范与仪器名称映射
        if name in SPEC_TO_INST_MAP:
            expected_specs = SPEC_TO_INST_MAP[name]
            current_spec = processed_block["spec"]

            # 检查当前规范是否与预期规范匹配
            spec_matches = any(expected in current_spec for expected in expected_specs)

            if not spec_matches:
                # 如果不匹配，尝试查找正确的规范
                # 这是一个简单的实现，实际上可能需要更复杂的逻辑
                # 这里我们只是将不匹配的规范标记出来，方便后续处理
                print(f"警告: 仪器 '{name}' 的规范 '{current_spec}' 不匹配预期规范")

        processed_blocks.append(processed_block)

    out_blocks = []
    for b in blocks:
        name = b.get("name") or "未知仪器"
        seq = b.get("seq", "").strip()
        spec = b.get("spec") or "未知规范"
        rows = b.get("rows", [])
        dates = b.get("dates", [])

        if not rows:
            continue

        head = f"关于测量仪器“{name}”"
        if seq:
            head += f"（序号：{seq}）"
        head += "，其校准能力详情如下："

        lines = [head, f"遵循的标准规范是“{spec}”。"]

        # 关键：每个仪器块独立，不继承前面块的状态
        current_meas = ""
        current_range = ""
        current_unc = ""
        current_date = dates[0] if dates else ""

        for i, row in enumerate(rows):
            meas_raw = (row.get("meas", "") or "").strip()
            rng_raw = (row.get("range", "") or "").strip()
            u_raw = (row.get("unc", "") or "").strip()

            d_raw = (row.get("date", "") or "").strip()
            if not d_raw:
                if i < len(dates):
                    d_raw = (dates[i] or "").strip()
                elif dates:
                    d_raw = (dates[-1] or "").strip()

            # 每个测量项都优先使用自己的原始数据，而不是过度继承
            meas = ""
            rng = ""
            u = ""
            d = d_raw

            if meas_raw:
                meas_norm = canonicalize_meas(meas_raw)
                if is_valid_meas_value(meas_norm):
                    meas = meas_norm
                    current_meas = meas
            else:
                # 如果没有原始测量项，跳过这一行以避免"未知被测量"
                continue

            if rng_raw:
                rng_norm = normalize_range(rng_raw)
                if is_valid_range_value(rng_norm):
                    rng = rng_norm
                    current_range = rng
            else:
                # 如果没有原始测量范围，跳过这一行
                continue

            if u_raw:
                u_norm = normalize_unc(u_raw)
                if is_valid_unc_value(u_norm):
                    u = u_norm
                    current_unc = u
            else:
                # 如果没有原始不确定度，跳过这一行
                continue

            if not d:
                if current_date:
                    d = current_date
                else:
                    # 如果没有日期，跳过这一行
                    continue

            # 确保测量值和单位匹配（更严格的验证）
            valid_meas = True

            # 电压驻波比(Voltage Standing Wave Ratio) 验证
            if meas in {"电压驻波比", "反射系数"}:
                # 电压驻波比通常无单位或用dB，不应包含电压、电流或功率单位
                if re.search(r"[mV|V|mA|A|W|mW]", rng):
                    valid_meas = False
                # 电压驻波比的范围应该是正数，通常在1到10之间
                if "～" in rng or "~" in rng:
                    try:
                        parts = re.split(r"[~～]", rng)
                        if len(parts) >= 2:
                            start = float(re.sub(r"[^0-9.]", "", parts[0]))
                            end = float(re.sub(r"[^0-9.]", "", parts[1]))
                            if start < 1 or end > 50:
                                valid_meas = False
                    except:
                        valid_meas = False

            # 功率相关验证
            elif meas in {"功率(输出)", "功率(输入)", "输出功率", "输入功率"}:
                if not re.search(r"[dBm|W|mW]", rng):
                    valid_meas = False

            # 频率相关验证
            elif meas in {"频率", "输出频率", "振荡器输出频率"}:
                if not re.search(r"[Hz|kHz|MHz|GHz]", rng):
                    valid_meas = False

            # 电平相关验证
            elif meas in {"内调制信号电平", "校准信号电平", "信号电平"}:
                if not re.search(r"[dB|dBm|V|mV]", rng):
                    valid_meas = False

            # 时间相关验证
            elif meas in {"上升时间", "下降时间", "上升/下降时间", "时延"}:
                if not re.search(r"[ns|ps|ms|s]", rng):
                    valid_meas = False

            # 电阻相关验证
            elif meas in {"输入阻抗", "输出阻抗", "特性阻抗"}:
                if not re.search(r"[Ω|kΩ|MΩ]", rng):
                    valid_meas = False

            if not valid_meas:
                continue

            # 没有任何有效值时跳过，避免噪声空行
            if not (meas or rng or u or d):
                continue

            if STRICT_HIGH_CONFIDENCE:
                # 高置信输出：必须同时有 meas/range/unc/date 且通过规则校验
                if not is_valid_meas_value(meas):
                    continue
                if not is_valid_range_value(rng):
                    continue
                if not is_valid_unc_value(u):
                    continue
                if not DATE_RE.fullmatch(d or ""):
                    continue
                conf = 0
                conf += 1 if is_valid_meas_value(meas) else 0
                conf += range_confidence_score(rng)
                conf += unc_confidence_score(u)
                conf += 1 if DATE_RE.fullmatch(d or "") else 0
                if conf < MIN_CONF_SCORE:
                    continue

            lines.append(
                f"对于被测量“{meas}”，测量范围是“{rng}”，扩展不确定度(k=2)为“{u}”，生效日期为“{d}”。"
            )

        # 保留重复行：原始 PDF 中同值可能对应不同参数点，去重会损失召回
        head_lines = lines[:2]
        body = lines[2:]

        if body:
            out_blocks.append("\n".join(head_lines + body))

    return "\n\n-------------------\n".join(out_blocks)

def process_uncertainty(raw):
    """
    处理不确定度字段：
      "U =0.28%\nrel"            →  Urel=0.28%
      "U =0.27%U+0.01mV\nrel x"  →  Urel=0.27%Ux+0.01mV
      "U=0.1%U+0.04mV\nx"        →  U=0.1%Ux+0.04mV
      "U=2.6ps"                   →  U=2.6ps
      "U =1.0×10-4\nrel"          →  Urel=1.0×10⁻⁴
    """
    if not raw:
        return ""
    text = clean_text(raw)
    lines = text.split("\n")

    has_rel = any('rel' in l for l in lines)
    has_ux = len(lines) > 1 and 'x' in lines[-1].strip()

    combined = re.sub(r"\s+", "", "".join(lines))

    if has_rel:
        combined = combined.replace('rel', '')
        if combined.endswith('x'):
            combined = combined[:-1]
            has_ux = True
        m = re.match(r"U=(.*)", combined)
        if m:
            val = m.group(1)
            if has_ux and '%U+' in val:
                val = val.replace('%U+', '%Ux+')
            result = f"Urel={val}"
        else:
            result = combined
    else:
        if combined.endswith('x'):
            combined = combined[:-1]
            has_ux = True
        m = re.match(r"U=(.*)", combined)
        if m:
            val = m.group(1)
            if has_ux and '%U+' in val:
                val = val.replace('%U+', '%Ux+')
            elif has_ux and 'U+' in val:
                val = val.replace('U+', 'Ux+')
            result = f"U={val}"
        else:
            result = combined

    return fix_exponents(result)


# ── 提取 ──────────────────────────────────────────────────────────────

def extract_all(pdf_path):
    records = []

    with pdfplumber.open(pdf_path) as pdf:
        current_seq       = ''
        current_name      = ''
        current_spec      = ''
        current_measurand = ''

        for page in pdf.pages:
            for table in extract_page_tables(page):
                for raw_row in table:
                    row = normalize_row(raw_row)
                    if is_header_row(row):
                        continue

                    seq = compact_text(row[0]) if row[0] else ""
                    name = compact_text(row[1]) if row[1] else ""
                    measurand = compact_text(row[2]) if row[2] else ""
                    spec = compact_text(row[3]) if row[3] else ""
                    meas_range = compact_text(row[4]) if row[4] else ""
                    uncertainty_raw = row[5] if row[5] else ""
                    note = compact_text(row[6]) if row[6] else ""
                    eff_date_raw = compact_text(row[7]) if row[7] else ""

                    if seq:        current_seq       = seq
                    if name:       current_name      = name
                    if spec:       current_spec      = spec
                    if measurand:  current_measurand = measurand

                    uncertainty = process_uncertainty(uncertainty_raw)
                    eff_date = eff_date_raw.replace("\\n", "").replace("\n", "")

                    if meas_range or uncertainty or measurand:
                        records.append({
                            "seq": current_seq,
                            "name": current_name,
                            "measurand": current_measurand,
                            "spec": add_spec_spaces(current_spec),
                            "range": fix_exponents(meas_range),
                            "uncertainty": uncertainty,
                            "note": note,
                            "eff_date": eff_date,
                        })
    return records


# ── 格式化输出 ────────────────────────────────────────────────────────

# Unicode 中文弯引号
LQ = '\u201c'   # "
RQ = '\u201d'   # "

def group_and_format(records):
    """
    按仪器分组，生成符合目标格式的文本：

    关于测量仪器"xxx"（序号：N），其校准能力详情如下：
    [空行]
    遵循的主要校准规范是"xxx"。
    [空行]
    对于被测量"..."，测量范围是"..."，扩展不确定度(k=2)为"..."。 特别说明为："..."。 生效日期为"..."。
    ...
    [仪器块之间: \n\n\n---\n\n\n]
    """ 
    groups = {}
    order = []

    for r in records:
        key = (r["seq"], r["name"])
        if key not in groups:
            groups[key] = {"seq": r["seq"], "name": r["name"], "spec": r["spec"], "rows": []}
            order.append(key)
        if r["spec"]:
            groups[key]["spec"] = r["spec"]
        groups[key]["rows"].append(r)

    blocks = []
    for key in order:
        g = groups[key]
        if not g["name"] and not g["seq"]:
            continue

        lines = []

        # 标题行 + 空行
        lines.append(f"关于测量仪器{LQ}{g['name']}{RQ}（序号：{g['seq']}），其校准能力详情如下：")
        lines.append("")

        # 规范行 + 空行
        if g["spec"]:
            lines.append(f"遵循的主要校准规范是{LQ}{g['spec']}{RQ}。")
            lines.append("")

        # 测量行
        for r in g["rows"]:
            if not r["range"] and not r["measurand"]:
                continue

            # 说明/日期字段映射规则（与目标格式一致）：
            #   · note 有真实文字 → 特别说明=note，生效日期=eff_date
            #   · note 为空       → 特别说明=eff_date，生效日期=""
            if r["note"]:
                display_note = r["note"]
                display_date = r["eff_date"]
            else:
                display_note = r["eff_date"]
                display_date = ""

            lines.append(
                f"对于被测量{LQ}{r['measurand']}{RQ}，"
                f"测量范围是{LQ}{r['range']}{RQ}，"
                f"扩展不确定度(k=2)为{LQ}{r['uncertainty']}{RQ}。 "
                f"特别说明为：{LQ}{display_note}{RQ}。 "
                f"生效日期为{LQ}{display_date}{RQ}。"
            )

        blocks.append("\n".join(lines))

    return "\n\n\n---\n\n\n".join(blocks)


# ── 入口 ──────────────────────────────────────────────────────────────

def resolve_input_pdfs(pdf_arg):
    if pdf_arg:
        p = Path(pdf_arg)
        if not p.is_absolute():
            p = (SCRIPT_DIR / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f"PDF 不存在: {p}")
        return [p]

    pdfs = sorted(SCRIPT_DIR.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"未在目录找到 PDF: {SCRIPT_DIR}")
    return pdfs

def run(pdf_path, output_dir):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = get_output_path(pdf_path, output_dir)

    print(f"正在提取 PDF 数据: {pdf_path.name}")
    result = ""
    record_count = 0

    # 只使用 pdfplumber 表格解析
    print("启用 pdfplumber 表格提取...")
    records = extract_all(pdf_path)
    result = group_and_format(records)
    record_count = len(records)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(result)

    print(f"已保存至: {output_path}")
    return output_path, record_count

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CNAS PDF 表格解析为 txt。")
    parser.add_argument("--pdf", type=str, default="", help="输入 PDF 文件路径，默认自动扫描脚本同目录所有 PDF")
    parser.add_argument("--output-dir", type=str, default=str(DEFAULT_OUTPUT_DIR), help="输出目录")
    args = parser.parse_args()

    pdf_list = resolve_input_pdfs(args.pdf)
    total_records = 0
    for p in pdf_list:
        _, cnt = run(p, args.output_dir)
        total_records += cnt
    print(f"处理完成: 文件数={len(pdf_list)}, 总记录数={total_records}")
