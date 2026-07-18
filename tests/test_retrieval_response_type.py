# -*- coding: utf-8 -*-
"""
验证所有检索服务的公有方法返回 RetrievalResponse（而不是 List[Document]）。

覆盖:
  - TemperatureRetrievalService.search_temperature_requirements
  - AddressRetrievalService.search_addresses
  - CycleRetrievalService.search_general_cycle / search_huawei_cycle
  - CnasRetrievalService.search_calibration_data
"""

import pytest

from langchain_app.retrieval.types import RetrievalResponse
from langchain_app.retrieval import (
    TemperatureRetrievalService,
    AddressRetrievalService,
    CycleRetrievalService,
    CnasRetrievalService,
)


class TestRetrievalServicesReturnRetrievalResponse:
    """验证每个检索服务在数据库缺失时返回 RetrievalResponse 而非抛异常。"""

    def test_temperature_returns_retrieval_response(self):
        service = TemperatureRetrievalService(
            db_dir="/nonexistent_path",
            resolve_from_pointer=False,
        )
        result = service.search_temperature_requirements("测试仪器", k=3)
        assert isinstance(result, RetrievalResponse)
        assert not result.ok
        assert result.diagnostic.code.value == "DB_MISSING"

    def test_address_returns_retrieval_response(self):
        service = AddressRetrievalService(
            db_dir="/nonexistent_path",
            resolve_from_pointer=False,
        )
        result = service.search_addresses("测试地址", k=3)
        assert isinstance(result, RetrievalResponse)
        assert not result.ok
        assert result.diagnostic.code.value == "DB_MISSING"

    def test_cycle_general_returns_retrieval_response(self):
        service = CycleRetrievalService(
            general_db_dir="/nonexistent_general",
            huawei_db_dir="/nonexistent_huawei",
            resolve_from_pointer=False,
        )
        result = service.search_general_cycle("测试仪器", k=3)
        assert isinstance(result, RetrievalResponse)
        assert not result.ok
        assert result.diagnostic.code.value == "DB_MISSING"

    def test_cycle_huawei_returns_retrieval_response(self):
        service = CycleRetrievalService(
            general_db_dir="/nonexistent_general",
            huawei_db_dir="/nonexistent_huawei",
            resolve_from_pointer=False,
        )
        result = service.search_huawei_cycle("测试仪器", k=3)
        assert isinstance(result, RetrievalResponse)
        assert not result.ok
        assert result.diagnostic.code.value == "DB_MISSING"

    def test_cnas_returns_retrieval_response(self):
        service = CnasRetrievalService(
            db_dir="/nonexistent_path",
            resolve_from_pointer=False,
        )
        result = service.search_calibration_data("测试查询", k=3)
        assert isinstance(result, RetrievalResponse)
        assert not result.ok
        assert result.diagnostic.code.value == "DB_MISSING"
