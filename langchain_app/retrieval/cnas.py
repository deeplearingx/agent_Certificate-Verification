#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CNAS 校准数据库检索服务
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


class CnasRetrievalService:
    """CNAS 校准数据库检索服务"""

    def __init__(
        self,
        db_dir: str,
        collection_name: str = "calibration_data",
        embedding_model: str = "BAAI/bge-m3",
        embedding_function=None,
        resolve_from_pointer: bool = True,
    ):
        """
        初始化 CNAS 检索服务

        Args:
            db_dir: 数据库目录路径
            collection_name: 逻辑集合名称（当 resolve_from_pointer=True 时，
                             实际集合名由 _active_pointer.json 决定）。
            embedding_model: 嵌入模型名称
            embedding_function: 外部嵌入函数（可选）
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

    def search_calibration_data(
        self,
        query: str,
        k: int = 5,
        filter_condition: Optional[Dict[str, Any]] = None
    ) -> RetrievalResponse:
        """
        搜索校准数据

        Args:
            query: 查询文本
            k: 返回结果数量
            filter_condition: 过滤条件

        Returns:
            RetrievalResponse: 检索结果（含诊断码）
        """
        # 1. 检查数据库目录是否存在
        db_path = Path(self.db_dir)
        if not db_path.exists():
            return RetrievalResponse(
                query=query, hits=[],
                diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                      message=f"CNAS vector_db path missing: {self.db_dir}"),
                db_dir=self.db_dir, collection=self.collection_name, topk=k,
            )

        # 2. 检查集合是否为空
        try:
            count = self.db.count()
            if count == 0:
                return RetrievalResponse(
                    query=query, hits=[],
                    diagnostic=Diagnostic(code=DiagnosticCode.EMPTY_COLLECTION,
                                          message=f"CNAS collection '{self.collection_name}' exists but is empty"),
                    db_dir=self.db_dir, collection=self.collection_name, topk=k,
                )
        except Exception:
            pass

        # 3. 执行相似度搜索
        try:
            docs = self.db.similarity_search(query, k, filter_condition)
            if docs:
                if self.db.last_search_used_fallback:
                    diagnostic = Diagnostic(
                        code=DiagnosticCode.EMBEDDING_UNAVAILABLE,
                        message="向量模型不可用，已降级为词法匹配",
                        fallback_used=True,
                    )
                else:
                    diagnostic = Diagnostic(code=DiagnosticCode.OK)
            else:
                # 检查是否因 filter_condition 过滤导致无结果（而非底层无数据）
                if filter_condition:
                    diagnostic = Diagnostic(code=DiagnosticCode.NO_SAME_BASIS,
                                            message=f"CNAS 未匹配到同一依据'{filter_condition}'的校准记录")
                else:
                    diagnostic = Diagnostic(code=DiagnosticCode.LOW_SIMILARITY,
                                            message="未匹配到校准数据记录")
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

    def search_calibration_by_criterion(
        self,
        query: str,
        k: int = 5,
        filter_condition: Optional[Dict[str, Any]] = None
    ) -> RetrievalResponse:
        """兼容旧接口名。"""
        return self.search_calibration_data(query, k, filter_condition)


# ==================== 工厂函数 ====================

def create_cnas_retrieval_service(config, embedding_function=None) -> CnasRetrievalService:
    """
    根据配置创建 CNAS 检索服务

    Args:
        config: 应用配置

    Returns:
        CnasRetrievalService: CNAS 检索服务实例
    """
    return CnasRetrievalService(
        db_dir=config.cnas_db_dir,
        collection_name=config.cnas_collection,
        embedding_model=config.embed_model_path,
        embedding_function=embedding_function,
        resolve_from_pointer=True,
    )


# ==================== 业务方法 ====================

def _criterion_file_code(criterion: str) -> str:
    """Return the importer-compatible exact CNAS basis key.

    CNAS metadata stores specialist standards such as ``JJF(电子)0029`` as
    ``JJF电子0029``.  A plain vector query can return an unrelated top-1 record,
    so criterion scope checks must filter by this canonical key first.
    """
    match = re.search(
        r"\b(JJ[GF]|GJB)\s*(?:[（(]\s*([^（）)]+?)\s*[）)])?\s*(\d+)",
        str(criterion or ""),
        re.IGNORECASE,
    )
    if not match:
        return ""
    qualifier = re.sub(r"\s+", "", match.group(2) or "")
    return f"{match.group(1).upper()}{qualifier}{match.group(3)}"


def search_calibration_by_criterion(
    criterion: str,
    config,
    k: int = 3,
    embedding_function=None,
) -> RetrievalResponse:
    """
    根据校准依据搜索校准数据

    Args:
        criterion: 校准依据
        config: 应用配置
        k: 返回结果数量

    Returns:
        RetrievalResponse: 检索结果（含诊断码）
    """
    service = create_cnas_retrieval_service(config, embedding_function=embedding_function)
    file_code = _criterion_file_code(criterion)
    filter_condition = {"file_code": file_code} if file_code else None
    return service.search_calibration_data(criterion, k, filter_condition)
