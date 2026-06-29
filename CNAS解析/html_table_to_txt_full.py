#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import re
import argparse
from io import StringIO
from typing import List, Dict, Any, Tuple, Optional

import pandas as pd


def extract_tables(text: str) -> List[str]:
    # 如果 table 被转义成 &lt;table&gt;，先还原一份再试
    if "&lt;table" in text.lower():
        text = text.replace("&lt;", "<").replace("&gt;", ">")
    return re.findall(r"(<table[\s\S]*?</table>)", text, flags=re.I)


def clean_latex(s: Any) -> str:
    if s is None:
        return ""
    s = str(s)

    s = s.replace("\\(", "").replace("\\)", "")
    s = re.sub(r"\\text\{([^}]+)\}", r"\1", s)
    s = re.sub(r"\\mathrm\{([^}]+)\}", r"\1", s)
    s = s.replace("\\%", "%")
    s = s.replace("\\", "")

    s = re.sub(r"\s+", " ", s).strip()
    return s


def norm_uncertainty(u: str) -> str:
    u = clean_latex(u)
    if not u:
        return ""
    u = re.sub(r"U_?\{?\s*text\s*\{\s*rel\s*\}\s*\}?", "Urel", u, flags=re.I)
    u = re.sub(r"U_?\{?\s*rel\s*\}?", "Urel", u, flags=re.I)
    return u.replace(" ", "")


def split_inline_measurand(measured: str, rng: str) -> Tuple[str, str]:
    measured = (measured or "").strip()
    rng = (rng or "").strip()
    if (not measured) and (":" in rng):
        left, right = rng.split(":", 1)
        left, right = left.strip(), right.strip()
        if re.search(r"[\u4e00-\u9fff]", left) and len(left) <= 30:
            return left, right
    return measured, rng


def is_section_row(row: pd.Series) -> Optional[str]:
    vals = [clean_latex(v) for v in row.values.tolist()]
    vals = [v for v in vals if v]
    if not vals:
        return None
    joined = " ".join(vals).strip()
    m = re.search(r"[一二三四五六七八九十]+、\S+", joined)
    if m and len(joined) <= 40:
        return m.group(0).strip()
    return None


EXPECTED_HEADERS = ["序号", "测量仪器名称", "被测量", "校准规范", "测量范围", "扩展不确定度 (k=2)", "说明", "生效日期"]


def promote_first_row_to_header_if_needed(df: pd.DataFrame) -> pd.DataFrame:
    """
    关键修复：很多时候 read_html 不会把第一行<th>/<td>当表头，导致 columns=0..n。
    这里检查第1行是否像表头，如果像，就提升为 columns 并 drop 该行。
    """
    cols = [str(c).strip() for c in df.columns.tolist()]
    if any(h in cols for h in EXPECTED_HEADERS):
        return df  # 已经有表头

    if df.shape[0] == 0:
        return df

    first_row = [clean_latex(x) for x in df.iloc[0].tolist()]
    # 判断：第一行里至少包含“序号/测量范围/生效日期”等关键词
    hits = sum(1 for k in ["序号", "测量范围", "生效日期", "校准规范"] if any(k in cell for cell in first_row))
    if hits >= 2:
        df2 = df.copy()
        df2.columns = first_row
        df2 = df2.iloc[1:].reset_index(drop=True)
        return df2

    return df


def df_from_tables(tables: List[str], debug: bool = False) -> pd.DataFrame:
    dfs = []
    for tb in tables:
        sub = pd.read_html(StringIO(tb))  # 不强制 flavor，交给 pandas 自选
        if not sub:
            continue
        for d in sub:
            d = promote_first_row_to_header_if_needed(d)
            # 清洗每格
            d.columns = [str(c).strip() for c in d.columns]
            for c in d.columns:
                d[c] = d[c].map(clean_latex)
            dfs.append(d)

    if not dfs:
        return pd.DataFrame()

    df = pd.concat(dfs, ignore_index=True)

    if debug:
        print("=== DEBUG: DataFrame columns ===")
        print(df.columns.tolist())
        print("=== DEBUG: head(5) ===")
        print(df.head(5).to_string(index=False))

    return df


