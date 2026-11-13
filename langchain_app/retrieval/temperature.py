#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
温度条件数据库检索服务
"""

from pathlib import Path
from typing import List, Dict, Any, Optional
from langchain_core.documents import Document
from langchain_app.core import VectorDatabase
from langchain_app.checks.basic_reference_match import basis_matches
from langchain_app.retrieval.reference_metadata import normalize_reference_metadata
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalResponse,
    response_from_documents,
)


class TemperatureRetrievalService:
    """温度条件数据库检索服务"""

    def __init__(
        self,
        db_dir: str,
        collection_name: str = "temperature_data",
        embedding_model: str = "BAAI/bge-m3",
        resolve_from_pointer: bool = True,
    ):
        """
        初始化温度检索服务

        Args:
            db_dir: 数据库目录路径。
            collection_name: 逻辑集合名称（当 resolve_from_pointer=True 时，
                             实际集合名由 _active_pointer.json 决定）。
            embedding_model: 嵌入模型名称。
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
            embedding_model=embedding_model
        )
        self.db_dir = db_dir
        self.collection_name = actual_collection
        self.logical_collection = collection_name

    def search_temperature_requirements(
        self,
        instrument_name: str,
        criterion: Optional[str] = None,
        k: int = 5,
        basis_code: Optional[str] = None,
    ) -> RetrievalResponse:
        """
        搜索温度条件要求

        策略（按文档规范 4.4 节）：
          1. 优先对完整集合中的依据字段做规范号匹配（兼容旧字段）
          2. 若精确过滤有结果，直接返回（依据号优先原则）
          3. 若无可，回退到仪器名称+依据的向量检索（仪器辅助召回）

        Args:
            instrument_name: 仪器名称
            criterion: 校准依据（可选）
            k: 返回结果数量
            basis_code: 规范依据号（如 "JJG 1234"），用于优先精确过滤

        Returns:
            RetrievalResponse: 检索结果（含诊断码）
        """
        query = instrument_name
        if criterion:
            query = f"{instrument_name} {criterion}"

        # 0. 检查数据库目录是否存在
        db_path = Path(self.db_dir)
        if not db_path.exists():
            return RetrievalResponse(
                query=query, hits=[],
                diagnostic=Diagnostic(code=DiagnosticCode.DB_MISSING,
                                      message=f"vector_db path missing: {self.db_dir}"),
                db_dir=self.db_dir, collection=self.collection_name, topk=k,
            )

        # 1. 直接读取依据字段，不依赖向量模型或不受支持的元数据 $contains。
        if basis_code:
            try:
                filter_docs = self.db.search_by_metadata(
                    lambda text, metadata: basis_matches(
                        basis_code, normalize_reference_metadata(metadata, text)["依据"],
                    ), k=k,
                )
                if filter_docs:
                    diagnostic = self._diagnose_documents(filter_docs)
                    if diagnostic.code == DiagnosticCode.OK:
                        diagnostic.message = f"依据号 '{basis_code}' 元数据精确匹配命中"
                    return response_from_documents(
                        query, filter_docs,
                        db_dir=self.db_dir, collection=self.collection_name, topk=k,
                        diagnostic=diagnostic,
                    )
                if self.db.count() != 0:
                    return response_from_documents(
                        query, [], db_dir=self.db_dir, collection=self.collection_name, topk=k,
                        diagnostic=Diagnostic(
                            code=DiagnosticCode.NO_SAME_BASIS,
                            message=f"当前温度知识库没有与依据号 '{basis_code}' 对应的记录",
                        ),
                    )
            except Exception:
                pass  # 读取失败仍尝试常规搜索，由后续路径报告故障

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
            pass  # count 不可用时继续执行后续搜索

        # 3. 仪器辅助召回（常规向量检索）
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
                # 检查关键元数据字段是否全部缺失（所有条目都没有温度/湿度/温差数据）
                if not self.db.last_search_used_fallback:
                    diagnostic = self._diagnose_documents(docs)
            else:
                diagnostic = Diagnostic(code=DiagnosticCode.LOW_SIMILARITY,
                                        message="未匹配到温度要求记录")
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

    @staticmethod
    def _diagnose_documents(docs: List[Document]) -> Diagnostic:
        fields = ("温度要求", "相对湿度要求", "最大温度变化范围")
        if all(not any(normalize_reference_metadata(doc.metadata, doc.page_content)[f]
                       for f in fields) for doc in docs):
            return Diagnostic(
                code=DiagnosticCode.METADATA_INCOMPLETE,
                message="温度知识条目关键字段全部缺失（温度要求/湿度要求/温差）",
            )
        return Diagnostic(code=DiagnosticCode.OK)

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

def create_temperature_retrieval_service(config) -> TemperatureRetrievalService:
    """
    根据配置创建温度检索服务

    Args:
        config: 应用配置

    Returns:
        TemperatureRetrievalService: 温度检索服务实例
    """
    return TemperatureRetrievalService(
        db_dir=config.temperature_db_dir,
        collection_name="temperature_data",
        embedding_model=config.embed_model_path
    )


# ==================== 业务方法 ====================

def search_temperature_by_instrument(
    instrument_name: str,
    criterion: Optional[str],
    config,
    k: int = 5
) -> RetrievalResponse:
    """
    根据仪器名称搜索温度条件

    Args:
        instrument_name: 仪器名称
        criterion: 校准依据
        config: 应用配置
        k: 返回结果数量

    Returns:
        RetrievalResponse: 检索结果（含诊断码）
    """
    service = create_temperature_retrieval_service(config)
    return service.search_temperature_requirements(instrument_name, criterion, k)
