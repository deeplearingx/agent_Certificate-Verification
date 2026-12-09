# -*- coding: utf-8 -*-
"""
测试 checks/location.py 对 retrieval 返回的不同 diagnostic.code 的分支行为。

覆盖:
  - CNAS 检索系统异常 → ERROR
  - 地址检索系统异常 → ERROR
  - 校准地点缺失    → FAIL / source_field_gap
  - 正常匹配        → PASS
  - 诊断码和降级标记 → 报告中可见
"""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.documents import Document

from langchain_app.checks import location as location_module
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalResponse,
    response_from_documents,
)


def _make_json(tmp_path, data: dict) -> str:
    path = tmp_path / "loc_cert.json"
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


# ── Stub: CNAS 检索 ──────────────────────────────────────

class _StubCnasService:
    def __init__(self, resp=None):
        self.resp = resp
        self.calls = []

    def search_calibration_data(self, query, k=5, filter_condition=None):
        self.calls.append({"query": query, "k": k})
        if self.resp is not None:
            return self.resp
        # 默认：返回一条无星号仪器
        return response_from_documents(query, [
            Document(page_content="test", metadata={
                "仪器名称": "测试仪器",
                "校准依据": "JJG 1234-2020",
            })
        ], topk=k)


# ── Stub: 地址检索 ────────────────────────────────────────

class _StubAddressService:
    def __init__(self, resp=None):
        self.resp = resp
        self.calls = []

    def search_addresses(self, address_text, k=5):
        self.calls.append({"address_text": address_text, "k": k})
        if self.resp is not None:
            return self.resp
        # 默认：返回一条匹配的地址
        return response_from_documents(address_text, [
            Document(page_content="深圳市科技园南区", metadata={
                "校准地址": "深圳市科技园南区计量楼",
                "专业室": "长度室",
                "序号": "1",
            })
        ], topk=k, diagnostic=Diagnostic(code=DiagnosticCode.OK))


# ── 辅助函数：替换检索服务 ──────────────────────────────

def _patch_services(monkeypatch, cnas_resp=None, addr_resp=None):
    monkeypatch.setattr(
        location_module,
        "create_cnas_retrieval_service",
        lambda cfg, embedding_function=None: _StubCnasService(cnas_resp),
    )
    monkeypatch.setattr(
        location_module,
        "create_address_retrieval_service",
        lambda cfg: _StubAddressService(addr_resp),
    )


def test_retrieval_services_reuse_supplied_embedder(monkeypatch):
    embedder = object()
    seen = []
    response = RetrievalResponse(query="test", hits=[], diagnostic=Diagnostic(
        code=DiagnosticCode.DB_MISSING, message="unavailable"))

    def cnas_factory(cfg, embedding_function=None):
        seen.append(embedding_function)
        return _StubCnasService(response)

    def address_factory(cfg, embedding_function=None):
        seen.append(embedding_function)
        return _StubAddressService()

    monkeypatch.setattr(location_module, "create_cnas_retrieval_service", cnas_factory)
    monkeypatch.setattr(location_module, "create_address_retrieval_service", address_factory)
    location_module.search_instruments_by_basis_code(object(), "JJG 1234-2020", embedding_function=embedder)
    location_module.search_address_in_db(object(), "深圳市科技园南区", embedding_function=embedder)
    assert seen == [embedder, embedder]


def test_unknown_cnas_mark_cannot_produce_location_pass(tmp_path, monkeypatch):
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器", "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区某工厂实验室",
    })
    resp = RetrievalResponse(query="test", hits=[], diagnostic=Diagnostic(
        code=DiagnosticCode.NO_SAME_BASIS, message="未找到同依据记录"))
    unmatched_addr = RetrievalResponse(
        query="深圳市科技园南区某工厂实验室",
        hits=[],
        diagnostic=Diagnostic(code=DiagnosticCode.LOW_SIMILARITY),
    )
    _patch_services(monkeypatch, cnas_resp=resp, addr_resp=unmatched_addr)
    report = location_module.check_location(json_path)
    assert "未知" in report
    assert "判定: **REVIEW**" in report

    # Laboratory address matched in authorized address DB still PASSes without needing `*`.
    lab_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器", "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区计量楼",
    })
    _patch_services(monkeypatch, cnas_resp=resp)
    lab_report = location_module.check_location(lab_path)
    assert "未知" in lab_report
    assert "判定: **PASS**" in lab_report


# ── CNAS 系统异常 ────────────────────────────────────────

def test_location_cnas_system_error_shows_warning(tmp_path, monkeypatch):
    """CNAS 检索 DB_MISSING → 报告中应出现 ERROR 信息。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    err_resp = RetrievalResponse(query="test", hits=[],
                                  diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                                        message="CNAS 库不存在"))
    _patch_services(monkeypatch, cnas_resp=err_resp)

    report = location_module.check_location(json_path)
    assert "ERROR" in report or "检索异常" in report or "DB_MISSING" in report


# ── 地址系统异常 ─────────────────────────────────────────

def test_location_address_system_error_shows_error(tmp_path, monkeypatch):
    """地址库检索 UNEXPECTED_ERROR → 判定为 ERROR。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    addr_err = response_from_documents("test", [
        Document(page_content="error", metadata={"_error": True,
                                                  "_error_code": "UNEXPECTED_ERROR",
                                                  "_error_message": "地址库异常"})
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.UNEXPECTED_ERROR, message="地址库异常"))
    # search_address_in_db 已修改为当系统异常时返回 error 标记的列表
    _patch_services(monkeypatch, addr_resp=addr_err)

    report = location_module.check_location(json_path)
    assert "ERROR" in report


