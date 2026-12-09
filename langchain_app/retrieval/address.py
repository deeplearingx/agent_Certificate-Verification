#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
校准地点数据库检索服务
"""

from pathlib import Path
import re
from typing import List, Dict, Any, Optional
from langchain_core.documents import Document
from langchain_app.core import VectorDatabase
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalResponse,
    response_from_documents,
)


class AddressRetrievalService:
    """校准地点数据库检索服务"""

    def __init__(
        self,
        db_dir: str,
        collection_name: str = "calibration_address",
        embedding_model: str = "BAAI/bge-m3",
        resolve_from_pointer: bool = True,
        embedding_function=None,
    ):
        """
        初始化地址检索服务

        Args:
            db_dir: 数据库目录路径
            collection_name: 逻辑集合名称（当 resolve_from_pointer=True 时，
                             实际集合名由 _active_pointer.json 决定）。
            embedding_model: 嵌入模型名称
            resolve_from_pointer: 是否从 _active_pointer.json 解析实际集合名。
        """
        if resolve_from_pointer:
            from langchain_app.retrieval.sync.version_manager import resolve_active_collection
            actual_collection = resolve_active_collection(db_dir, f"{collection_name}_a")
        else:
            actual_collection = collection_name
        self.db = VectorDatabase(
            collection_name=actual_collection,
            persist_directory=db_dir,
            embedding_model=embedding_model,
            embedding_function=embedding_function,
        )
        self.db_dir = db_dir
        self.collection_name = actual_collection
        self.logical_collection = collection_name

    def search_addresses(
        self,
        address_text: str,
        k: int = 5,
    ) -> RetrievalResponse:
        """
        搜索校准地点

        策略（按文档规范 4.6 节）：
          1. 优先精确/包含匹配：用地址文本做 $contains 过滤
          2. 若精确/包含匹配有结果，直接返回（精确匹配优先原则）
          3. 若无可，回退到向量检索

        Args:
            address_text: 地址文本
            k: 返回结果数量

        Returns:
            RetrievalResponse: 检索结果（含诊断码）
        """
        query = str(address_text)

        # 0. 检查数据库目录是否存在
        db_path = Path(self.db_dir)
        if not db_path.exists():
            return RetrievalResponse(
                query=query, hits=[],
                diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                      message=f"vector_db path missing: {self.db_dir}"),
                db_dir=self.db_dir, collection=self.collection_name, topk=k,
            )

        # 1. 优先精确/包含匹配（规范 4.6）
        try:
            # 尝试 $contains 过滤：校准地址字段包含查询文本
            contains_docs = self.db.similarity_search(
                query, k,
                filter_condition={"校准地址": {"$contains": query}},
            )
            if not contains_docs:
                # 反向尝试：查询文本包含校准地址中的关键词
                # 取地址文本的片段（如楼栋/园区名等）
                for segment in re.split(r"[，,、\s]+", query):
                    if len(segment) >= 2:
                        seg_docs = self.db.similarity_search(
                            segment, k=3,
                            filter_condition={"校准地址": {"$contains": segment}},
                        )
                        if seg_docs:
                            contains_docs = seg_docs
                            break
            if contains_docs:
                # 检查关键字段是否全部缺失
                _key_addr_fields = ("校准地址", "专业室")
                all_incomplete = all(
                    not any(str(d.metadata.get(f, "") or "").strip() for f in _key_addr_fields)
                    for d in contains_docs
                )
                # 规范 §4.3: 向量搜索不可用时，词法降级应标记 REVIEW/EMBEDDING_UNAVAILABLE
                if self.db.last_search_used_fallback:
                    diagnostic = Diagnostic(
                        code=DiagnosticCode.EMBEDDING_UNAVAILABLE if not all_incomplete else DiagnosticCode.METADATA_INCOMPLETE,
                        message="向量模型不可用，精确/包含匹配降级为词法匹配"
                                if not all_incomplete
                                else "地址知识条目关键字段全部缺失（校准地址/专业室）",
                        fallback_used=True,
                    )
                else:
                    diagnostic = Diagnostic(
                        code=DiagnosticCode.METADATA_INCOMPLETE if all_incomplete else DiagnosticCode.OK,
                        message="地址知识条目关键字段全部缺失（校准地址/专业室）" if all_incomplete
                                else f"精确/包含匹配命中",
                    )
                return response_from_documents(
                    query, contains_docs,
                    db_dir=self.db_dir, collection=self.collection_name, topk=k,
                    diagnostic=diagnostic,
                )
        except Exception:
            pass  # 过滤失败则回退到常规向量检索

        # 2. 检查集合是否为空
        try:
            count = self.db.count()
            if count == 0:
                return RetrievalResponse(
                    query=query, hits=[],
                    diagnostic=Diagnostic(code=DiagnosticCode.EMPTY_COLLECTION,
                                          message=f"collection '{self.collection_name}' exists but is empty"),
                    db_dir=self.db_dir, collection=self.collection_name, topk=k,
                )
        except Exception:
            pass

        # 3. 向量检索（回退）
        try:
            docs = self.db.similarity_search(query, k)
            if docs:
                # 规范 §4.3: 向量搜索不可用时，词法降级应标记 REVIEW/EMBEDDING_UNAVAILABLE
                if self.db.last_search_used_fallback:
                    diagnostic = Diagnostic(
                        code=DiagnosticCode.EMBEDDING_UNAVAILABLE,
                        message="向量模型不可用，已降级为词法匹配",
                        fallback_used=True,
                    )
                else:
                    diagnostic = Diagnostic(code=DiagnosticCode.OK)
                # 检查关键字段是否全部缺失
                _key_addr_fields = ("校准地址", "专业室")
                all_incomplete = all(
                    not any(str(doc.metadata.get(f, "") or "").strip() for f in _key_addr_fields)
                    for doc in docs
                )
                if all_incomplete:
                    diagnostic = Diagnostic(
                        code=DiagnosticCode.METADATA_INCOMPLETE,
                        message="地址知识条目关键字段全部缺失（校准地址/专业室）",
                    )
            else:
                diagnostic = Diagnostic(code=DiagnosticCode.LOW_SIMILARITY,
                                        message="未匹配到校准地点记录")
        except Exception as e:
            docs = []
            diagnostic = Diagnostic(code=DiagnosticCode.UNEXPECTED_ERROR,
                                    message=str(e))

        return response_from_documents(
            query, docs,
            db_dir=self.db_dir,
            collection=self.collection_name,
            topk=k,
            diagnostic=diagnostic,
        )

    def search_with_score(
        self,
        query: str,
        k: int = 5
    ) -> List[tuple[Document, float]]:
        """
        搜索并返回分数

        Args:
            query: 查询文本
            k: 返回结果数量

        Returns:
            List[tuple[Document, float]]: 检索结果和相似度分数
        """
        return self.db.similarity_search_with_score(query, k)

    def get_collection_info(self) -> Dict[str, Any]:
        """获取集合信息"""
        return self.db.get_collection_info()


# ==================== 工厂函数 ====================

def create_address_retrieval_service(config, embedding_function=None) -> AddressRetrievalService:
    """
    根据配置创建地址检索服务

    Args:
        config: 应用配置

    Returns:
        AddressRetrievalService: 地址检索服务实例
    """
    return AddressRetrievalService(
        db_dir=config.address_db_dir,
        collection_name=config.address_collection,
        embedding_model=config.embed_model_path,
        embedding_function=embedding_function,
    )


# ==================== 业务方法 ====================

def search_address_by_text(
    address_text: str,
    config,
    k: int = 5
) -> RetrievalResponse:
    """
    根据地址文本搜索校准地点

    Args:
        address_text: 地址文本
        config: 应用配置
        k: 返回结果数量

    Returns:
        RetrievalResponse: 检索结果（含诊断码）
    """
    service = create_address_retrieval_service(config)
    return service.search_addresses(address_text, k)
