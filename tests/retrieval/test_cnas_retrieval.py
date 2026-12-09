# -*- coding: utf-8 -*-
"""
CNAS 检索服务独立测试 — CnasRetrievalService

覆盖:
  - 正常检索返回 OK
  - DB_MISSING（数据库目录不存在）
  - EMPTY_COLLECTION（集合存在但无数据）
  - LOW_SIMILARITY（无匹配记录）
  - NO_SAME_BASIS（filter_condition 过滤后无结果）
  - UNEXPECTED_ERROR（检索异常）
"""

import pytest
from langchain_core.documents import Document

from langchain_app.retrieval.cnas import CnasRetrievalService, _criterion_file_code
from langchain_app.retrieval.types import DiagnosticCode, RetrievalResponse


def test_criterion_search_passes_shared_embedder(monkeypatch):
    from langchain_app.retrieval import cnas

    embedder = object()
    calls = []

    class Service:
        def search_calibration_data(self, query, k, filter_condition):
            calls.append((query, k, filter_condition))
            return "result"

    def factory(config, embedding_function=None):
        assert embedding_function is embedder
        return Service()

    monkeypatch.setattr(cnas, "create_cnas_retrieval_service", factory)
    assert cnas.search_calibration_by_criterion("JJG 840-2015", object(), k=1, embedding_function=embedder) == "result"
    assert calls == [("JJG 840-2015", 1, {"file_code": "JJG840"})]


class _FakeDb:
    """模拟 VectorDatabase，不依赖真实 Chroma。"""

    def __init__(self, docs=None, count=None, search_error=None, last_search_used_fallback=False):
        self.docs = docs or []
        self._count = count
        self.search_error = search_error
        self._last_search_used_fallback = last_search_used_fallback

    @property
    def last_search_used_fallback(self):
        return self._last_search_used_fallback

    def similarity_search(self, query, k=5, filter_condition=None):
        if self.search_error:
            raise self.search_error
        if filter_condition:
            return [d for d in self.docs if
                    any(v in str(d.metadata.get(k, "")) for k, v in filter_condition.items())]
        return self.docs

    def count(self):
        if self._count is not None:
            return self._count
        return len(self.docs)


@pytest.fixture
def service(tmp_path):
    """创建一个 CnasRetrievalService 实例（使用 tmp_path）。"""
    svc = CnasRetrievalService.__new__(CnasRetrievalService)
    svc.db_dir = str(tmp_path)  # 存在的目录，避免 DB_MISSING
    svc.collection_name = "calibration_data"
    svc.logical_collection = "calibration_data"
    svc.db = None
    return svc


# ── DB_MISSING ──────────────────────────────────────────

def test_cnas_db_missing():
    """数据库目录不存在 → DB_MISSING。"""
    svc = CnasRetrievalService(
        db_dir="/nonexistent_path_xyz",
        resolve_from_pointer=False,
    )
    resp = svc.search_calibration_data("测试查询", k=3)
    assert isinstance(resp, RetrievalResponse)
    assert resp.diagnostic.code == DiagnosticCode.DB_MISSING
    assert not resp.ok


# ── EMPTY_COLLECTION ────────────────────────────────────

def test_cnas_empty_collection(service):
    """集合存在但为空 → EMPTY_COLLECTION。"""
    service.db = _FakeDb(docs=[], count=0)
    resp = service.search_calibration_data("测试查询", k=3)
    assert resp.diagnostic.code == DiagnosticCode.EMPTY_COLLECTION


# ── 正常检索 → OK ──────────────────────────────────────

def test_cnas_ok(service):
    """正常检索到 CNAS 数据 → OK。"""
    docs = [
        Document(page_content="JJG 1234-2020", metadata={
            "仪器名称": "测试仪器*",
            "校准依据": "JJG 1234-2020",
            "测量范围": "0~100",
            "不确定度": "0.01",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=10)
    resp = service.search_calibration_data("JJG 1234-2020", k=3)
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert len(list(resp)) == 1


# ── LOW_SIMILARITY ──────────────────────────────────────

def test_cnas_low_similarity(service):
    """检索无结果且无 filter_condition → LOW_SIMILARITY。"""
    service.db = _FakeDb(docs=[], count=5)
    resp = service.search_calibration_data("未知仪器", k=3)
    assert resp.diagnostic.code == DiagnosticCode.LOW_SIMILARITY


# ── NO_SAME_BASIS（filter 后无结果） ─────────────────────

def test_cnas_no_same_basis(service):
    """有 filter_condition 但过滤后无结果 → NO_SAME_BASIS。"""
    docs = [
        Document(page_content="JJG 1234-2020", metadata={
            "仪器名称": "测试仪器*",
            "校准依据": "JJG 1234-2020",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5)
    # filter_condition 无匹配
    resp = service.search_calibration_data("JJG 9999-2020", k=3,
                                            filter_condition={"校准依据": "JJG 9999-2020"})
    assert resp.diagnostic.code == DiagnosticCode.NO_SAME_BASIS


# ── UNEXPECTED_ERROR ────────────────────────────────────

def test_cnas_unexpected_error(service):
    """检索时抛出异常 → UNEXPECTED_ERROR。"""
    service.db = _FakeDb(docs=[], count=5, search_error=RuntimeError("Chroma 异常"))
    resp = service.search_calibration_data("测试查询", k=3)
    assert resp.diagnostic.code == DiagnosticCode.UNEXPECTED_ERROR


# ── 工厂函数 ────────────────────────────────────────────

def test_create_cnas_retrieval_service():
    """create_cnas_retrieval_service 返回有效实例。"""
    from langchain_app.retrieval.cnas import create_cnas_retrieval_service

    class MockConfig:
        cnas_db_dir = "/mock/path"
        cnas_collection = "mock_cnas"
        embed_model_path = "mock-model"

    svc = create_cnas_retrieval_service(MockConfig())
    assert isinstance(svc, CnasRetrievalService)
    assert svc.db_dir == "/mock/path"


# ── EMBEDDING_UNAVAILABLE ─────────────────────────────

def test_cnas_embedding_unavailable(service):
    """向量搜索降级为词法匹配时 → EMBEDDING_UNAVAILABLE + fallback_used=True。"""
    docs = [
        Document(page_content="JJG 1234-2020 频率", metadata={
            "仪器名称": "频率计",
            "file_code": "JJG 1234-2020",
            "standard_name": "JJG 1234-2020",
            "被测量": "频率",
            "不确定度": "0.01%",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5, last_search_used_fallback=True)
    resp = service.search_calibration_data("频率计 JJG 1234-2020", k=3)
    assert resp.diagnostic.code == DiagnosticCode.EMBEDDING_UNAVAILABLE
    assert resp.diagnostic.fallback_used is True
    assert len(list(resp)) == 1


def test_cnas_criterion_key_preserves_specialty_qualifier():
    assert _criterion_file_code("JJF(电子)0029-2019") == "JJF电子0029"
    assert _criterion_file_code("JJG 238-2018") == "JJG238"
