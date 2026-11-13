# -*- coding: utf-8 -*-
"""
温度检索服务独立测试 — TemperatureRetrievalService

覆盖:
  - 正常检索返回 OK
  - DB_MISSING（数据库目录不存在）
  - EMPTY_COLLECTION（集合存在但无数据）
  - LOW_SIMILARITY（无匹配记录）
  - METADATA_INCOMPLETE（关键字段全部缺失）
  - UNEXPECTED_ERROR（检索异常）
  - basis_code 精确过滤优先（规范 4.4）
  - basis_code 过滤无结果时回退到向量检索
"""

import pytest
from langchain_core.documents import Document

from langchain_app.retrieval.temperature import TemperatureRetrievalService
from langchain_app.retrieval.types import DiagnosticCode, RetrievalResponse


class _FakeDb:
    """模拟 VectorDatabase，不依赖真实 Chroma。"""

    def __init__(self, docs=None, count=None, search_error=None, filter_result=None,
                 last_search_used_fallback=False):
        self.docs = docs or []
        self._count = count
        self.search_error = search_error
        self.filter_result = filter_result
        self.last_filter_condition = None
        self._last_search_used_fallback = last_search_used_fallback

    def similarity_search(self, query, k=5, filter_condition=None):
        self.last_filter_condition = filter_condition
        if self.search_error:
            raise self.search_error
        if filter_condition and self.filter_result is not None:
            return self.filter_result
        return self.docs

    def search_by_metadata(self, predicate, k=5):
        if self.search_error:
            raise self.search_error
        candidates = self.filter_result if self.filter_result is not None else self.docs
        return [doc for doc in candidates if predicate(doc.page_content, doc.metadata)][:k]

    @property
    def last_search_used_fallback(self):
        return self._last_search_used_fallback

    def count(self):
        if self._count is not None:
            return self._count
        return len(self.docs)


@pytest.fixture
def service(tmp_path):
    """创建一个 TemperatureRetrievalService 实例（使用 tmp_path）。"""
    svc = TemperatureRetrievalService.__new__(TemperatureRetrievalService)
    svc.db_dir = str(tmp_path)  # 存在的目录，避免 DB_MISSING
    svc.collection_name = "temperature_data"
    svc.logical_collection = "temperature_data"
    svc.db = None
    return svc


# ── DB_MISSING ──────────────────────────────────────────

def test_temperature_db_missing():
    """数据库目录不存在 → DB_MISSING。"""
    svc = TemperatureRetrievalService(
        db_dir="/nonexistent_path_xyz",
        resolve_from_pointer=False,
    )
    resp = svc.search_temperature_requirements("测试仪器", k=3)
    assert isinstance(resp, RetrievalResponse)
    assert resp.diagnostic.code == DiagnosticCode.DB_MISSING
    assert not resp.ok


# ── EMPTY_COLLECTION ────────────────────────────────────

def test_temperature_empty_collection(service):
    """集合存在但为空 → EMPTY_COLLECTION。"""
    service.db = _FakeDb(docs=[], count=0)
    resp = service.search_temperature_requirements("测试仪器", k=3)
    assert isinstance(resp, RetrievalResponse)
    assert resp.diagnostic.code == DiagnosticCode.EMPTY_COLLECTION


# ── 正常检索 → OK ──────────────────────────────────────

