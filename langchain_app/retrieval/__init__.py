"""
LangChain 检索服务包初始化

提供统一的检索服务接口，支持各种业务场景的向量数据库查询
采用惰性导入避免在包初始化时触发全部依赖链。
"""

from __future__ import annotations

from typing import Any


def __getattr__(name: str) -> Any:
    if name in {
        "CnasRetrievalService",
        "create_cnas_retrieval_service",
        "search_calibration_by_criterion",
    }:
        from .cnas import (
            CnasRetrievalService,
            create_cnas_retrieval_service,
            search_calibration_by_criterion,
        )
        _locals = {
            "CnasRetrievalService": CnasRetrievalService,
            "create_cnas_retrieval_service": create_cnas_retrieval_service,
            "search_calibration_by_criterion": search_calibration_by_criterion,
        }
        return _locals[name]

    if name in {
        "TemperatureRetrievalService",
        "create_temperature_retrieval_service",
        "search_temperature_by_instrument",
    }:
        from .temperature import (
            TemperatureRetrievalService,
            create_temperature_retrieval_service,
            search_temperature_by_instrument,
        )
        _locals = {
            "TemperatureRetrievalService": TemperatureRetrievalService,
            "create_temperature_retrieval_service": create_temperature_retrieval_service,
            "search_temperature_by_instrument": search_temperature_by_instrument,
        }
        return _locals[name]

    if name in {
        "AddressRetrievalService",
        "create_address_retrieval_service",
        "search_address_by_text",
    }:
        from .address import (
            AddressRetrievalService,
            create_address_retrieval_service,
            search_address_by_text,
        )
        _locals = {
            "AddressRetrievalService": AddressRetrievalService,
            "create_address_retrieval_service": create_address_retrieval_service,
            "search_address_by_text": search_address_by_text,
        }
        return _locals[name]

    if name in {
        "CycleRetrievalService",
        "create_cycle_retrieval_service",
        "search_cycle_by_instrument",
    }:
        from .cycle import (
            CycleRetrievalService,
            create_cycle_retrieval_service,
            search_cycle_by_instrument,
        )
        _locals = {
            "CycleRetrievalService": CycleRetrievalService,
            "create_cycle_retrieval_service": create_cycle_retrieval_service,
            "search_cycle_by_instrument": search_cycle_by_instrument,
        }
        return _locals[name]

    if name in {
        "Diagnostic",
        "DiagnosticCode",
        "RetrievalHit",
        "RetrievalResponse",
        "hit_from_langchain_document",
        "hit_from_legacy_dict",
        "response_from_documents",
        "response_from_legacy_dicts",
    }:
        from .types import (
            Diagnostic,
            DiagnosticCode,
            RetrievalHit,
            RetrievalResponse,
            hit_from_langchain_document,
            hit_from_legacy_dict,
            response_from_documents,
            response_from_legacy_dicts,
        )
        _locals = {
            "Diagnostic": Diagnostic,
            "DiagnosticCode": DiagnosticCode,
            "RetrievalHit": RetrievalHit,
            "RetrievalResponse": RetrievalResponse,
            "hit_from_langchain_document": hit_from_langchain_document,
            "hit_from_legacy_dict": hit_from_legacy_dict,
            "response_from_documents": response_from_documents,
            "response_from_legacy_dicts": response_from_legacy_dicts,
        }
        return _locals[name]

    raise AttributeError(f"module 'langchain_app.retrieval' has no attribute '{name}'")


__all__ = [
    "CnasRetrievalService",
    "create_cnas_retrieval_service",
    "search_calibration_by_criterion",
    "TemperatureRetrievalService",
    "create_temperature_retrieval_service",
    "search_temperature_by_instrument",
    "AddressRetrievalService",
    "create_address_retrieval_service",
    "search_address_by_text",
    "CycleRetrievalService",
    "create_cycle_retrieval_service",
    "search_cycle_by_instrument",
    "Diagnostic",
    "DiagnosticCode",
    "RetrievalHit",
    "RetrievalResponse",
    "hit_from_langchain_document",
    "hit_from_legacy_dict",
    "response_from_documents",
    "response_from_legacy_dicts",
]
