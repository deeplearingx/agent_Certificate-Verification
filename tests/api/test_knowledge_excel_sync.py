import asyncio
from io import BytesIO
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from api.app import APP
from langchain_app.retrieval.sync import sync_api
from langchain_app.utils import config


def _workbook(sheets):
    data = BytesIO()
    with pd.ExcelWriter(data, engine="openpyxl") as writer:
        for name, row in sheets.items():
            pd.DataFrame([row]).to_excel(writer, sheet_name=name, index=False)
    return data.getvalue()


@pytest.fixture
def upload(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_app_config", lambda: SimpleNamespace(
        root_dir=tmp_path, local_pdf_dir=tmp_path / "uploads",
    ))
    calls = []

    def capture_sync(_config, **kwargs):
        calls.append(kwargs)
        return sync_api.SyncResult(success=True, total_after_sync=1)

    monkeypatch.setattr(sync_api, "run_sync", capture_sync)

    async def post(kb_type, workbook, fields):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://test") as client:
            return await client.post(
                "/api/v1/knowledge-base/sync", files={"file": ("renamed.xlsx", workbook)},
                data={"kb_type": kb_type, **fields},
            )

    def send(kb_type, workbook, **fields):
        return asyncio.run(post(kb_type, workbook, fields))

    return send, calls


@pytest.mark.parametrize("kb_type, source_file, key, row, expected_metadata", [
    ("temperature", "温度要求.xlsx", "temp_1_温度计", {
        "细类名称": "温度计", "依据": "JJG 130", "温度": "20±5℃", "相对湿度": "≤80%", "Unnamed: 6": "2℃",
    }, {"仪器名称": "温度计", "FILE_CODE": "JJG 130", "温度要求": "20±5℃", "相对湿度要求": "≤80%", "最大温度变化范围": "2℃"}),
    ("address", "校准地点.xlsx", "addr_1", {
        "校准地址": "示例地址", "专业室": "示例实验室",
    }, {"校准地址": "示例地址", "专业室": "示例实验室"}),
    ("general_cycle", "通用建议校准周期.xlsx", "cycle_g_1_电压表", {
        "细类名称": "电压表", "依据": "JJG 1", "建议校准周期": "12个月", "中类名称": "电学",
    }, {"仪器名称": "电压表", "依据": "JJG 1", "建议校准周期": "12个月", "中类名称": "电学"}),
    ("huawei_cycle", "华为建议校准周期.xlsx", "cycle_h_1_电压表", {
        "仪器名称": "电压表", "型号规格": "A1", "依据": "JJG 1", "建议校准周期": "12个月", "备注": "仅限指定型号",
    }, {"型号规格": "A1", "依据": "JJG 1", "建议校准周期": "12个月", "备注": "仅限指定型号"}),
])
def test_native_excel_upload_preserves_source_identity_and_metadata(upload, kb_type, source_file, key, row, expected_metadata):
    send, calls = upload
    response = send(kb_type, _workbook({"基础数据": {"序号": "1", **row}}), id_column="id", text_column="content")
    assert response.status_code == 200, response.text
    sync_call, = calls
    assert sync_call["source_type"] == kb_type
    assert sync_call["source_file"] == source_file
    (record_key, text, metadata), = sync_call["source_records"]
    assert record_key == key
    assert all(metadata[field] == value for field, value in expected_metadata.items())
    assert any(value in text for value in expected_metadata.values())


def test_incompatible_source_is_rejected_before_sync(upload):
    send, calls = upload
    response = send("general_cycle", _workbook({"Sheet1": {"校准地址": "示例地址", "专业室": "示例实验室"}}))
    assert response.status_code == 400
    assert "建议校准周期" in response.json()["detail"]
    assert not calls


def test_explicit_sheet_and_column_mapping_still_work(upload):
    send, calls = upload
    workbook = _workbook({"封面": {"说明": "示例"}, "数据": {"编号": "5", "正文": "示例文本"}})
    response = send("address", workbook, sheet_name="数据", id_column="编号", text_column="正文")
    assert response.status_code == 200, response.text
    sync_call, = calls
    assert sync_call["source_file"] == ""
    assert sync_call["source_records"] == [("5", "示例文本", {})]
