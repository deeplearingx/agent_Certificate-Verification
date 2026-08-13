import json

from langchain_core.documents import Document

from langchain_app.checks import environment as environment_module
from langchain_app.retrieval.types import response_from_documents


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

    assert "温度环境知识库未返回有效记录" in report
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

    assert "温度环境知识库未返回有效记录" in report
    assert "JJG 965-2013 通信用光功率计检定规程" not in report
    assert "LLM辅助" not in report
