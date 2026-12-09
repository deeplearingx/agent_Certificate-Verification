# -*- coding: utf-8 -*-
"""
测试 checks/environment.py 对 retrieval 返回的不同 diagnostic.code 的分支行为。

覆盖:
  - OK               → 正常确定性比较 / LLM 辅助
  - LOW_SIMILARITY   → REVIEW / 低相似度
  - METADATA_INCOMPLETE → REVIEW / 元数据不完整
  - DB_MISSING       → ERROR
  - UNEXPECTED_ERROR → ERROR
  - EMPTY_COLLECTION → REVIEW / 知识库为空
"""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.documents import Document

from langchain_app.checks import environment as environment_module
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalResponse,
    response_from_documents,
)
from langchain_app.utils.config import get_app_config


class _DiagStubTempService:
    """Stub that returns a configured RetrievalResponse for every call."""

    def __init__(self, response: RetrievalResponse):
        self.response = response
        self.calls = []

    def search_temperature_requirements(self, instrument_name, criterion=None, k=5, basis_code=None):
        self.calls.append({
            "instrument_name": instrument_name,
            "criterion": criterion,
            "k": k,
            "basis_code": basis_code,
        })
        resp = self.response
        resp.query = instrument_name
        return resp


def _make_json(tmp_path, data: dict) -> str:
    path = tmp_path / "cert.json"
    payload = {
        "properties": {
            "证书列表": {
                "items": {
                    "properties": data,
                }
            }
        }
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _make_doc(temp_req="20±5", hum_req="45~75%", range_req="2℃") -> Document:
    return Document(
        page_content="test content",
        metadata={
            "INSTRUMENT_NAME": "测试仪器",
            "FILE_CODE": "JJG 1234",
            "FILE_NAME": "JJG 1234-2020 测试规程",
            "温度要求": temp_req,
            "相对湿度要求": hum_req,
            "最大温度变化范围": range_req,
            "认可组织": "",
        },
    )


# ── OK 路径 ──────────────────────────────────────────────

def test_env_check_ok_deterministic_pass(tmp_path, monkeypatch):
    """OK + 有意义的条目 → 确定性比较应产出 PASS。"""
    # 温度范围 20~25，温差=5℃，要求 0~15 → PASS
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "20~25℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 1234-2020"],
    })
    docs = [_make_doc(temp_req="20±5", hum_req="45~75%", range_req="0~15")]
    resp = response_from_documents("query", docs, topk=3,
                                   diagnostic=Diagnostic(code=DiagnosticCode.OK))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    report = environment_module.check_environment(json_path)
    assert "PASS" in report
    assert "LLM" not in report  # 确定性全部通过不调 LLM
    # 诊断码在报告中以 **诊断码:** OK 格式出现
    assert "OK" in report and "诊断码" in report


def test_env_check_ok_deterministic_fail(tmp_path, monkeypatch):
    """OK + 证书值明确超出要求范围 → 确定性比较应产出 FAIL。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "45.0℃",  # 超出 20±5=[15,25]
        "相对湿度": "80%",  # 超出 45~75%
        "校准依据": ["JJG 1234-2020"],
    })
    docs = [_make_doc(temp_req="20±5", hum_req="45~75%")]
    resp = response_from_documents("query", docs, topk=3,
                                   diagnostic=Diagnostic(code=DiagnosticCode.OK))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    report = environment_module.check_environment(json_path)
    assert "FAIL" in report
    assert "诊断码" in report and "OK" in report  # 诊断码在检索结果区显示
    assert "明确超出" in report


def test_env_check_ok_no_deterministic_falls_to_llm(tmp_path, monkeypatch):
    """OK + 复杂自然语言条件（不可确定性解析）→ 降级到 LLM。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "22.0℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 1234-2020"],
    })
    # 不可确定性解析的条件（中文描述而非数值）
    docs = [_make_doc(temp_req="室温环境", hum_req="通常湿度条件")]
    resp = response_from_documents("query", docs, topk=3,
                                   diagnostic=Diagnostic(code=DiagnosticCode.OK))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    llm_called = False
    def fake_llm(llm_client, criterion, current_temp, current_hum, db_entries):
        nonlocal llm_called
        llm_called = True
        return "| 温度 | 室温环境 | 22.0 ℃ | REVIEW | 需人工判断 |"
    monkeypatch.setattr(environment_module, "verify_with_llm", fake_llm)

    report = environment_module.check_environment(json_path)
    assert llm_called
    assert "REVIEW" in report or "LLM" in report
    assert "诊断码" in report and "OK" in report


# ── LOW_SIMILARITY ───────────────────────────────────────