def build_txt(df: pd.DataFrame, debug: bool = False) -> str:
    if df.empty:
        if debug:
            print("=== DEBUG: df is empty ===")
        return ""

    def pick_col(*cands: str) -> Optional[str]:
        for c in cands:
            if c in df.columns:
                return c
        return None

    col_idx = pick_col("序号")
    col_inst = pick_col("测量仪器名称")
    col_meas = pick_col("被测量")
    col_basis = pick_col("校准规范")
    col_range = pick_col("测量范围")
    col_unc = pick_col("扩展不确定度 (k=2)", "扩展不确定度(k=2)")
    col_note = pick_col("说明")
    col_date = pick_col("生效日期")

    if debug:
        print("=== DEBUG: picked columns ===")
        print({
            "序号": col_idx,
            "测量仪器名称": col_inst,
            "被测量": col_meas,
            "校准规范": col_basis,
            "测量范围": col_range,
            "扩展不确定度": col_unc,
            "说明": col_note,
            "生效日期": col_date,
        })

    # 如果一个关键列都没匹配到，直接提示（这就是你 out 空的最常见原因）
    if not any([col_idx, col_inst, col_meas, col_basis, col_range, col_unc, col_date]):
        if debug:
            print("=== DEBUG: no expected header matched. raw columns:", df.columns.tolist())
        return ""

    fill_cols = [c for c in [col_idx, col_inst, col_meas, col_basis, col_note] if c]
    if fill_cols:
        df[fill_cols] = df[fill_cols].replace("", pd.NA).ffill()

    groups: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    section = ""

    for _, row in df.iterrows():
        sec = is_section_row(row)
        if sec:
            section = sec
            continue

        idx = clean_latex(row.get(col_idx, "")) if col_idx else ""
        inst = clean_latex(row.get(col_inst, "")) if col_inst else ""
        meas = clean_latex(row.get(col_meas, "")) if col_meas else ""
        basis = clean_latex(row.get(col_basis, "")) if col_basis else ""
        rng = clean_latex(row.get(col_range, "")) if col_range else ""
        unc = clean_latex(row.get(col_unc, "")) if col_unc else ""
        note = clean_latex(row.get(col_note, "")) if col_note else ""
        date = clean_latex(row.get(col_date, "")) if col_date else ""

        unc = norm_uncertainty(unc)
        meas, rng = split_inline_measurand(meas, rng)

        if not (inst or meas or rng or unc or date or basis):
            continue

        inst = inst or "测量仪器"
        idx_norm = idx if idx and str(idx).lower() != "nan" else ""
        key = (section, idx_norm, inst, basis)

        g = groups.setdefault(key, {"idx": idx_norm, "inst": inst, "basis": basis, "items": []})
        g["items"].append({
            "meas": meas or "未命名被测量",
            "rng": rng,
            "unc": unc,
            "note": date or note,
            "eff": ""
        })

    if debug:
        print(f"=== DEBUG: groups count = {len(groups)} ===")

    if not groups:
        return ""

    out_blocks: List[str] = []
    for (_, idx, inst, basis), g in groups.items():
        idx_part = f"（序号：{g['idx']}）" if g["idx"] else ""
        out_blocks.append(
            f'关于测量仪器“{g["inst"]}”{idx_part}，其校准能力详情如下：\n\n'
            f'遵循的主要校准规范是“{g["basis"]}”。\n'
        )
        lines = []
        for it in g["items"]:
            lines.append(
                f'对于被测量“{it["meas"]}”，测量范围是“{it["rng"]}”，扩展不确定度(k=2)为“{it["unc"]}”。 '
                f'特别说明为：“{it["note"]}”。 生效日期为“{it["eff"]}”。'
            )
        out_blocks.append("\n".join(lines))

    return "\n\n---\n\n".join(out_blocks) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input_file", help="包含 <table> 的 md/html 文件路径")
    ap.add_argument("-o", "--output", default="out.txt", help="输出 txt 路径")
    ap.add_argument("--debug", action="store_true", help="打印调试信息")
    args = ap.parse_args()

    with open(args.input_file, "r", encoding="utf-8") as f:
        text = f.read()

    tables = extract_tables(text)
    if args.debug:
        print(f"=== DEBUG: tables found = {len(tables)} ===")

    if not tables:
        raise SystemExit("未找到 <table>...</table>（如果是 &lt;table&gt; 形式，请确认脚本是否读取到原始文本）。")

    df = df_from_tables(tables, debug=args.debug)
    txt = build_txt(df, debug=args.debug)

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(txt)

    if args.debug:
        print(f"=== DEBUG: output chars = {len(txt)} ===")

    print(f"OK -> {args.output}")


if __name__ == "__main__":
    main()
