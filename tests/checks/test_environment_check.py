import json
import pytest

from langchain_core.documents import Document

from langchain_app.checks import environment as environment_module
from langchain_app.retrieval.types import response_from_documents
from langchain_app.utils.config import get_app_config


class _StubTempService:
    def __init__(self, docs):
        self.docs = docs
        self.calls = []

    def search_temperature_requirements(self, instrument_name, criterion=None, k=5, basis_code=None):
        self.calls.append(
            {
                "instrument_name": instrument_name,
                "criterion": criterion,
                "k": k,
                "basis_code": basis_code,
            }
        )
        return response_from_documents(instrument_name, self.docs, topk=k)


def test_environment_check_skips_llm_when_temperature_index_only_returns_blank_rows(tmp_path, monkeypatch):
    json_path = tmp_path / "sample.json"
    payload = {
        "properties": {
            "证书列表": {
                "items": {
                    "properties": {
                        "仪器名称": "高稳定石英晶体频率标准",
                        "温度": "19.6℃",
                        "相对湿度": "47%",
                        "校准依据": ["JJF 2090-2023"],
                    }
                }
            }
        }
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    docs = [
        Document(
            page_content="仪器名称 ，依据编号 ，依据名称 ，温度要求 ，认可组织 ，相对湿度要求 ，最大温度变化范围",
            metadata={
                "INSTRUMENT_NAME": "",
                "FILE_CODE": "",
                "FILE_NAME": "",
                "温度要求": "",
                "相对湿度要求": "",
                "最大温度变化范围": "",
                "认可组织": "",
            },
        )
    ]
    stub = _StubTempService(docs)

    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)
    monkeypatch.setattr(
        environment_module,
        "verify_with_llm",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM should not be called")),
    )

    report = environment_module.check_environment(str(json_path))

    assert "默认标准(政策兜底)" in report
    assert "| 温度 | 15℃～30℃ | 19.6℃ | PASS |" in report
    assert "| 湿度 | ≤80% | 47.0 % | PASS |" in report
    assert "| 温差 | ≤2℃ | 单值记录(无区间温差) | PASS |" in report
    assert "20±5" not in report
    assert stub.calls == [
        {
            "instrument_name": "高稳定石英晶体频率标准",
            "criterion": "JJF 2090-2023",
            "k": 50,
            "basis_code": "JJF 2090-2023",
        }
    ]


def test_environment_check_deterministic_where_possible(tmp_path, monkeypatch):
    """同依据条目展示出来；确定性的用代码判断，复杂条件走 LLM。"""
    json_path = tmp_path / "sample.json"
    payload = {
        "properties": {
            "证书列表": {
                "items": {
                    "properties": {
                        "仪器名称": "GPS时钟接收机",
                        "温度": "19.7℃",
                        "相对湿度": "47%",
                        "校准依据": ["JJG 958-2000"],
                    }
                }
            }
        }
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    docs = [
        Document(
            page_content="光源 JJG 958-2000",
            metadata={
                "INSTRUMENT_NAME": "光源",
                "FILE_CODE": "JJG 958",
                "FILE_NAME": "JJG 958-2000 光传输用稳定光源检定规程",
                "温度要求": "20±5",            # 可确定性解析
                "相对湿度要求": "45~75%",       # 可确定性解析
                "最大温度变化范围": "2℃",
                "认可组织": "",
            },
        )
    ]
    stub = _StubTempService(docs)

    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)
    monkeypatch.setattr(
        environment_module,
        "verify_with_llm",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM should not be called when all conditions are deterministic")),
    )

    report = environment_module.check_environment(str(json_path))

    # 同依据条目展示
    assert "光源" in report
    assert "20±5" in report
    # 确定性比较结果应在报告中（19.7℃ 在 20±5=[15,25] 范围内 → PASS）
    assert "PASS" in report
    # 因全部条件可确定性判断，不应调 LLM
    assert "LLM" not in report
    assert stub.calls == [
        {
            "instrument_name": "GPS时钟接收机",
            "criterion": "JJG 958-2000",
            "k": 50,
            "basis_code": "JJG 958-2000",
        }
    ]


def test_environment_check_filters_temperature_requirements_by_note_basis(tmp_path, monkeypatch):
    json_path = tmp_path / "sample.json"
    payload = {
        "properties": {
            "证书列表": {
                "items": {
                    "properties": {
                        "仪器名称": "函数信号发生器",
                        "型号规格": "DG1022U",
                        "温度": "21℃",
                        "相对湿度": "41%",
                        "校准依据": ["JJG 840-2015"],
                    }
                }
            }
        }
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    docs = [
        Document(
            page_content="JJG 965 温度要求",
            metadata={
                "仪器名称": "光功率计",
                "依据": "JJG 965-2013 通信用光功率计检定规程",
                "FILE_CODE": "JJG 965",
                "FILE_NAME": "JJG 965-2013 通信用光功率计检定规程",
                "温度要求": "20±5",
                "相对湿度要求": "45~75%",
                "最大温度变化范围": "2℃",
                "备注": "字段：依据",
            },
        ),
        Document(
            page_content="JJG 840 温度要求",
            metadata={
                "仪器名称": "函数信号发生器",
                "依据": "JJG 840-2015 函数发生器检定规程",
                "FILE_CODE": "JJG 840",
                "FILE_NAME": "JJG 840-2015 函数发生器检定规程",
                "温度要求": "20±5",
                "相对湿度要求": "35~80%",
                "最大温度变化范围": "5℃",
                "备注": "字段：依据",
            },
        ),
    ]
    stub = _StubTempService(docs)

    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)
    monkeypatch.setattr(
        environment_module,
        "verify_with_llm",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM should not be called")),
    )

    report = environment_module.check_environment(str(json_path))

    assert "JJG 840-2015 函数发生器检定规程" in report
    assert "JJG 965-2013 通信用光功率计检定规程" not in report
    assert "35~80%" in report


