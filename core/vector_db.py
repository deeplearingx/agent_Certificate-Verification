#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
向量数据库模块 - LangChain重构版
"""

from typing import List, Optional, Dict, Any
from pathlib import Path
from langchain_core.documents import Document
from langchain_chroma import Chroma
from langchain_community.embeddings import HuggingFaceEmbeddings


class VectorDatabase:
    """向量数据库管理类"""

    def __init__(
        self,
        collection_name: str = "default",
        persist_directory: Optional[str] = None,
        embedding_model: str = "BAAI/bge-m3"
    ):
        """初始化向量数据库"""
        self.collection_name = collection_name
        self.persist_directory = persist_directory

        # 初始化嵌入模型
        self.embedding_model = HuggingFaceEmbeddings(
            model_name=embedding_model,
            cache_folder="./models"
        )

        # 初始化向量存储
        self.vector_store = Chroma(
            collection_name=collection_name,
            embedding_function=self.embedding_model,
            persist_directory=persist_directory
        )

    def add_documents(
        self,
        texts: List[str],
        metadatas: Optional[List[Dict[str, Any]]] = None
    ) -> List[str]:
        """添加文档到向量数据库"""
        documents = []
        for i, text in enumerate(texts):
            metadata = metadatas[i] if metadatas and i < len(metadatas) else {}
            documents.append(Document(page_content=text, metadata=metadata))

        return self.vector_store.add_documents(documents)

    def add_document(
        self,
        text: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """添加单个文档"""
        doc = Document(page_content=text, metadata=metadata or {})
        ids = self.vector_store.add_documents([doc])
        return ids[0] if ids else ""

    def similarity_search(
        self,
        query: str,
        k: int = 5,
        filter_condition: Optional[Dict[str, Any]] = None
    ) -> List[Document]:
        """相似度搜索"""
        return self.vector_store.similarity_search(
            query,
            k=k,
            filter=filter_condition
        )

    def similarity_search_with_score(
        self,
        query: str,
        k: int = 5
    ) -> List[tuple[Document, float]]:
        """带分数的相似度搜索"""
        return self.vector_store.similarity_search_with_score(query, k=k)

    def delete_documents(self, ids: List[str]) -> None:
        """删除文档"""
        self.vector_store.delete(ids=ids)

    def get_collection_info(self) -> Dict[str, Any]:
        """获取集合信息"""
        collection = self.vector_store._collection
        return {
            "name": collection.name,
            "count": collection.count(),
            "persist_directory": self.persist_directory
        }

    def clear(self) -> None:
        """清空数据库"""
        from langchain.vectorstores.base import VectorStoreRetriever
        collection = self.vector_store._collection
        collection.delete()


def load_vector_db(
    persist_directory: str,
    collection_name: str = "default",
    embedding_model: str = "BAAI/bge-m3"
) -> VectorDatabase:
    """加载现有的向量数据库"""
    return VectorDatabase(
        collection_name=collection_name,
        persist_directory=persist_directory,
        embedding_model=embedding_model
    )
