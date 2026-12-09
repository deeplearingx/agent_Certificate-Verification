# -*- coding: utf-8 -*-
"""
周期核验端到端测试 — check_cycle_reasonableness

覆盖:
  - 确定性周期比较（匹配/不匹配）
  - LLM 降级路径（非确定性格式）
  - 政策兜底标记与默认值
  - 华为库优先检索 + 通用库二次检索
  - 双库系统异常 → ERROR（不使用兜底）
  - 日期逻辑核验（接收日 vs 校准日）
  - 内外页温湿度一致性核验
  - 多依据并行检索
"""

import json
import pytest
from langchain_core.documents import Document

from langchain_app.checks import cycle as cycle_module
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalResponse,
    response_from_documents,
)
from langchain_app.utils.config import get_app_config


class _StubCycleService:
    """Stub 周期检索服务，可配置多个依据的返回结果。"""

    def __init__(self, general_map=None, huawei_map=None):
        """
        Args:
            general_map: dict of criterion → RetrievalResponse（通用库）
            huawei_map: dict of criterion → RetrievalResponse（华为库）
        """
        self.general_map = general_map or {}
        self.huawei_map = huawei_map or {}
        self.general_calls = []
        self.huawei_calls = []

    def search_general_cycle(self, instrument_name, k=5):
        self.general_calls.append(instrument_name)
        resp = self.general_map.get(instrument_name)
        if resp is not None:
            return resp
        return response_from_documents(instrument_name, [], topk=k,
                                       diagnostic=Diagnostic(code=DiagnosticCode.LOW_SIMILARITY))

    def search_huawei_cycle(self, instrument_name, k=5):
        self.huawei_calls.append(instrument_name)
        resp = self.huawei_map.get(instrument_name)
        if resp is not None:
            return resp
        return response_from_documents(instrument_name, [], topk=k,
                                       diagnostic=Diagnostic(code=DiagnosticCode.LOW_SIMILARITY))


def _make_json(tmp_path, data: dict) -> str:
    path = tmp_path / "cycle_cert.json"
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


def _make_cycle_doc(period="12个月", instrument="测试仪器", basis="JJG 1234-2020") -> Document:
    return Document(
        page_content=f"cycle {period}",
        metadata={
            "仪器名称": instrument,
            "依据": basis,
            "建议校准周期": period,
            "来源": "通用数据库",
        },
    )


# ── 确定性比较：周期匹配 ────────────────────────────────

def test_cycle_deterministic_match(tmp_path, monkeypatch):
    """确定性比较：证书周期与知识库一致 → 应显示 PASS。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    general_ok = response_from_documents(
        "test", [_make_cycle_doc("12个月")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={
        "测试仪器 JJG 1234-2020": general_ok,
    })
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "PASS" in report or "一致" in report
    assert "日期逻辑" in report  # 日期核验不应受影响


# ── 确定性比较：周期不匹配 ──────────────────────────────

def test_cycle_deterministic_mismatch(tmp_path, monkeypatch):
    """确定性比较：证书周期与知识库不一致 → 应显示 FAIL。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "6个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    general_ok = response_from_documents(
        "test", [_make_cycle_doc("12个月")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={
        "测试仪器 JJG 1234-2020": general_ok,
    })
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 确定性比较应检测到不一致
    assert "不一致" in report or "FAIL" in report


# ── 政策兜底 ────────────────────────────────────────────

