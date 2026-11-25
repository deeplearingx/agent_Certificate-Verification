"""Convert knowledge base source sheets into the records used by sync."""

from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd


Record = tuple[str, str, dict[str, Any]]
HUAWEI_TEXT_COLUMNS = ("仪器名称", "型号规格", "制造商", "依据", "建议校准周期")


def _clean(value: Any) -> str:
    if pd.isna(value):
        return ""
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def build_huawei_cycle_records(frame: pd.DataFrame) -> list[Record]:
    records = []
    for _, row in frame.iterrows():
        seq = _clean(row.get("序号"))
        metadata = {column: _clean(row.get(column)) for column in HUAWEI_TEXT_COLUMNS}
        instrument = metadata["仪器名称"]
        if not instrument and not metadata["依据"]:
            continue

        business_key = f"cycle_h_{seq}_{instrument}" if seq else f"cycle_h_{instrument[:20]}"
        text = "，".join(f"{column} {metadata[column]}" for column in HUAWEI_TEXT_COLUMNS)
        note = _clean(row.get("备注"))
        if note:
            metadata["备注"] = note
        metadata["来源"] = "华为周期库"
        records.append((business_key, text, metadata))
    return records


def build_address_records(frame: pd.DataFrame) -> list[Record]:
    records = []
    for _, row in frame.iterrows():
        seq = _clean(row.get("序号"))
        address = _clean(row.get("校准地址"))
        lab = _clean(row.get("专业室"))
        if not address and not lab:
            continue

        business_key = f"addr_{seq}" if seq else f"addr_{address[:20]}"
        text = f"校准地址：{address}，专业室：{lab}"
        metadata = {"校准地址": address, "专业室": lab}
        if seq:
            metadata["序号"] = seq
        records.append((business_key, text, metadata))
    return records


def build_general_cycle_records(frame: pd.DataFrame) -> list[Record]:
    records = []
    for _, row in frame.iterrows():
        seq = _clean(row.get("序号"))
        instrument = _clean(row.get("细类名称"))
        basis = _clean(row.get("依据"))
        period = _clean(row.get("建议校准周期"))
        if not instrument and not basis:
            continue

        business_key = f"cycle_g_{seq}_{instrument}" if seq else f"cycle_g_{instrument[:20]}"
        text = f"仪器名称 {instrument}，依据 {basis}，建议校准周期 {period}"
        metadata = {"仪器名称": instrument, "依据": basis, "建议校准周期": period, "来源": "通用周期库"}
        for column in ("中类名称", "大类名称", "备注"):
            value = _clean(row.get(column))
            if value:
                metadata[column] = value
        records.append((business_key, text, metadata))
    return records


def parse_temperature_rows(frame: pd.DataFrame) -> list[dict[str, str]]:
    columns = ("序号", "细类名称", "中类名称", "大类名称", "依据", "温度", "相对湿度", "备注")
    entries = []
    for _, row in frame.iterrows():
        entry = {column: _clean(row.get(column)) for column in columns}
        entry["温度变化"] = _clean(row.get("Unnamed: 6"))
        if entry["细类名称"] or entry["温度"] or entry["相对湿度"]:
            entries.append(entry)
    return entries


def build_temperature_records(entries: list[dict[str, str]]) -> list[Record]:
    records = []
    for index, entry in enumerate(entries, start=1):
        seq = entry.get("序号", str(index))
        instrument = entry.get("细类名称", "")
        basis = entry.get("依据", "")
        temp = entry.get("温度", "")
        temp_delta = entry.get("温度变化", "")
        humidity = entry.get("相对湿度", "")

        text_parts = [f"仪器名称 {instrument}", f"依据 {basis}", f"温度要求 {temp}"]
        if temp_delta and temp_delta != "/":
            text_parts.append(f"最大温度变化范围 {temp_delta}")
        if humidity:
            text_parts.append(f"相对湿度要求 {humidity}")

        metadata = {
            "仪器名称": instrument,
            "依据": basis,
            "温度要求": temp,
            "相对湿度要求": humidity,
            "最大温度变化范围": temp_delta if temp_delta != "/" else "",
            "FILE_CODE": basis,
        }
        for column in ("中类名称", "大类名称", "备注"):
            value = entry.get(column, "")
            if value:
                metadata[column] = value
        records.append((f"temp_{seq}_{instrument}", "，".join(text_parts), metadata))
    return records


def _build_temperature_sheet(frame: pd.DataFrame) -> list[Record]:
    return build_temperature_records(parse_temperature_rows(frame))


@dataclass(frozen=True)
class ExcelLayout:
    source_file: str
    required_columns: tuple[str, ...]
    build_records: Callable[[pd.DataFrame], list[Record]]


EXCEL_LAYOUTS = {
    "temperature": ExcelLayout("温度要求.xlsx", ("细类名称", "依据", "温度", "相对湿度"), _build_temperature_sheet),
    "address": ExcelLayout("校准地点.xlsx", ("校准地址", "专业室"), build_address_records),
    "general_cycle": ExcelLayout("通用建议校准周期.xlsx", ("细类名称", "依据", "建议校准周期"), build_general_cycle_records),
    "huawei_cycle": ExcelLayout("华为建议校准周期.xlsx", ("仪器名称", "依据", "建议校准周期"), build_huawei_cycle_records),
}
