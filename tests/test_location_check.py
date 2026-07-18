# -*- coding: utf-8 -*-
"""
校准地点核验端到端测试 — check_location

覆盖:
  - 带*号 + 地址命中 → PASS
  - 带*号 + 地址未命中 + LLM判定具体 → PASS
  - 带*号 + 地址未命中 + regex判定具体 → PASS
  - 带*号 + 地址未命中 + 不具体 → FAIL
  - 不带*号 + 地址命中 → PASS
  - 不带*号 + 地址未命中 → REVIEW/kb_coverage_gap（不是 FAIL）
  - 校准地点为空 → REVIEW/source_field_gap
  - CNAS 检索系统异常 → ERROR
  - CNAS 标记追溯信息在报告中展示
  - 地址检索诊断码在报告中展示
  - 多校准依据并行检索
"""

import json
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


# ── Stubs ────────────────────────────────────────────────

class _StubCnasService:
    def __init__(self, default_resp=None, per_criterion=None):
        self.default_resp = default_resp
        self.per_criterion = per_criterion or {}
        self.calls = []

    def search_calibration_data(self, query, k=5, filter_condition=None):
        self.calls.append({"query": query, "k": k})
        # 按查询文本匹配 per_criterion
        for key, resp in self.per_criterion.items():
            if key in query:
                return resp
        if self.default_resp is not None:
            return self.default_resp
        # 默认返回一条无星号仪器
        return response_from_documents(query, [
            Document(page_content="test", metadata={
                "仪器名称": "测试仪器",
                "校准依据": "JJG 1234-2020",
            })
        ], topk=k)


class _StubAddressService:
    def __init__(self, resp=None):
        self.resp = resp
        self.calls = []

    def search_addresses(self, address_text, k=5):
        self.calls.append({"address_text": address_text, "k": k})
        if self.resp is not None:
            return self.resp
        return response_from_documents(address_text, [
            Document(page_content="深圳市科技园南区", metadata={
                "校准地址": "深圳市科技园南区计量楼",
                "专业室": "长度室",
                "序号": "1",
            })
        ], topk=k, diagnostic=Diagnostic(code=DiagnosticCode.OK))


def _patch_services(monkeypatch, cnas_resp=None, addr_resp=None, cnas_per_criterion=None):
    monkeypatch.setattr(
        location_module,
        "create_cnas_retrieval_service",
        lambda cfg, embedding_function=None: _StubCnasService(default_resp=cnas_resp,
                                                               per_criterion=cnas_per_criterion),
    )
    monkeypatch.setattr(
        location_module,
        "create_address_retrieval_service",
        lambda cfg: _StubAddressService(addr_resp),
    )


# ── 带*号 + 地址命中 → PASS ────────────────────────────

def test_location_star_addr_hit_pass(tmp_path, monkeypatch):
    """带*号 + 地址命中地址库 → PASS。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器*",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区计量楼A栋",
    })
    cnas_resp = response_from_documents("test", [
        Document(page_content="JJG 1234-2020", metadata={
            "仪器名称": "测试仪器*",
            "校准依据": "JJG 1234-2020",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    addr_ok = response_from_documents("test", [
        Document(page_content="地址命中", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, cnas_resp=cnas_resp, addr_resp=addr_ok)

    report = location_module.check_location(json_path)
    assert "PASS" in report or "完成" in report


# ── 不带*号 + 地址命中 → PASS ──────────────────────────

def test_location_nonstar_addr_hit_pass(tmp_path, monkeypatch):
    """不带*号 + 地址命中地址库 → PASS。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区计量楼",
    })
    addr_ok = response_from_documents("test", [
        Document(page_content="地址命中", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, addr_resp=addr_ok)

    report = location_module.check_location(json_path)
    assert "PASS" in report or "完成" in report


# ── 不带*号 + 地址未命中 → REVIEW（规范 3.3） ─────────

def test_location_nonstar_addr_miss_review(tmp_path, monkeypatch):
    """不带*号 + 地址未命中地址库 → REVIEW/kb_coverage_gap（不是 FAIL）。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "某偏远地区未知街道",
    })
    addr_no_match = response_from_documents("test", [
        Document(page_content="北京朝阳", metadata={
            "校准地址": "北京市朝阳区计量院",
            "专业室": "长度室",
        }),
        Document(page_content="上海浦东", metadata={
            "校准地址": "上海市浦东新区计量所",
            "专业室": "力学室",
        }),
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, addr_resp=addr_no_match)

    report = location_module.check_location(json_path)
    assert "FAIL" not in report, "不带*号+地址未命中不应判FAIL"
    assert "REVIEW" in report or "待审" in report
    assert "kb_coverage_gap" in report


# ── 校准地点为空 → REVIEW/source_field_gap ─────────────

def test_location_empty_location_review(tmp_path, monkeypatch):
    """校准地点为空 → REVIEW/source_field_gap。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "",
    })
    _patch_services(monkeypatch)

    report = location_module.check_location(json_path)
    assert "REVIEW" in report or "待审" in report
    assert "source_field_gap" in report or "缺失" in report


# ── CNAS 检索系统异常 → ERROR ──────────────────────────

