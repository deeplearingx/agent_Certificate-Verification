#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
参考 md_parser_no_llm 的方法，解析 local_md 文件夹中的 MD 文件为 JSON 格式
"""

import os
import json
import re
from pathlib import Path


# ──────────────────────────────────────────────
# 字段名映射：统一输出字段名
# ──────────────────────────────────────────────
FIELD_MAPPING = {
    # 证书基本信息
    "证书编号": "证书编号",
    "Certificate No": "证书编号",
    # 委托方信息
    "委托单位": "委托单位",
    "Client": "委托单位",
    "委托单位名称": "委托单位",
    # 委托方地址
    "委托方地址": "委托方地址",
    "客户地址": "委托方地址",
    "Address": "委托方地址",
    # 仪器信息
    "仪器名称": "仪器名称",
    "Description": "仪器名称",
    "INSTRUMENT_NAME": "仪器名称",
    # 型号规格
    "型号规格": "型号规格",
    "型号/规格": "型号规格",
    "型号": "型号规格",
    "Model/Type": "型号规格",
    # 制造商
    "制造商": "制造商",
    "制造厂": "制造商",
    "Manufacturer": "制造商",
    # 机身号/出厂编号
    "机身号": "机身号",
    "出厂编号": "机身号",
    "Serial No": "机身号",
    # 管理号
    "管理号": "管理号",
    "设备编号": "管理号",
    "Asset No": "管理号",
    # 日期字段
    "接收日期": "接收日期",
    "Rec. Date": "接收日期",
    "校准日期": "校准日期",
    "Cal. Date": "校准日期",
    "签发日期": "签发日期",
    "App. Date": "签发日期",
    # 周期
    "建议校准周期": "建议校准周期",
    "Reference Cal. Period": "建议校准周期",
    # 温湿度
    "温度": "温度",
    "相对湿度": "湿度",
    "湿度": "湿度",
    # 人员
    "校准人": "校准人",
    "Calibrated by": "校准人",
    "核验人": "核验人",
    "Inspected by": "核验人",
    "签发人": "签发人",
    "Approved by": "签发人",
    # 证书结论
    "结论": "结论",
    "证书结论": "结论",
    # CNAS
    "CNAS": "CNAS",
    "是否CNAS": "是否CNAS",
    "认可实验室": "认可实验室",
    # 其他
    "证书类型": "证书类型",
    "证书状态": "证书状态",
    "校准地点": "校准地点",
    "校准依据": "校准依据",
}


# ──────────────────────────────────────────────
# 标签模式配置：支持多种标签格式
# ──────────────────────────────────────────────
LABEL_PATTERNS = {
    "证书编号": [
        r"证书编号\s*[：:]\s*(\S+)",
        r"Certificate\s*No[.:]?\s*(\S+)"
    ],
    "委托单位": [
        r"委托单位\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Client\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "委托方地址": [
        r"委托方地址\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Address\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "仪器名称": [
        r"仪器名称\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Description\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "型号规格": [
        r"型号规格\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"型号/规格\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"型号\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Model/Type\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "制造商": [
        r"制造商\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"制造厂\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Manufacturer\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "机身号": [
        r"机身号\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"出厂编号\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Serial\s*No[.:]?\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "管理号": [
        r"管理号\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"设备编号\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Asset\s*No[.:]?\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "接收日期": [
        r"接收日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})",
        r"Rec\.\s*Date\s*[：:]\s*(\d{4}-\d{2}-\d{2})"
    ],
    "校准日期": [
        r"校准日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})",
        r"Cal\.\s*Date\s*[：:]\s*(\d{4}-\d{2}-\d{2})"
    ],
    "签发日期": [
        r"签发日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})",
        r"App\.\s*Date\s*[：:]\s*(\d{4}-\d{2}-\d{2})"
    ],
    "建议校准周期": [
        r"建议校准周期\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "校准人": [
        r"校准\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "核验人": [
        r"核验\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "签发人": [
        r"签发\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "校准地点": [
        r"校准地点\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"The calibration place\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
}


# ──────────────────────────────────────────────
# 辅助函数
# ──────────────────────────────────────────────
def normalize_field_name(field_name: str) -> str:
    """统一字段名"""
    return FIELD_MAPPING.get(field_name, field_name)


def clean_value_prefix(value: str) -> str:
    """去除值前面的 ___ 前缀"""
    if not value:
        return value
    # 去除开头的 ___ 前缀（可能有空格）
    value = re.sub(r'^___\s*', '', value.strip())
    return value.strip()


def extract_value_by_patterns(text: str, patterns: list) -> str:
    """通过多种模式提取值"""
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = match.group(1).strip()
            if value:
                return clean_value_prefix(value)
    return None


def extract_chinese_name(text: str) -> str:
    """提取中文姓名"""
    name = re.sub(r"^[^\u4e00-\u9fa5]+", "", text)
    name_match = re.search(r"[\u4e00-\u9fa5]{2,4}", name)
    if name_match:
        return name_match.group(0)
    return None


def extract_cnas_info(text: str, meta: dict):
    """提取CNAS相关信息"""
    # 检查是否有 CNAS 标识
    cnas_pos = [r"\bCNAS\b", r"\bCNAS\s*L\s*\d+\b", r"\bCNASL\s*\d+\b", r"国际互认"]
    has_cnas = any(re.search(p, text, re.IGNORECASE) for p in cnas_pos)

    # 只有明确说证书不是 CNAS 认可的，才标记为否
    # 对于 "非CNAS认可范围的技术依据" 这种情况，证书本身还是 CNAS 认可的
    cnas_neg = [r"本证书非CNAS认可", r"证书不获CNAS认可", r"未通过CNAS认可"]
    has_no_cnas = any(re.search(p, text, re.IGNORECASE) for p in cnas_neg)

    if has_no_cnas:
        meta["是否CNAS"] = "否"
    elif has_cnas:
        meta["是否CNAS"] = "是"

        patterns = [
            r"\bCNAS\s*L\s*(\d{5,})\b",
            r"\bCNASL(\d{5,})\b",
            r"CNAS[L\s]*(\d{5,})"
        ]
        for pattern in patterns:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                meta["认可实验室"] = f"CNAS L{m.group(1)}"
                meta["CNAS"] = f"L{m.group(1)}"
                break


def extract_single_temp_humid(text: str) -> tuple:
    """从文本中提取单个温度和湿度值，返回 (temp, humid) 元组"""
    temp_val = None
    humid_val = None

    # 提取温度
    temp_match = re.search(r"温度[^\n]*?(?:\d+\.?\d*\s*[~-]\s*\d+\.?\d*)[^\n]*?(?:\\circC|℃|C)", text, re.IGNORECASE)
    if not temp_match:
        temp_match = re.search(r"温度[^\n]*?(?:$|\\circC|℃|C)", text, re.IGNORECASE)

    if temp_match:
        temp_line = temp_match.group(0)
        numbers_in_temp = re.findall(r"\d+\.?\d*", temp_line)
        if numbers_in_temp:
            if len(numbers_in_temp) >= 2 and ("~" in temp_line or "-" in temp_line):
                temp_val = numbers_in_temp[0]
            else:
                temp_str = "".join(numbers_in_temp)
                if len(temp_str) > 2 and "." not in temp_str:
                    temp_val = temp_str[:-1] + "." + temp_str[-1]
                else:
                    temp_val = temp_str
            try:
                temp_float = float(temp_val)
                if 0 <= temp_float <= 50:
                    temp_val = temp_val + "℃"
                elif len(temp_val) > 2:
                    temp_val = temp_val[:2] + "℃"
            except:
                temp_val = temp_val + "℃"

    # 提取湿度
    humid_match = re.search(r"相对湿度[^\n]*?(?:\d+\.?\d*\s*[~-]\s*\d+\.?\d*)[^\n]*?%", text, re.IGNORECASE)
    if not humid_match:
        humid_match = re.search(r"相对湿度[^\n]*?%", text, re.IGNORECASE)

    if humid_match:
        humid_line = humid_match.group(0)
        numbers_in_humid = re.findall(r"\d+\.?\d*", humid_line)
        if numbers_in_humid:
            if len(numbers_in_humid) >= 2 and ("~" in humid_line or "-" in humid_line):
                humid_val = numbers_in_humid[0]
            else:
                humid_val = numbers_in_humid[0]
            try:
                humid_float = float(humid_val)
                if 0 <= humid_float <= 100:
                    humid_val = humid_val + "%"
                elif len(humid_val) > 2:
                    humid_val = humid_val[:2] + "%"
            except:
                humid_val = humid_val + "%"

    return temp_val, humid_val


def extract_temperature(text: str, meta: dict):
    """提取温度（外页，环境条件章节）"""
    # 先从"环境条件"章节提取（外页）
    env_section = re.search(r'环境条件.*?(?=7\.|$)', text, re.DOTALL)
    if env_section:
        temp_val, _ = extract_single_temp_humid(env_section.group(0))
        if temp_val:
            meta["温度"] = temp_val

    # 如果没找到，从全文中找第一个温度
    if "温度" not in meta:
        temp_val, _ = extract_single_temp_humid(text)
        if temp_val:
            meta["温度"] = temp_val


def extract_humidity(text: str, meta: dict):
    """提取湿度（外页，环境条件章节）"""
    # 先从"环境条件"章节提取（外页）
    env_section = re.search(r'环境条件.*?(?=7\.|$)', text, re.DOTALL)
    if env_section:
        _, humid_val = extract_single_temp_humid(env_section.group(0))
        if humid_val:
            meta["湿度"] = humid_val

    # 如果没找到，从全文中找第一个湿度
    if "湿度" not in meta:
        _, humid_val = extract_single_temp_humid(text)
        if humid_val:
            meta["湿度"] = humid_val


def extract_inner_page_temp_humid(text: str, meta: dict):
    """提取内页的温度和湿度（在正文表格附近的）"""
    # 查找内页部分（在说明之后的数据部分）
    # 找到"说明"之后的内容
    after_note = re.split(r'##\s*说明|说明\s*DIRECTIONS', text, flags=re.IGNORECASE)
    if len(after_note) > 1:
        inner_text = after_note[1]
        # 在说明之后找温度和湿度（可能在内页表头或表格附近）
        # 排除掉"环境条件"章节的（已经提取过了）
        inner_text = re.sub(r'环境条件.*?(?=7\.|8\.|$)', '', inner_text, flags=re.DOTALL)

        temp_val, humid_val = extract_single_temp_humid(inner_text)

        # 只有当找到的值与外页不同时才保存为内页数据
        if temp_val and temp_val != meta.get("温度"):
            meta["内页温度"] = temp_val
        if humid_val and humid_val != meta.get("湿度"):
            meta["内页湿度"] = humid_val


def extract_certificate_specs(text: str, meta: dict):
    """提取校准依据标准"""
    # 首先尝试从"本次校准的技术依据及CNAS认可范围"章节提取完整的标准信息
    specs = []
    # 匹配章节内容
    tech_basis_pattern = re.search(r'本次校准的技术依据及CNAS认可范围.*?(?=4\.|5\.|$)', text, re.DOTALL)
    if tech_basis_pattern:
        tech_basis_text = tech_basis_pattern.group(0)
        # 匹配标准编号+名称的格式，如 JJG 601-2022 时间检定仪检定规程
        full_spec_pattern = r'■\s*([A-Z]{2,}\s*\d+-\d+\s*[^\n:;]+)'
        full_matches = re.findall(full_spec_pattern, tech_basis_text)
        for match in full_matches:
            spec = match.strip()
            # 去除末尾的英文说明部分（如 :Time interval...）
            spec = re.split(r'[:：]', spec)[0].strip()
            if spec:
                specs.append(spec)

    # 如果没有找到完整格式的标准，再使用原来的简单匹配
    if not specs:
        spec_patterns = [
            r"JJF\s*\d+-\d+", r"JJG\s*\d+-\d+", r"GB/T\s*\d+[.\d]*",
            r"GJB\s*\d+[.\d]*", r"ISO\s*\d+[.\d]*", r"IEC\s*\d+[.\d]*"
        ]
        for pat in spec_patterns:
            matches = re.findall(pat, text)
            specs.extend(matches)

    if specs:
        meta["校准依据"] = list(set(specs))


def extract_conclusion(text: str, meta: dict):
    """提取证书结论"""
    # 首先查找明确的结论文本
    if "所校准项目符合技术要求" in text:
        meta["结论"] = "所校准项目符合技术要求"
    elif "符合技术要求" in text:
        meta["结论"] = "符合技术要求"
    elif "按校准结果使用" in text:
        meta["结论"] = "按校准结果使用"
    # 避免匹配 "合格评定活动" 这种情况，只匹配作为结论的 "合格"
    # 查找 "结论" 或 "Conclusion" 之后的内容
    conclusion_match = re.search(r"结论[：:]\s*([^\n]{0,50})", text)
    if conclusion_match:
        conclusion_text = conclusion_match.group(1).strip()
        if "合格" in conclusion_text and "合格评定" not in conclusion_text:
            meta["结论"] = "合格"
        elif "不合格" in conclusion_text:
            meta["结论"] = "不合格"
    # 如果没有明确结论，不设置默认值
    # 这样就能正确反映证书中没有填写结论的情况


# ──────────────────────────────────────────────
# HTML表格解析
# ──────────────────────────────────────────────
class TableCellParser:
    """HTML表格单元格解析器"""
    def __init__(self):
        self.cells = []
        self._current_cell = []
        self._in_cell = False

    def handle_starttag(self, tag, attrs):
        if tag in ("td", "th"):
            self._in_cell = True
            self._current_cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._in_cell = False
            self.cells.append("".join(self._current_cell).strip())

    def handle_data(self, data):
        if self._in_cell:
            self._current_cell.append(data)


def parse_table_cells(html: str) -> list:
    """解析HTML表格为二维列表"""
    trs = re.findall(r"(?is)<tr.*?>.*?</tr>", html)
    table_data = []
    for tr in trs:
        parser = TableCellParser()
        # 简单的HTML解析
        in_tag = False
        tag = []
        for char in tr:
            if char == '<':
                in_tag = True
                tag = []
            elif char == '>':
                in_tag = False
                tag_str = ''.join(tag)
                if tag_str.startswith('/'):
                    parser.handle_endtag(tag_str[1:])
                else:
                    parser.handle_starttag(tag_str.split()[0], [])
            elif in_tag:
                tag.append(char)
            else:
                parser.handle_data(char)
        if parser.cells:
            table_data.append(parser.cells)
    return table_data


def parse_table_to_rows(table_data: list, project_title: str) -> list:
    """将表格数据解析为rows格式"""
    if len(table_data) < 2:
        return []

    # 处理项目标题
    processed_title = project_title.strip()
    if processed_title == "CEPREI":
        processed_title = "电秒表功能"
    elif "内时基振荡器" in processed_title:
        processed_title = "内时基振荡器"
    elif "秒表功能输出时间间隔" in processed_title:
        processed_title = "秒表功能输出时间间隔"
    elif "电秒表输出时间间隔" in processed_title:
        processed_title = "电秒表输出时间间隔"

    rows = []
    data_start_idx = 1
    units = []

    # 查找数据开始索引并检查是否有单位行
    for i, row in enumerate(table_data):
        if i < 1:
            continue

        # 检查是否是单位行，如 "(s)", "(ms)" 等
        if i == 1 or (i == 2 and len(units) == 0):  # 检查第2行或第3行
            # 检查是否是单位行 - 大多数单元格都是以 ( 开头 ) 结尾
            unit_cells = [cell.strip() for cell in row if cell.strip()]
            if len(unit_cells) >= 2:
                has_unit_row = all(cell.startswith('(') and cell.endswith(')') for cell in unit_cells)
                if has_unit_row:
                    units = [cell.strip().strip('()') for cell in row]
                    data_start_idx = i + 1
                    continue

        # 检查是否是数据行（第一个单元格不是单位行且包含内容）
        if row and len(row) > 0:
            # 检查是否是单位行
            is_unit_row = all(cell.strip().startswith('(') and cell.strip().endswith(')') for cell in row if cell.strip())
            if not is_unit_row:
                # 检查是否是有效数据行（至少有一个单元格包含数字或字母）
                has_data = any(cell.strip() and not (cell.strip().startswith('(') and cell.strip().endswith(')')) for cell in row)
                if has_data:
                    if data_start_idx == 1:  # 如果还没找到数据开始行
                        data_start_idx = i
                    break

    headers = table_data[0]

    for row_idx, row in enumerate(table_data[data_start_idx:]):
        if not row or all(not cell.strip() for cell in row):
            continue

        # 跳过单位行
        is_unit_row = all(cell.strip().startswith('(') and cell.strip().endswith(')') for cell in row if cell.strip())
        if is_unit_row:
            continue

        # 跳过英文表头行（如 "(Item)", "(Reference)" 等）
        is_en_header_row = all(cell.strip().startswith('(') and cell.strip().endswith(')') for cell in row if cell.strip() and len(cell.strip()) > 1)
        if is_en_header_row:
            continue

        # 检查是否是数据行
        if len(row) == 0:
            continue

        first_cell = row[0].strip()
        # 检查是否是分组标题（如 "一对空接点"、"两对空接点" 等）
        is_group_title = False
        if not re.match(r"^\d+\.?\d*$", first_cell) and not any(c.isdigit() for c in first_cell):
            # 可能是分组标题，如 "一对空接点"，检查是否有 rowspan
            # 检查后面是否有单位行
            next_row_idx = data_start_idx + row_idx + 1
            if next_row_idx < len(table_data):
                next_row = table_data[next_row_idx]
                is_next_unit_row = all(cell.strip().startswith('(') and cell.strip().endswith(')') for cell in next_row if cell.strip())
                if is_next_unit_row:
                    units = [cell.strip().strip('()') for cell in next_row]
                is_group_title = True

        # 跳过分组标题行
        if is_group_title:
            continue

        details = {}
        for i, cell in enumerate(row):
            key = headers[i] if i < len(headers) else f"列{i+1}"
            if cell.strip():
                cell_val = cell.strip()

                # 处理单位
                if units and i < len(units) and units[i]:
                    unit = units[i]
                    # 如果值是简单数字，添加单位
                    if cell_val and cell_val not in ["P", "F"] and not cell_val.startswith('$') and not cell_val.startswith('('):
                        # 检查值是否已经有单位
                        if not any(u in cell_val for u in ["s", "ms", "μs", "℃", "%"]):
                            # 只对纯数字值添加单位
                            if cell_val.replace('.', '').replace('-', '').isdigit():
                                cell_val = f"{cell_val}{unit}"

                details[key] = cell_val

        if details:
            # 至少需要有一个数字值或者有结论
            has_numeric = any(re.search(r"\d+\.?\d*", v) for v in details.values() if v)
            has_conclusion = any(v in ["P", "F", "合格", "不合格"] for v in details.values() if v)
            if has_numeric or has_conclusion:
                rows.append({
                    "测量值": processed_title,
                    "数据明细": details
                })

    return rows


# ──────────────────────────────────────────────
# MD文件分块和解析
# ──────────────────────────────────────────────
def split_md_to_blocks(md_text: str) -> list:
    """将MD切分为块"""
    lines = md_text.splitlines()
    sections = []
    cur_title = None
    cur_buf = []

    def flush():
        nonlocal cur_title, cur_buf
        if cur_buf:
            content = "\n".join(cur_buf).strip()
            if content:
                sections.append((cur_title or "未命名章节", content))
        cur_title = None
        cur_buf = []

    for line in lines:
        if line.startswith('#'):
            flush()
            cur_title = line.lstrip('#').strip()
            cur_buf = [line]
        else:
            cur_buf.append(line)
    flush()
    return sections


def is_skip_block(title: str, content: str) -> bool:
    """判断是否是需要跳过的块"""
    skip_keywords = [
        "说明", "DIRECTIONS", "备注", "注：", "注:", "注意",
        "Warning", "警告", "合格证", "附录", "附件", "References"
    ]
    return any(keyword in title or keyword in content for keyword in skip_keywords)


# ──────────────────────────────────────────────
# 通用格式解析
# ──────────────────────────────────────────────
def extract_meta_generic(text: str) -> dict:
    """通用格式解析"""
    meta = {
        "证书类型": "校准证书",
        "证书状态": "正常"
    }

    for field, patterns in LABEL_PATTERNS.items():
        value = extract_value_by_patterns(text, patterns)
        if value:
            if field in ["校准人", "核验人", "签发人"]:
                name = extract_chinese_name(value)
                if name:
                    meta[field] = name
            elif field == "建议校准周期":
                if any(keyword in value for keyword in ["个月", "年", "周"]):
                    meta[field] = value
            else:
                meta[field] = value

    extract_temperature(text, meta)
    extract_humidity(text, meta)
    extract_inner_page_temp_humid(text, meta)  # 新增：提取内页温湿度
    extract_cnas_info(text, meta)
    extract_certificate_specs(text, meta)
    extract_conclusion(text, meta)

    return meta


def extract_measurement_titles(content: str) -> list:
    """从内容中提取测量项目标题，返回 (开始位置, 标题) 列表"""
    titles = []

    # 匹配 "1 外观与工作正常性检查" 这种格式
    pattern1 = re.compile(r'(\d+)\s+([^\n]+?)(?:\s*\(|$)')
    matches1 = pattern1.finditer(content)
    for match in matches1:
        full_title = match.group(2).strip()
        # 提取英文标题前面的中文部分
        clean_title = full_title
        if '(' in full_title:
            clean_title = full_title.split('(')[0].strip()
        titles.append((match.start(), clean_title))

    # 匹配 "<div style="text-align: center;">2 内时基振荡器(Internal TimeBase)</div>" 这种格式
    pattern2 = re.compile(r'<div[^>]*>\s*(\d+)\s+([^\n]+?)\s*</div>')
    matches2 = pattern2.finditer(content)
    for match in matches2:
        full_title = match.group(2).strip()
        # 提取英文标题前面的中文部分
        clean_title = full_title
        if '(' in full_title:
            clean_title = full_title.split('(')[0].strip()
        titles.append((match.start(), clean_title))

    # 按位置排序
    titles.sort(key=lambda x: x[0])
    return titles


def parse_md_to_json(md_path: str, out_dir: str = None) -> dict:
    """解析MD文件为JSON"""
    md_file = Path(md_path)
    md_text = md_file.read_text(encoding='utf-8', errors='ignore')

    blocks = split_md_to_blocks(md_text)
    final_meta = extract_meta_generic(md_text)

    all_rows = []

    for title, content in blocks:
        if is_skip_block(title, content):
            continue

        if "<table" in content:
            table_pattern = re.compile(r'(?is)<table.*?</table>')
            tables = list(table_pattern.finditer(content))

            # 提取内容中的所有测量项目标题
            measurement_titles = extract_measurement_titles(content)

            for table_match in tables:
                table_html = table_match.group(0)
                table_start = table_match.start()

                if "主要测量标准" in title:
                    continue

                # 找到表格前面最近的测量项目标题
                current_project = title
                for pos, t in sorted(measurement_titles, key=lambda x: -x[0]):
                    if pos < table_start:
                        current_project = t
                        break

                table_data = parse_table_cells(table_html)
                if table_data:
                    rows = parse_table_to_rows(table_data, current_project)
                    all_rows.extend(rows)

    result = {
        "properties": {
            "证书列表": {
                "items": {"properties": final_meta}
            }
        },
        "依据参数_中间数据": all_rows
    }

    if out_dir:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / md_file.with_suffix(".json").name
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"已保存: {out_file}")

    return result


def main():
    """主函数"""
    local_md_dir = Path("local_md")
    if not local_md_dir.exists():
        print("local_md 文件夹不存在")
        return

    out_dir = Path("local_json")
    out_dir.mkdir(exist_ok=True)

    md_files = list(local_md_dir.glob("*.md"))

    print(f"找到 {len(md_files)} 个 MD 文件")
    for md_file in md_files:
        print(f"解析: {md_file.name}")
        try:
            parse_md_to_json(md_file, out_dir)
        except Exception as e:
            print(f"解析 {md_file.name} 失败: {e}")

    print(f"\nJSON 文件已保存到: {out_dir}")


if __name__ == "__main__":
    main()