def test_environment_check_reviews_when_no_same_basis_temperature_requirement(tmp_path, monkeypatch):
    json_path = tmp_path / "sample.json"
    payload = {
        "properties": {
            "证书列表": {
                "items": {
                    "properties": {
                        "仪器名称": "函数信号发生器",
                        "型号规格": "DG1022U",
                        "温度": "21℃",
                        "相对湿度": "41%",
                        "校准依据": ["JJG 840-2015"],
                    }
                }
            }
        }
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    docs = [
        Document(
            page_content="JJG 965 温度要求",
            metadata={
                "仪器名称": "光功率计",
                "FILE_CODE": "JJG 965",
                "FILE_NAME": "JJG 965-2013 通信用光功率计检定规程",
                "温度要求": "18℃～28℃",
                "相对湿度要求": "≤75%",
                "最大温度变化范围": "温度变化不超过±1℃",
            },
        )
    ]
    stub = _StubTempService(docs)

    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: stub)
    monkeypatch.setattr(
        environment_module,
        "verify_with_llm",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM should not be called")),
    )

    report = environment_module.check_environment(str(json_path))

    assert "默认标准(政策兜底)" in report
    assert "| 温度 | 15℃～30℃ | 21.0℃ | PASS |" in report
    assert "JJG 965-2013 通信用光功率计检定规程" not in report
    assert "LLM辅助" not in report

    # Default policy rejects out-of-range values with FAIL
    bad_path = tmp_path / "bad_default.json"
    bad_path.write_text(json.dumps({
        "properties": {"证书列表": {"items": {"properties": {
            "仪器名称": "函数信号发生器", "温度": "42℃", "相对湿度": "90%",
            "校准依据": ["JJG 840-2015"],
        }}}}
    }, ensure_ascii=False), encoding="utf-8")
    bad_report = environment_module.check_environment(str(bad_path))
    assert "| 温度 | 15℃～30℃ | 42.0℃ | FAIL |" in bad_report
    assert "| 湿度 | ≤80% | 90.0 % | FAIL |" in bad_report

    # Explicit review mode keeps unavailable table as REVIEW
    review_cfg = get_app_config().with_overrides(default_fallback_policy="review")
    review_report = environment_module.check_environment(str(json_path), cfg=review_cfg)
    assert "温度环境知识库未返回有效记录" in review_report


def test_environment_reads_existing_columns_and_reviews_missing_delta(tmp_path, monkeypatch):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"properties": {"证书列表": {"items": {"properties": {
        "仪器名称": "光功率计", "温度": "21~23℃", "相对湿度": "60%",
        "校准依据": ["JJG 965-2013"],
    }}}}}, ensure_ascii=False), encoding="utf-8")
    docs = [Document(page_content="光功率计", metadata={
        "依据": "JJG965-2013通信用光功率计检定规程", "温度": "18℃～28℃",
        "相对湿度": "≤75%", "备注": "字段：依据",
    })]
    monkeypatch.setattr(environment_module, "create_temperature_retrieval_service", lambda cfg: _StubTempService(docs))
    monkeypatch.setattr(environment_module, "verify_with_llm",
                        lambda *args: pytest.fail("Missing requirements must not be invented by LLM"))
    report = environment_module.check_environment(str(path))
    assert "光功率计" in report
    assert "| 温度 | 18℃～28℃ | 21.0~23.0℃ | PASS |" in report
    assert "| 湿度 | ≤75% | 60.0 % | PASS |" in report
    assert "| 温差 | 未提供要求 | 2.0 | REVIEW |" in report
    assert "FAIL" not in report


@pytest.mark.parametrize("value,required,item,expected", [
    (60, "≤75%", "湿度", True), (76, "≤75%", "湿度", False),
    (75, "<75%", "湿度", False), (20, "≥18℃", "温度", True),
    (1, "2℃", "温差", True), (3, "2℃", "温差", False),
    (23, "23℃", "温度", True), (5, "23℃", "温度", False),
])
def test_common_reference_limits(value, required, item, expected):
    result = environment_module._check_value_in_range(value, required, item, "")
    assert result["deterministic"]
    assert result["pass"] is expected


def test_entire_certificate_temperature_range_must_be_inside_requirement():
    result = environment_module._check_value_in_range(20, "18~28℃", "温度", "℃", cert_upper=30)
    assert result["deterministic"] and not result["pass"]
    assert environment_module.extract_numbers_from_str("20-25℃") == [20, 25]


def test_instrument_note_cannot_override_different_environment_basis():
    entries = [environment_module._normalize_temperature_entry({
        "仪器名称": "光功率计", "依据": "JJG965-2013", "温度": "18~28℃",
        "备注": "字段：仪器名称",
    })]
    filtered, _ = environment_module._filter_entries_by_reference_note(
        entries, [None], instrument_name="光功率计", model_name="OLP15", criterion="JJG 840-2015",
    )
    assert not filtered
