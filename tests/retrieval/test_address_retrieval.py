# -*- coding: utf-8 -*-
"""
地址检索服务独立测试 — AddressRetrievalService

覆盖:
  - 正常检索返回 OK
  - DB_MISSING（数据库目录不存在）
  - EMPTY_COLLECTION（集合存在但无数据）
  - LOW_SIMILARITY（无匹配记录）
  - METADATA_INCOMPLETE（关键字段全部缺失）
  - UNEXPECTED_ERROR（检索异常）
  - 精确/包含匹配优先于向量检索（规范 4.6）
  - 反向包含匹配（库地址含于输入地址）
"""

import pytest
from langchain_core.documents import Document

from langchain_app.retrieval.address import AddressRetrievalService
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

    @property
    def last_search_used_fallback(self):
        return self._last_search_used_fallback

    def count(self):
        if self._count is not None:
            return self._count
        return len(self.docs)


@pytest.fixture
def service(tmp_path):
    """创建一个 AddressRetrievalService 实例（使用 tmp_path）。"""
    svc = AddressRetrievalService.__new__(AddressRetrievalService)
    svc.db_dir = str(tmp_path)  # 存在的目录，避免 DB_MISSING
    svc.collection_name = "calibration_address"
    svc.logical_collection = "calibration_address"
    svc.db = None
    return svc


# ── DB_MISSING ──────────────────────────────────────────

def test_address_db_missing():
    """数据库目录不存在 → DB_MISSING。"""
    svc = AddressRetrievalService(
        db_dir="/nonexistent_path_xyz",
        resolve_from_pointer=False,
    )
    resp = svc.search_addresses("测试地址", k=3)
    assert isinstance(resp, RetrievalResponse)
    assert resp.diagnostic.code == DiagnosticCode.DB_MISSING
    assert not resp.ok


# ── EMPTY_COLLECTION ────────────────────────────────────

def test_address_empty_collection(service):
    """集合存在但为空 → EMPTY_COLLECTION。"""
    service.db = _FakeDb(docs=[], count=0)
    resp = service.search_addresses("测试地址", k=3)
    assert resp.diagnostic.code == DiagnosticCode.EMPTY_COLLECTION


# ── 正常检索 → OK ──────────────────────────────────────

def test_address_ok(service):
    """正常检索到有地址的数据 → OK。"""
    docs = [
        Document(page_content="深圳市南山区科技园", metadata={
            "校准地址": "深圳市南山区科技园计量楼",
            "专业室": "长度室",
            "序号": "1",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=10)
    resp = service.search_addresses("深圳市南山区", k=3)
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert len(list(resp)) == 1


# ── LOW_SIMILARITY ──────────────────────────────────────

def test_address_low_similarity(service):
    """检索无结果 → LOW_SIMILARITY。"""
    service.db = _FakeDb(docs=[], count=5)
    resp = service.search_addresses("未知地址", k=3)
    assert resp.diagnostic.code == DiagnosticCode.LOW_SIMILARITY


# ── METADATA_INCOMPLETE ─────────────────────────────────

def test_address_metadata_incomplete(service):
    """检索到文档但关键地址字段全部缺失 → METADATA_INCOMPLETE。"""
    docs = [
        Document(page_content="some text", metadata={
            "校准地址": "",
            "专业室": "  ",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5)
    resp = service.search_addresses("测试地址", k=3)
    assert resp.diagnostic.code == DiagnosticCode.METADATA_INCOMPLETE


# ── UNEXPECTED_ERROR ────────────────────────────────────

def test_address_unexpected_error(service):
    """检索时抛出异常 → UNEXPECTED_ERROR。"""
    service.db = _FakeDb(docs=[], count=5, search_error=RuntimeError("数据库异常"))
    resp = service.search_addresses("测试地址", k=3)
    assert resp.diagnostic.code == DiagnosticCode.UNEXPECTED_ERROR


# ── 精确/包含匹配优先（规范 4.6） ──────────────────────

def test_address_exact_contain_match_priority(service):
    """提供 filter_condition → $contains 精确过滤优先于向量检索。"""
    filtered = [
        Document(page_content="匹配地址", metadata={
            "校准地址": "深圳市南山区科技园计量楼",
            "专业室": "长度室",
        }),
    ]
    fallback = [
        Document(page_content="不匹配地址", metadata={
            "校准地址": "北京市朝阳区",
            "专业室": "力学室",
        }),
    ]
    fake_db = _FakeDb(docs=fallback, count=5, filter_result=filtered)
    service.db = fake_db

    resp = service.search_addresses("深圳市南山区", k=3)
    # 应返回精确过滤结果
    assert resp.diagnostic.code == DiagnosticCode.OK
    # 确认 last_filter_condition 被设置（$contains）
    assert fake_db.last_filter_condition is not None


def test_address_contain_match_fallback_to_vector(service):
    """精确/包含匹配无结果 → 回退到常规向量检索。"""
    fallback = [
        Document(page_content="北京朝阳", metadata={
            "校准地址": "北京市朝阳区计量院",
            "专业室": "长度室",
        }),
    ]
    fake_db = _FakeDb(docs=fallback, count=5, filter_result=[])
    service.db = fake_db

    resp = service.search_addresses("北京市朝阳区", k=3)
    # 回退到向量检索 → OK
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert len(list(resp)) == 1


# ── EMBEDDING_UNAVAILABLE ─────────────────────────────────


def test_address_embedding_unavailable_vector_fallback(service):
    """向量搜索降级为词法匹配时 → EMBEDDING_UNAVAILABLE。"""
    docs = [
        Document(page_content="校准地址：北京市朝阳区，专业室：长度室", metadata={
            "校准地址": "北京市朝阳区",
            "专业室": "长度室",
        }),
    ]
    service.db = _FakeDb(docs=docs, count=5, last_search_used_fallback=True)
    resp = service.search_addresses("北京市朝阳区", k=3)
    assert resp.diagnostic.code == DiagnosticCode.EMBEDDING_UNAVAILABLE
    assert resp.diagnostic.fallback_used is True
    assert len(list(resp)) == 1


def test_address_exact_contain_embedding_unavailable(service):
    """精确/包含匹配阶段降级 → EMBEDDING_UNAVAILABLE。"""
    docs = [
        Document(page_content="校准地址：北京市朝阳区，专业室：长度室", metadata={
            "校准地址": "北京市朝阳区",
            "专业室": "长度室",
        }),
    ]
    fake_db = _FakeDb(docs=[], count=5, filter_result=docs,
                       last_search_used_fallback=True)
    service.db = fake_db

    resp = service.search_addresses("北京市", k=3)
    # 包含匹配命中，但向量降级 → EMBEDDING_UNAVAILABLE
    assert resp.diagnostic.code == DiagnosticCode.EMBEDDING_UNAVAILABLE
    assert resp.diagnostic.fallback_used is True


# ── 工厂函数 ────────────────────────────────────────────

def test_create_address_retrieval_service():
    """create_address_retrieval_service 返回有效实例。"""
    from langchain_app.retrieval.address import create_address_retrieval_service

    class MockConfig:
        address_db_dir = "/mock/path"
        address_collection = "mock_collection"
        embed_model_path = "mock-model"

    svc = create_address_retrieval_service(MockConfig())
    assert isinstance(svc, AddressRetrievalService)
    assert svc.db_dir == "/mock/path"
