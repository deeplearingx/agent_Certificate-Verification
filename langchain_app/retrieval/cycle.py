#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
校准周期数据库检索服务
"""

from pathlib import Path
from typing import List, Dict, Any, Optional
from langchain_core.documents import Document
from langchain_app.core import VectorDatabase
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalResponse,
    response_from_documents,
)


class CycleRetrievalService:
    """校准周期数据库检索服务"""

    def __init__(
        self,
        general_db_dir: str,
        huawei_db_dir: str,
        embedding_model: str = "BAAI/bge-m3",
        resolve_from_pointer: bool = True,
    ):
        """
        初始化校准周期检索服务

        Args:
            general_db_dir: 通用周期数据库目录
            huawei_db_dir: 华为特定周期数据库目录
            embedding_model: 嵌入模型名称
            resolve_from_pointer: 是否从 _active_pointer.json 解析实际集合名。
        """
        if resolve_from_pointer:
            from langchain_app.retrieval.sync.version_manager import resolve_active_collection
            actual_general = resolve_active_collection(general_db_dir, "general_cycle_data_a")
            actual_huawei = resolve_active_collection(huawei_db_dir, "huawei_cycle_data_a")
        else:
            actual_general = "general_cycle_data"
            actual_huawei = "huawei_cycle_data"

        self.general_logical = "general_cycle_data"
        self.huawei_logical = "huawei_cycle_data"
        self.general_collection_name = actual_general
        self.huawei_collection_name = actual_huawei
        self.general_db = VectorDatabase(
            collection_name=actual_general,
            persist_directory=general_db_dir,
            embedding_model=embedding_model
        )

        self.huawei_db = VectorDatabase(
            collection_name=actual_huawei,
            persist_directory=huawei_db_dir,
            embedding_model=embedding_model
        )

        self.general_db_dir = general_db_dir
        self.huawei_db_dir = huawei_db_dir

    def search_general_cycle(
        self,
        instrument_name: str,
        k: int = 5
    ) -> RetrievalResponse:
        """
        搜索通用校准周期

        Args:
            instrument_name: 仪器名称
            k: 返回结果数量

        Returns:
            RetrievalResponse: 检索结果（含诊断码）
        """
        query = str(instrument_name)

        # 1. 检查数据库目录是否存在
        db_path = Path(self.general_db_dir)
        if not db_path.exists():
            return RetrievalResponse(
                query=query, hits=[],
                diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                      message=f"general cycle vector_db path missing: {self.general_db_dir}"),
                db_dir=self.general_db_dir, collection=self.general_collection_name, topk=k,
            )

        # 2. 检查集合是否为空
        try:
            count = self.general_db.count()
            if count == 0:
                return RetrievalResponse(
                    query=query, hits=[],
                    diagnostic=Diagnostic(code=DiagnosticCode.EMPTY_COLLECTION,
                                          message=f"general cycle collection '{self.general_collection_name}' exists but is empty"),
                    db_dir=self.general_db_dir, collection=self.general_collection_name, topk=k,
                )
        except Exception:
            pass

        try:
            docs = self.general_db.similarity_search(query, k)
        except Exception as exc:
            docs = self._search_with_fallback(
                self.general_db_dir,
                ["general_cycle_data", "general_cycle"],
                query, k,
            )
            if docs:
                return response_from_documents(
                    query, docs,
                    db_dir=self.general_db_dir,
                    collection=self.general_collection_name,
                    topk=k,
                    diagnostic=Diagnostic(
                        code=DiagnosticCode.OK,
                        message=f"向量搜索异常，已降级为词法匹配: {exc}",
                        fallback_used=True,
                    ),
                )
            return response_from_documents(
                query, [],
                db_dir=self.general_db_dir,
                collection=self.general_collection_name,
                topk=k,
                diagnostic=Diagnostic(
                    code=DiagnosticCode.UNEXPECTED_ERROR,
                    message=f"向量搜索和词法降级均失败: {exc}",
                ),
            )

        if docs:
            # 规范 §4.3: 向量搜索不可用时，词法降级应标记 REVIEW/EMBEDDING_UNAVAILABLE
            if self.general_db.last_search_used_fallback:
                diagnostic = Diagnostic(
                    code=DiagnosticCode.EMBEDDING_UNAVAILABLE,
                    message="向量模型不可用，已降级为词法匹配",
                    fallback_used=True,
                )
            else:
                diagnostic = Diagnostic(code=DiagnosticCode.OK)
        else:
            diagnostic = Diagnostic(code=DiagnosticCode.LOW_SIMILARITY,
                                    message="未匹配到通用周期记录")

        return response_from_documents(
            query, docs,
            db_dir=self.general_db_dir,
            collection=self.general_collection_name,
            topk=k,
            diagnostic=diagnostic,
        )

    def search_huawei_cycle(
        self,
        instrument_name: str,
        k: int = 5
    ) -> RetrievalResponse:
        """
        搜索华为特定校准周期

        Args:
            instrument_name: 仪器名称
            k: 返回结果数量

        Returns:
            RetrievalResponse: 检索结果（含诊断码）
        """
        query = str(instrument_name)

        # 1. 检查数据库目录是否存在
        db_path = Path(self.huawei_db_dir)
        if not db_path.exists():
            return RetrievalResponse(
                query=query, hits=[],
                diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                      message=f"huawei cycle vector_db path missing: {self.huawei_db_dir}"),
                db_dir=self.huawei_db_dir, collection=self.huawei_collection_name, topk=k,
            )

        # 2. 检查集合是否为空
        try:
            count = self.huawei_db.count()
            if count == 0:
                return RetrievalResponse(
                    query=query, hits=[],
                    diagnostic=Diagnostic(code=DiagnosticCode.EMPTY_COLLECTION,
                                          message=f"huawei cycle collection '{self.huawei_collection_name}' exists but is empty"),
                    db_dir=self.huawei_db_dir, collection=self.huawei_collection_name, topk=k,
                )
        except Exception:
            pass

        try:
            docs = self.huawei_db.similarity_search(query, k)
        except Exception as exc:
            docs = self._search_with_fallback(
                self.huawei_db_dir,
                ["huawei_cycle_data", "huawei_cycle"],
                query, k,
            )
            if docs:
                return response_from_documents(
                    query, docs,
                    db_dir=self.huawei_db_dir,
                    collection=self.huawei_collection_name,
                    topk=k,
                    diagnostic=Diagnostic(
                        code=DiagnosticCode.OK,
                        message=f"向量搜索异常，已降级为词法匹配: {exc}",
                        fallback_used=True,
                    ),
                )
            return response_from_documents(
                query, [],
                db_dir=self.huawei_db_dir,
                collection=self.huawei_collection_name,
                topk=k,
                diagnostic=Diagnostic(
                    code=DiagnosticCode.UNEXPECTED_ERROR,
                    message=f"向量搜索和词法降级均失败: {exc}",
                ),
            )

        if docs:
            # 规范 §4.3: 向量搜索不可用时，词法降级应标记 REVIEW/EMBEDDING_UNAVAILABLE
            if self.huawei_db.last_search_used_fallback:
                diagnostic = Diagnostic(
                    code=DiagnosticCode.EMBEDDING_UNAVAILABLE,
                    message="向量模型不可用，已降级为词法匹配",
                    fallback_used=True,
                )
            else:
                diagnostic = Diagnostic(code=DiagnosticCode.OK)
        else:
            diagnostic = Diagnostic(code=DiagnosticCode.LOW_SIMILARITY,
                                    message="未匹配到华为周期记录")

        return response_from_documents(
            query, docs,
            db_dir=self.huawei_db_dir,
            collection=self.huawei_collection_name,
            topk=k,
            diagnostic=diagnostic,
        )

    def search_cycle_requirements(
        self,
        instrument_name: str,
        is_huawei: bool = False,
        k: int = 5
    ) -> RetrievalResponse:
        """
        通用搜索接口

        Args:
            instrument_name: 仪器名称
            is_huawei: 是否华为特定周期
            k: 返回结果数量

        Returns:
            RetrievalResponse: 检索结果（含诊断码）
        """
        if is_huawei:
            return self.search_huawei_cycle(instrument_name, k)
        else:
            return self.search_general_cycle(instrument_name, k)

    def search_with_score(
        self,
        instrument_name: str,
        is_huawei: bool = False,
        k: int = 5
    ) -> List[tuple[Document, float]]:
        """
        搜索并返回分数

        Args:
            instrument_name: 仪器名称
            is_huawei: 是否华为特定周期
            k: 返回结果数量

        Returns:
            List[tuple[Document, float]]: 检索结果和相似度分数
        """
        db = self.huawei_db if is_huawei else self.general_db
        return db.similarity_search_with_score(instrument_name, k)

    def get_collection_info(self) -> Dict[str, Any]:
        """获取集合信息"""
        return {
            "general": self.general_db.get_collection_info(),
            "huawei": self.huawei_db.get_collection_info()
        }

    def _search_with_fallback(self, db_dir: str, collection_names: List[str], query: str, k: int) -> List[Document]:
        """Fallback to whichever collection name exists in the persisted DB."""
        import chromadb
        from chromadb.config import Settings

        client = chromadb.PersistentClient(path=db_dir, settings=Settings(anonymized_telemetry=False))
        for collection_name in collection_names:
            try:
                collection = client.get_collection(collection_name)
            except Exception:
                continue

            try:
                data = collection.get(limit=k, offset=0, include=["documents", "metadatas"])
            except Exception:
                continue

            documents = data.get("documents") or []
            metadatas = data.get("metadatas") or []
            if not documents:
                continue

            scored = []
            for doc_text, metadata in zip(documents, metadatas):
                text = f"{doc_text or ''} {metadata or {}}"
                score = 1.0 if query and query in text else 0.5
                scored.append((Document(page_content=doc_text or "", metadata=metadata or {}), score))
            scored.sort(key=lambda item: item[1], reverse=True)
            return [doc for doc, _ in scored[:k]]

        return []


# ==================== 工厂函数 ====================

def create_cycle_retrieval_service(config) -> CycleRetrievalService:
    """
    根据配置创建校准周期检索服务

    Args:
        config: 应用配置

    Returns:
        CycleRetrievalService: 校准周期检索服务实例
    """
    return CycleRetrievalService(
        general_db_dir=config.general_cycle_db_dir,
        huawei_db_dir=config.huawei_cycle_db_dir,
        embedding_model=config.embed_model_path
    )


# ==================== 业务方法 ====================

def search_cycle_by_instrument(
    instrument_name: str,
    is_huawei: bool,
    config,
    k: int = 5
) -> RetrievalResponse:
    """
    根据仪器名称和类型搜索校准周期

    Args:
        instrument_name: 仪器名称
        is_huawei: 是否华为特定周期
        config: 应用配置
        k: 返回结果数量

    Returns:
        RetrievalResponse: 检索结果（含诊断码）
    """
    service = create_cycle_retrieval_service(config)
    return service.search_cycle_requirements(instrument_name, is_huawei, k)