def test_env_check_low_similarity_shows_review(tmp_path, monkeypatch):
    """LOW_SIMILARITY + 无匹配条目 → REVIEW / 低相似度。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "未知仪器",
        "温度": "22.0℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 9999-2020"],
    })
    resp = response_from_documents("query", [], topk=3,
                                   diagnostic=Diagnostic(
                                       code=DiagnosticCode.LOW_SIMILARITY,
                                       message="未匹配到温度要求记录"))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    report = environment_module.check_environment(json_path)
    assert "PASS" in report
    assert "默认标准(政策兜底)" in report
    assert "LOW_SIMILARITY" in report and "诊断码" in report

    review_cfg = get_app_config().with_overrides(default_fallback_policy="review")
    review_report = environment_module.check_environment(json_path, cfg=review_cfg)
    assert "REVIEW" in review_report
    assert "低相似度" in review_report


# ── METADATA_INCOMPLETE ─────────────────────────────────

def test_env_check_metadata_incomplete_shows_review(tmp_path, monkeypatch):
    """METADATA_INCOMPLETE → REVIEW / 元数据不完整，不调 LLM。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "22.0℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 1234-2020"],
    })
    # 有 page_content 但关键温湿度字段全为空
    docs = [Document(
        page_content="仪器名称 测试仪器，依据编号 JJG 1234",
        metadata={
            "INSTRUMENT_NAME": "测试仪器",
            "FILE_CODE": "JJG 1234",
            "温度要求": "",
            "相对湿度要求": "",
            "最大温度变化范围": "",
        },
    )]
    resp = response_from_documents("query", docs, topk=3,
                                   diagnostic=Diagnostic(
                                       code=DiagnosticCode.METADATA_INCOMPLETE,
                                       message="温度知识条目关键字段全部缺失"))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    llm_called = False
    def fake_llm(*args, **kwargs):
        nonlocal llm_called
        llm_called = True
        return "LLM result"
    monkeypatch.setattr(environment_module, "verify_with_llm", fake_llm)

    report = environment_module.check_environment(json_path)
    assert "PASS" in report
    assert "默认标准(政策兜底)" in report
    assert "METADATA_INCOMPLETE" in report and "诊断码" in report
    assert not llm_called, "METADATA_INCOMPLETE 不应调用 LLM"

    review_cfg = get_app_config().with_overrides(default_fallback_policy="review")
    review_report = environment_module.check_environment(json_path, cfg=review_cfg)
    assert "REVIEW" in review_report
    assert "元数据不完整" in review_report


# ── 系统异常路径 ─────────────────────────────────────────

@pytest.mark.parametrize("code,expected_text", [
    (DiagnosticCode.DB_MISSING, "ERROR"),
    (DiagnosticCode.UNEXPECTED_ERROR, "ERROR"),
    (DiagnosticCode.COLLECTION_MISSING, "ERROR"),
    (DiagnosticCode.EMBEDDING_UNAVAILABLE, "ERROR"),
])
def test_env_check_system_error_shows_error(tmp_path, monkeypatch, code, expected_text):
    """系统异常 → ERROR，跳过该依据。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "22.0℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 1234-2020"],
    })
    resp = RetrievalResponse(
        query="test",
        hits=[],
        diagnostic=Diagnostic(code=code, message=f"test {code.value}"),
        db_dir="/nonexistent",
        collection="test",
        topk=3,
    )
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    report = environment_module.check_environment(json_path)
    assert expected_text in report
    # 系统异常的诊断码以 [CODE] 格式出现在消息中
    assert f"[{code.value}]" in report
    assert "检索异常" in report


# ── EMPTY_COLLECTION ────────────────────────────────────

def test_env_check_empty_collection_shows_review(tmp_path, monkeypatch):
    """EMPTY_COLLECTION → REVIEW （根据 else 分支）。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "22.0℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 1234-2020"],
    })
    resp = response_from_documents("query", [], topk=3,
                                   diagnostic=Diagnostic(
                                       code=DiagnosticCode.EMPTY_COLLECTION,
                                       message="collection exists but is empty"))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    report = environment_module.check_environment(json_path)
    assert "EMPTY_COLLECTION" in report and "诊断码" in report
    assert "PASS" in report
    assert "默认标准(政策兜底)" in report

    review_cfg = get_app_config().with_overrides(default_fallback_policy="review")
    review_report = environment_module.check_environment(json_path, cfg=review_cfg)
    assert "空白占位数据" in review_report


# ── fallback_used 标记 ──────────────────────────────────

def test_env_check_fallback_used_tag(tmp_path, monkeypatch):
    """fallback_used=True → 报告中应出现降级标记。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "温度": "22.0℃",
        "相对湿度": "60%",
        "校准依据": ["JJG 1234-2020"],
    })
    docs = [_make_doc()]
    resp = response_from_documents("query", docs, topk=3,
                                   diagnostic=Diagnostic(
                                       code=DiagnosticCode.OK,
                                       fallback_used=True,
                                       message="向量搜索异常，已降级为词法匹配"))
    stub = _DiagStubTempService(resp)
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)

    report = environment_module.check_environment(json_path)
    assert "降级" in report or "fallback" in report