def test_temperature_ok(service):
    """正常检索到有温度要求的数据 → OK。"""
    docs = [
        Document(page_content="温度要求 23±5", metadata={
            "仪器名称": "测试仪器",
            "FILE_CODE": "JJG 1234-2020",
            "温度要求": "23±5℃",
            "相对湿度要求": "≤60%",
            "最大温度变化范围": "±1℃",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5)
    resp = service.search_temperature_requirements("测试仪器", criterion="JJG 1234-2020", k=3)
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert len(list(resp)) == 1


# ── LOW_SIMILARITY ──────────────────────────────────────

def test_temperature_low_similarity(service):
    """检索无结果 → LOW_SIMILARITY。"""
    service.db = _FakeDb(docs=[], count=5)
    resp = service.search_temperature_requirements("未知仪器", k=3)
    assert resp.diagnostic.code == DiagnosticCode.LOW_SIMILARITY


# ── METADATA_INCOMPLETE ─────────────────────────────────

def test_temperature_metadata_incomplete(service):
    """检索到文档但关键温度字段全部缺失 → METADATA_INCOMPLETE。"""
    docs = [
        Document(page_content="some text", metadata={
            "仪器名称": "测试仪器",
            "FILE_CODE": "JJG 1234-2020",
            "温度要求": "",
            "相对湿度要求": "  ",
            "最大温度变化范围": None,
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5)
    resp = service.search_temperature_requirements("测试仪器", k=3)
    assert resp.diagnostic.code == DiagnosticCode.METADATA_INCOMPLETE


# ── UNEXPECTED_ERROR ────────────────────────────────────

def test_temperature_unexpected_error(service):
    """检索时抛出异常 → UNEXPECTED_ERROR。"""
    service.db = _FakeDb(docs=[], count=5, search_error=RuntimeError("Chroma 连接失败"))
    resp = service.search_temperature_requirements("测试仪器", k=3)
    assert resp.diagnostic.code == DiagnosticCode.UNEXPECTED_ERROR


# ── basis_code 精确过滤优先（规范 4.4） ─────────────────

def test_temperature_basis_code_exact_filter(service):
    """提供 basis_code → 按规范号读取元数据，命中则无需向量检索。"""
    filtered = [
        Document(page_content="JJG 1234-2020 温度要求", metadata={
            "仪器名称": "测试仪器A",
            "FILE_CODE": "JJG 1234-2020",
            "温度要求": "23±5℃",
            "相对湿度要求": "≤60%",
            "最大温度变化范围": "±1℃",
        }),
    ]
    fallback_docs = [
        Document(page_content="其他仪器温度", metadata={
            "仪器名称": "测试仪器B",
            "FILE_CODE": "JJG 5678-2020",
            "温度要求": "20±5℃",
        }),
    ]
    fake_db = _FakeDb(docs=fallback_docs, count=5, filter_result=filtered)
    service.db = fake_db

    resp = service.search_temperature_requirements(
        "测试仪器", criterion="JJG 1234-2020", k=3, basis_code="JJG 1234-2020",
    )
    # 应返回精确过滤结果
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert fake_db.last_filter_condition is None


def test_temperature_missing_basis_does_not_use_unrelated_vector_hits(service):
    """集合中没有同依据记录时，不把相似仪器当成可用要求。"""
    filtered = []
    fallback_docs = [
        Document(page_content="温度要求 20±5", metadata={
            "仪器名称": "测试仪器B",
            "FILE_CODE": "JJG 5678-2020",
            "温度要求": "20±5℃",
            "相对湿度要求": "≤70%",
            "最大温度变化范围": "±2℃",
        }),
    ]
    fake_db = _FakeDb(docs=fallback_docs, count=5, filter_result=filtered)
    service.db = fake_db

    resp = service.search_temperature_requirements(
        "测试仪器B", criterion="JJG 5678-2020", k=3, basis_code="JJG 9999-2020",
    )
    assert resp.diagnostic.code == DiagnosticCode.NO_SAME_BASIS
    assert not resp.hits


# ── 工厂函数 ────────────────────────────────────────────

def test_create_temperature_retrieval_service():
    """create_temperature_retrieval_service 返回有效实例。"""
    from langchain_app.retrieval.temperature import create_temperature_retrieval_service

    class MockConfig:
        temperature_db_dir = "/mock/path"
        embed_model_path = "mock-model"

    svc = create_temperature_retrieval_service(MockConfig())
    assert isinstance(svc, TemperatureRetrievalService)
    assert svc.db_dir == "/mock/path"


# ── EMBEDDING_UNAVAILABLE ─────────────────────────────

def test_temperature_embedding_unavailable(service):
    """向量搜索降级为词法匹配时 → EMBEDDING_UNAVAILABLE + fallback_used=True。"""
    docs = [
        Document(page_content="温度要求 23±5", metadata={
            "仪器名称": "测试仪器",
            "FILE_CODE": "JJG 1234-2020",
            "温度要求": "23±5℃",
            "相对湿度要求": "≤60%",
            "最大温度变化范围": "±1℃",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5, last_search_used_fallback=True)
    resp = service.search_temperature_requirements("测试仪器", k=3)
    assert resp.diagnostic.code == DiagnosticCode.EMBEDDING_UNAVAILABLE
    assert resp.diagnostic.fallback_used is True
    assert len(list(resp)) == 1


def test_temperature_exact_metadata_lookup_needs_no_embedding(service):
    """精确读取元数据不依赖向量模型，不应误报为降级或系统异常。"""
    filtered = [
        Document(page_content="JJG 1234-2020 温度要求", metadata={
            "仪器名称": "测试仪器A",
            "FILE_CODE": "JJG 1234-2020",
            "温度要求": "23±5℃",
            "相对湿度要求": "≤60%",
            "最大温度变化范围": "±1℃",
        }),
    ]
    fake_db = _FakeDb(docs=[], count=5, filter_result=filtered,
                       last_search_used_fallback=True)
    service.db = fake_db

    resp = service.search_temperature_requirements(
        "测试仪器", criterion="JJG 1234-2020", k=3, basis_code="JJG 1234-2020",
    )
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert resp.diagnostic.fallback_used is False


def test_temperature_legacy_columns_are_not_incomplete(service):
    service.db = _FakeDb(docs=[Document(page_content="光功率计", metadata={
        "依据": "JJG965-2013通信用光功率计检定规程",
        "温度": "18℃～28℃", "相对湿度": "≤75%",
        "Unnamed: 6": "温度变化不超过±1℃",
    })])
    resp = service.search_temperature_requirements("光功率计", basis_code="JJG 965-2013")
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert len(resp) == 1


def test_temperature_exact_hit_with_missing_requirements_still_reviews(service):
    service.db = _FakeDb(docs=[Document(page_content="光功率计", metadata={
        "依据": "JJG965-2013", "温度": "/", "相对湿度": "nan",
    })])
    resp = service.search_temperature_requirements("光功率计", basis_code="JJG 965-2013")
    assert resp.diagnostic.code == DiagnosticCode.METADATA_INCOMPLETE
