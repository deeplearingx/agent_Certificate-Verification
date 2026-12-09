# -*- coding: utf-8 -*-
"""
测试 checks/cycle.py 对 retrieval 返回的不同 diagnostic.code 的分支行为。

覆盖:
  - OK               → 正常周期比较
  - DB_MISSING       → ERROR（系统异常隔离）
  - UNEXPECTED_ERROR → ERROR
  - policy_fallback  → REVIEW + [政策兜底] 标记
"""

import json
from unittest.mock import MagicMock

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


class _DiagStubCycleService:
    """Stub that returns configured RetrievalResponses."""

    def __init__(self, general_resp=None, huawei_resp=None):
        self.general_resp = general_resp
        self.huawei_resp = huawei_resp
        self.general_calls = []
        self.huawei_calls = []

    def search_general_cycle(self, instrument_name, k=5):
        self.general_calls.append({"instrument_name": instrument_name, "k": k})
        if self.general_resp is not None:
            resp = self.general_resp
            resp.query = instrument_name
            return resp
        return response_from_documents(instrument_name, [], topk=k,
                                       diagnostic=Diagnostic(code=DiagnosticCode.LOW_SIMILARITY))

    def search_huawei_cycle(self, instrument_name, k=5):
        self.huawei_calls.append({"instrument_name": instrument_name, "k": k})
        if self.huawei_resp is not None:
            resp = self.huawei_resp
            resp.query = instrument_name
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


def _make_cycle_doc(period="12个月") -> Document:
    return Document(
        page_content="test cycle content",
        metadata={
            "仪器名称": "测试仪器",
            "依据": "JJG 1234-2020",
            "建议校准周期": period,
            "来源": "通用数据库",
        },
    )


# ── 系统异常路径 ─────────────────────────────────────────

def test_cycle_check_system_error_general(tmp_path, monkeypatch):
    """通用库 DB_MISSING → 报告中应出现 ERROR。"""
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
    err_resp = RetrievalResponse(query="test", hits=[],
                                  diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                                        message="通用周期库不存在"))
    stub = _DiagStubCycleService(general_resp=err_resp)
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 系统异常应显示错误信息，但不影响日期逻辑等纯规则结果
    assert "检索异常" in report or "ERROR" in report or "DB_MISSING" in report
    # 日期逻辑核验应不受影响
    assert "日期逻辑" in report


def test_cycle_check_system_error_huawei(tmp_path, monkeypatch):
    """华为库系统异常 + 通用库 OK → 能正常得到周期建议。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "华为测试仪器",
        "接收日期": "2024-01-01",
        "校准日期": "2024-01-15",
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "华为技术有限公司",
    })
    huawei_err = RetrievalResponse(query="test", hits=[],
                                    diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                                          message="华为库不存在"))
    general_ok = response_from_documents("test", [_make_cycle_doc("12个月")], topk=3,
                                          diagnostic=Diagnostic(code=DiagnosticCode.OK))
    stub = _DiagStubCycleService(general_resp=general_ok, huawei_resp=huawei_err)
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 通用库 OK 应能继续判断
    assert "12个月" in report or "周期" in report


# ── policy_fallback 路径 ─────────────────────────────────

def test_cycle_check_policy_fallback_marked(tmp_path, monkeypatch):
    """通用库和华为库都无匹配 → 使用默认周期，应标记政策兜底。"""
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
    # 两个库都返回 LOW_SIMILARITY 无结果
    low_resp = response_from_documents("test", [], topk=3,
                                        diagnostic=Diagnostic(code=DiagnosticCode.LOW_SIMILARITY))
    stub = _DiagStubCycleService(general_resp=low_resp, huawei_resp=None)
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 政策兜底标记（满足默认条件即 PASS）
    assert "政策兜底" in report
    assert "| PASS |" in report
    assert "[PASS / 政策兜底]" in report
    assert "[政策兜底]" in report or "默认标准(兜底)" in report

    review_cfg = get_app_config().with_overrides(default_fallback_policy="review")
    review_report = cycle_module.check_cycle_reasonableness(json_path, cfg=review_cfg)
    assert "REVIEW" in review_report


def test_cycle_check_kb_hit_not_marked_as_fallback(tmp_path, monkeypatch):
    """知识库匹配 → 不应该出现政策兜底标记。"""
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
    general_ok = response_from_documents("test", [_make_cycle_doc("12个月")], topk=3,
                                          diagnostic=Diagnostic(code=DiagnosticCode.OK))
    stub = _DiagStubCycleService(general_resp=general_ok, huawei_resp=None)
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 知识库匹配不应有政策兜底标记
    assert "政策兜底" not in report


# ── 纯规则不受检索影响 ─────────────────────────────────

def test_cycle_check_date_logic_unaffected_by_retrieval_error(tmp_path, monkeypatch):
    """检索异常不应改变日期逻辑核验结果。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "接收日期": "2024-02-01",
        "校准日期": "2024-01-15",  # 接收日期晚于校准日期 → 日期逻辑错误
        "相对湿度": "50%",
        "温度": "23℃",
        "建议校准周期": "12个月",
        "校准依据": ["JJG 1234-2020"],
        "委托单位": "普通客户",
    })
    err_resp = RetrievalResponse(query="test", hits=[],
                                  diagnostic=Diagnostic(code=DiagnosticCode.UNEXPECTED_ERROR,
                                                        message="未知错误"))
    stub = _DiagStubCycleService(general_resp=err_resp)
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 日期逻辑依然应该报告错误（接收日期 > 校准日期）
    assert "错误" in report or "晚于" in report


# ── 双库系统异常 → ERROR（不使用政策兜底） ──────────────────

def test_cycle_check_both_system_error_shows_error_not_fallback(tmp_path, monkeypatch):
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
    stub = _DiagStubCycleService(general_resp=both_err, huawei_resp=both_err)
    monkeypatch.setattr(cycle_module, "create_cycle_retrieval_service", lambda cfg: stub)

    report = cycle_module.check_cycle_reasonableness(json_path)
    # 双库异常 → 应出现 ERROR 标记
    assert "ERROR" in report or "系统异常" in report
    # 不应使用政策兜底（默认值）
    assert "政策兜底" not in report
    # 日期逻辑不应受影响
    assert "日期逻辑" in report