# ── 校准地点缺失 ─────────────────────────────────────────

def test_location_empty_location_shows_fail(tmp_path, monkeypatch):
    """校准地点为空 → FAIL / source_field_gap。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "",
    })
    _patch_services(monkeypatch)

    report = location_module.check_location(json_path)
    assert "FAIL" in report or "不通过" in report
    assert "source_field_gap" in report or "缺失" in report


# ── 正常地址命中 ─────────────────────────────────────────

def test_location_normal_match(tmp_path, monkeypatch):
    """正常匹配 → PASS。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区计量楼A栋",
    })
    addr_ok = response_from_documents("test", [
        Document(page_content="深圳市科技园南区计量楼", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
            "序号": "1",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, addr_resp=addr_ok)

    report = location_module.check_location(json_path)
    assert "PASS" in report or "完成" in report


# ── 诊断码信息展示 ──────────────────────────────────────

def test_location_diagnostic_code_in_report(tmp_path, monkeypatch):
    """报告中应展示检索诊断码信息。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    addr_ok = response_from_documents("test", [
        Document(page_content="地址", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, addr_resp=addr_ok)

    report = location_module.check_location(json_path)
    # 报告中应出现诊断码或检索来源信息
    assert "诊断码" in report or "检索" in report or "地址检索" in report


# ── 地址 METADATA_INCOMPLETE ───────────────────────────────

def test_location_address_metadata_incomplete_shows_review(tmp_path, monkeypatch):
    """地址检索 METADATA_INCOMPLETE → REVIEW / 元数据不完整。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    # 有 page_content 但关键地址字段全为空
    addr_resp = response_from_documents("test", [
        Document(page_content="some address text", metadata={
            "校准地址": "",
            "专业室": "",
        })
    ], topk=3, diagnostic=Diagnostic(
        code=DiagnosticCode.METADATA_INCOMPLETE,
        message="地址知识条目关键字段全部缺失"))
    _patch_services(monkeypatch, addr_resp=addr_resp)

    report = location_module.check_location(json_path)
    assert "REVIEW" in report or "待审" in report
    assert "元数据" in report or "METADATA_INCOMPLETE" in report


# ── 地址 EMPTY_COLLECTION ─────────────────────────────────

def test_location_address_empty_collection_shows_review(tmp_path, monkeypatch):
    """地址检索 EMPTY_COLLECTION → REVIEW / 知识库为空。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    addr_resp = response_from_documents("test", [], topk=3,
                                          diagnostic=Diagnostic(
                                              code=DiagnosticCode.EMPTY_COLLECTION,
                                              message="地址集合为空"))
    _patch_services(monkeypatch, addr_resp=addr_resp)

    report = location_module.check_location(json_path)
    assert "REVIEW" in report or "待审" in report or "EMPTY_COLLECTION" in report


# ── 地址 LOW_SIMILARITY + 无星号 → REVIEW ─────────────────

def test_location_address_low_similarity_nonstar_review(tmp_path, monkeypatch):
    """地址检索 LOW_SIMILARITY + 无星号 → REVIEW（不是 FAIL）。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "偏远地区未知地点",
    })
    addr_resp = response_from_documents("test", [], topk=3,
                                          diagnostic=Diagnostic(
                                              code=DiagnosticCode.LOW_SIMILARITY,
                                              message="未匹配到校准地点记录"))
    _patch_services(monkeypatch, addr_resp=addr_resp)

    report = location_module.check_location(json_path)
    # 无星号 + LOW_SIMILARITY → REVIEW（不是 FAIL）
    assert "REVIEW" in report or "待审" in report
    assert "FAIL" not in report


# ── CNAS EMPTY_COLLECTION ──────────────────────────────────

def test_location_cnas_empty_collection_shows_warning(tmp_path, monkeypatch):
    """CNAS 检索 EMPTY_COLLECTION → 报告中应出现警告信息。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    cnas_empty = response_from_documents("test", [], topk=3,
                                          diagnostic=Diagnostic(
                                              code=DiagnosticCode.EMPTY_COLLECTION,
                                              message="CNAS集合为空"))
    addr_ok = response_from_documents("test", [
        Document(page_content="地址", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, cnas_resp=cnas_empty, addr_resp=addr_ok)

    report = location_module.check_location(json_path)
    assert "WARNING" in report or "EMPTY_COLLECTION" in report or "空" in report


# ── 无星号 + 地址库未命中 → REVIEW（不是 FAIL） ────────────

def test_location_nonstar_addr_miss_is_review_not_fail(tmp_path, monkeypatch):
    """无星号 + 地址检索有结果但不匹配 → REVIEW/kb_coverage_gap（不是 FAIL）。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "某市某区某路",
    })
    # 地址检索返回了结果，但都不匹配（距离大、不包含）
    addr_no_match = response_from_documents("test", [
        Document(page_content="北京市朝阳区", metadata={
            "校准地址": "北京市朝阳区计量院",
            "专业室": "长度室",
            "序号": "1",
        }),
        Document(page_content="上海市浦东新区", metadata={
            "校准地址": "上海市浦东新区计量所",
            "专业室": "力学室",
            "序号": "2",
        }),
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, addr_resp=addr_no_match)

    report = location_module.check_location(json_path)
    # 文档规范：知识库无匹配时不得判FAIL → 应为REVIEW
    assert "FAIL" not in report, "无星号+地址未命中不应判FAIL"
    assert "REVIEW" in report or "待审" in report
    assert "kb_coverage_gap" in report