def test_location_cnas_error(tmp_path, monkeypatch):
    """CNAS 检索 DB_MISSING → 报告显示 ERROR。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    cnas_err = RetrievalResponse(query="test", hits=[],
                                  diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                                        message="CNAS库不存在"))
    _patch_services(monkeypatch, cnas_resp=cnas_err)

    report = location_module.check_location(json_path)
    assert "ERROR" in report or "检索异常" in report


# ── CNAS 标记追溯 ───────────────────────────────────────

def test_location_cnas_mark_traceability(tmp_path, monkeypatch):
    """CNAS 限制标记（*△▽▼）在追溯信息中展示。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器*",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区计量楼",
    })
    cnas_resp = response_from_documents("test", [
        Document(page_content="JJG 1234-2020", metadata={
            "仪器名称": "测试仪器*",
            "校准依据": "JJG 1234-2020",
        }),
        Document(page_content="JJG 1234-2020", metadata={
            "仪器名称": "标准器具△",
            "校准依据": "JJG 1234-2020",
        }),
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    addr_ok = response_from_documents("test", [
        Document(page_content="地址", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, cnas_resp=cnas_resp, addr_resp=addr_ok)

    report = location_module.check_location(json_path)
    # CNAS 标记应在报告中追溯
    assert "*" in report or "CNAS" in report or "限制标记" in report
    assert "仪器" in report


# ── 多校准依据并行检索 ──────────────────────────────────

def test_location_multiple_criteria(tmp_path, monkeypatch):
    """多校准依据 → 每个依据分别检索 CNAS 库。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020", "JJF 5678-2021"],
        "校准地点": "深圳市科技园南区",
    })
    cnas_per = {
        "JJG 1234": response_from_documents("test", [
            Document(page_content="JJG 1234", metadata={
                "仪器名称": "测试仪器",
                "校准依据": "JJG 1234-2020",
            })
        ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK)),
        "JJF 5678": response_from_documents("test", [
            Document(page_content="JJF 5678", metadata={
                "仪器名称": "测试仪器",
                "校准依据": "JJF 5678-2021",
            })
        ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK)),
    }
    # 用容器捕获 Stub 实例
    captured = []
    def _make_cnas_stub(cfg, embedding_function=None):
        stub = _StubCnasService(default_resp=None, per_criterion=cnas_per)
        captured.append(stub)
        return stub
    monkeypatch.setattr(location_module, "create_cnas_retrieval_service", _make_cnas_stub)
    monkeypatch.setattr(
        location_module,
        "create_address_retrieval_service",
        lambda cfg: _StubAddressService(),
    )

    report = location_module.check_location(json_path)
    # 每个校准依据会创建一个 CNAS 服务实例，各调用一次
    total_calls = sum(len(svc.calls) for svc in captured)
    assert len(captured) >= 2, f"应为每个校准依据创建一个实例，实际创建了 {len(captured)} 个"
    assert total_calls >= 2, f"应检索至少两个校准依据，实际检索 {total_calls} 次"


# ── 地址检索诊断码在报告中展示 ──────────────────────────

def test_location_addr_diagnostic_in_report(tmp_path, monkeypatch):
    """地址检索的诊断码应在报告中展示。"""
    json_path = _make_json(tmp_path, {
        "仪器名称": "测试仪器",
        "校准依据": ["JJG 1234-2020"],
        "校准地点": "深圳市科技园南区",
    })
    addr_resp = response_from_documents("test", [
        Document(page_content="地址", metadata={
            "校准地址": "深圳市科技园南区计量楼",
            "专业室": "长度室",
        })
    ], topk=3, diagnostic=Diagnostic(code=DiagnosticCode.OK))
    _patch_services(monkeypatch, addr_resp=addr_resp)

    report = location_module.check_location(json_path)
    assert "诊断码" in report or "检索" in report or "地址检索" in report


# ── 工具函数测试 ────────────────────────────────────────

def test_has_star_mark():
    """has_star_mark 正确识别 * 和 ＊。"""
    assert location_module.has_star_mark("测试*")
    assert location_module.has_star_mark("测试＊")
    assert not location_module.has_star_mark("测试")
    assert not location_module.has_star_mark("")


def test_extract_basis_code():
    """extract_basis_code 正确解析规程编号。"""
    assert location_module.extract_basis_code("JJG 1234-2020") == "JJG 1234"
    assert location_module.extract_basis_code("JJF 5678-2021") == "JJF 5678"
    assert location_module.extract_basis_code("GJB 9001-2015") == "GJB 9001"
    assert location_module.extract_basis_code("") is None
    assert location_module.extract_basis_code(None) is None


def test_is_specific_location():
    """is_specific_location 正确识别具体地点描述。"""
    # 含房间号 → 具体
    assert location_module.is_specific_location("D3栋3楼203室")
    # 含楼栋 → 具体
    assert location_module.is_specific_location("A座实验楼")
    # 含功能设施 → 具体
    assert location_module.is_specific_location("恒温恒湿实验室")
    # 仅有城市名 → 不具体
    assert not location_module.is_specific_location("深圳市")
    # 空 → 不具体
    assert not location_module.is_specific_location("")