def test_cycle_policy_fallback_with_default(tmp_path, monkeypatch):
    """知识库无匹配 → 默认周期兜底；满足 ≤12个月 即 PASS，并支持 review 模式。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "未知仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 9999-2020"],
        "委托单位": "普通客户",
    })
    low_resp = response_from_documents("test", [], topk=3,
                                        diagnostic=Diagnostic(code=DiagnosticCode.LOW_SIMILARITY))
    stub = _StubCycleService(general_map={"未知仪器 JJG 9999-2020": low_resp})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "政策兜底" in report
    assert "| PASS |" in report
    assert "REVIEW" not in report

    review_cfg = get_app_config().with_overrides(default_fallback_policy="review")
    review_report = cycle_module.check_cycle_reasonableness(json_path, cfg=review_cfg)
    assert "政策兜底" in review_report
    assert "REVIEW" in review_report


def test_cycle_default_mismatch_cannot_fail_without_matched_reference(tmp_path, monkeypatch):
    json_path = _make_json(tmp_path, {
        "仪器名称": "未知仪器", "建议校准周期": "6个月",
        "校准依据": ["JJF 1957-2021"], "委托单位": "普通客户",
    })
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: _StubCycleService())
    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "政策兜底" in report and "| PASS |" in report
    assert "| FAIL |" not in report


def test_cycle_missing_period_and_reference_cannot_be_invented_by_llm(tmp_path, monkeypatch):
    json_path = _make_json(tmp_path, {
        "仪器名称": "未知仪器", "校准依据": ["JJF 1957-2021"], "委托单位": "普通客户",
    })
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: _StubCycleService())
    monkeypatch.setattr(cycle_module, "verify_cycle_with_llm",
                        lambda *args: pytest.fail("No reference must use deterministic default"))
    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "政策兜底" in report and "| PASS |" in report

    over_path = _make_json(tmp_path, {
        "仪器名称": "未知仪器", "建议校准周期": "24个月",
        "校准依据": ["JJF 1957-2021"], "委托单位": "普通客户",
    })
    over_report = cycle_module.check_cycle_reasonableness(over_path)
    assert "政策兜底" in over_report and "| FAIL |" in over_report


def test_cycle_uses_instrument_name_stored_as_document_text(tmp_path, monkeypatch):
    json_path = _make_json(tmp_path, {
        "仪器名称": "光功率计", "建议校准周期": "12个月",
        "校准依据": ["JJG 965-2013"], "委托单位": "普通客户",
    })
    doc = Document(page_content="光功率计", metadata={
        "依据": "JJG965-2013", "建议校准周期": "1年", "备注": "字段：仪器名称",
    })
    stub = _StubCycleService(general_map={
        "光功率计 JJG 965-2013": response_from_documents("test", [doc]),
    })
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)
    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "光功率计 / JJG965-2013" in report
    assert "政策兜底" not in report
    assert "| PASS |" in report


# ── 华为库优先 ──────────────────────────────────────────

def test_cycle_huawei_priority(tmp_path, monkeypatch):
    """华为客户 → 优先检索华为库，命中后不查通用库。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "华为测试仪器",
        "型号规格": "HUAWEI-X1",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "华为技术有限公司",
    })
    huawei_ok = response_from_documents(
        "HUAWEI-X1 JJG 1234-2020", [_make_cycle_doc("12个月", instrument="华为测试仪器")],
        topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(huawei_map={"HUAWEI-X1 JJG 1234-2020": huawei_ok})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 华为库命中 → 应出现在报告中
    assert "华为" in report or "12个月" in report
    # 不应对通用库产生调用
    assert len(stub.general_calls) == 0


# ── 多依据并行检索 ──────────────────────────────────────

def test_cycle_multiple_criteria(tmp_path, monkeypatch):
    """多校准依据 → 每个依据分别检索。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020", "JJF 5678-2021"],
        "委托单位": "普通客户",
    })
    general_ok_1 = response_from_documents(
        "test", [_make_cycle_doc("12个月", basis="JJG 1234-2020")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    general_ok_2 = response_from_documents(
        "test", [_make_cycle_doc("24个月", basis="JJF 5678-2021")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={
        "测试仪器 JJG 1234-2020": general_ok_1,
        "测试仪器 JJF 5678-2021": general_ok_2,
    })
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 两个依据都应被检索
    assert len(stub.general_calls) == 2


# ── 日期逻辑核验 ────────────────────────────────────────

def test_cycle_date_logic_error(tmp_path, monkeypatch):
    """接收日期晚于校准日期 → 日期逻辑错误。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-02-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    general_ok = response_from_documents(
        "test", [_make_cycle_doc("12个月")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={"测试仪器 JJG 1234-2020": general_ok})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "错误" in report or "晚于" in report


# ── 日期逻辑正常 ────────────────────────────────────────

def test_cycle_date_logic_ok(tmp_path, monkeypatch):
    """接收日期早于校准日期 → 日期逻辑正确。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    general_ok = response_from_documents(
        "test", [_make_cycle_doc("12个月")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={"测试仪器 JJG 1234-2020": general_ok})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "早于" in report or "正确" in report


# ── 温湿度一致性核验 ────────────────────────────────────

def test_cycle_env_consistency_match(tmp_path, monkeypatch):
    """内外页温湿度一致 → 一致。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "温度": "23℃",
        "相对湿度": "50%RH",
        "温度_内页": "23℃",
        "相对湿度_内页": "50%RH",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    general_ok = response_from_documents(
        "test", [_make_cycle_doc("12个月")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={"测试仪器 JJG 1234-2020": general_ok})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "一致" in report


def test_cycle_env_consistency_mismatch(tmp_path, monkeypatch):
    """内外页温湿度不一致 → 不一致。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "温度": "23℃",
        "相对湿度": "50%RH",
        "温度_内页": "25℃",
        "相对湿度_内页": "60%RH",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    general_ok = response_from_documents(
        "test", [_make_cycle_doc("12个月")], topk=3,
        diagnostic=Diagnostic(code=DiagnosticCode.OK),
    )
    stub = _StubCycleService(general_map={"测试仪器 JJG 1234-2020": general_ok})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "不一致" in report


# ── 双库系统异常 → ERROR（不使用兜底） ──────────────────

def test_cycle_both_system_error_skip_fallback(tmp_path, monkeypatch):
    """华为+通用库均系统异常 → 报告标记 ERROR，不使用政策兜底。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    both_err = RetrievalResponse(query="test", hits=[],
                                  diagnostic=Diagnostic(code=DiagnosticCode.UNEXPECTED_ERROR,
                                                        message="数据库损坏"))
    stub = _StubCycleService(general_map={"测试仪器 JJG 1234-2020": both_err})
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    assert "ERROR" in report or "系统异常" in report
    assert "政策兜底" not in report


# ── _extract_period_months 工具函数 ─────────────────────

def test_extract_period_months():
    """_extract_period_months 支持各种格式。"""
    from langchain_app.checks.cycle import _extract_period_months
    assert _extract_period_months("12个月") == 12.0
    assert _extract_period_months("6月") == 6.0
    assert _extract_period_months("1年") == 12.0
    assert _extract_period_months("24个月") == 24.0
    assert _extract_period_months("1.5年") == 18.0
    assert _extract_period_months("3") == 3.0
    assert _extract_period_months("") is None
    assert _extract_period_months(None) is None


# ── _parse_date 工具函数 ────────────────────────────────

def test_parse_date():
    """parse_date 支持多种格式。"""
    from langchain_app.checks.cycle import parse_date
    from datetime import datetime
    assert parse_date("2024-01-15") == datetime(2024, 1, 15)
    assert parse_date("2024/01/15") == datetime(2024, 1, 15)
    assert parse_date("2024.01.15") == datetime(2024, 1, 15)
    assert parse_date("") is None
    assert parse_date(None) is None
