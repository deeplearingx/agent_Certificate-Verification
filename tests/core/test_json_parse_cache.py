import json
from pathlib import Path
from types import SimpleNamespace

from langchain_app.checks.parameter.foundation.contracts import (
    parameter_contract_schema_version,
)
from langchain_app.services.json_cache import (
    JSON_PARSE_PROVENANCE_KEY,
    build_json_parse_provenance,
    inspect_json_cache,
    inspect_json_quality,
    publish_json_with_provenance,
)
from langchain_app.services.md_parser_pipeline import md_parser_pipeline_signature


def _config(*, model: str = "deepseek-chat"):
    return SimpleNamespace(
        use_llm_verification=True,
        model=model,
        temperature=0.1,
        max_tokens=2048,
    )


def _valid_payload():
    version = parameter_contract_schema_version()
    return {
        "__parameter_contract_schema_version": version,
        "__md_parser_pipeline_signature": md_parser_pipeline_signature(),
        "依据参数_中间数据": [
            {
                "测量值": "placeholder",
                "数据明细": {"值": "1"},
                "schema_version": version,
                "__parameter_contract": {"schema_version": version},
            }
        ],
    }


def _prepare_sources(tmp_path: Path):
    pdf_path = tmp_path / "sample.pdf"
    md_path = tmp_path / "sample.md"
    pdf_path.write_bytes(b"pdf-v1")
    md_path.write_text("# sample\n", encoding="utf-8")
    return pdf_path, md_path


def _build(tmp_path: Path, *, config=None, llm_client=None):
    pdf_path, md_path = _prepare_sources(tmp_path)
    config = config or _config()
    llm_client = llm_client or SimpleNamespace(provider_name="test-provider")
    provenance = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=config,
        llm_client=llm_client,
    )
    source_path = tmp_path / "parser-output.json"
    source_path.write_text(
        json.dumps(_valid_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    json_path = tmp_path / "sample.json"
    publish_json_with_provenance(source_path, json_path, provenance)
    return pdf_path, md_path, json_path, provenance


def test_json_cache_hits_when_sources_parser_and_config_are_unchanged(tmp_path):
    _, _, json_path, provenance = _build(tmp_path)

    decision = inspect_json_cache(json_path, provenance)

    assert decision.fresh is True
    assert decision.code == "CACHE_HIT"
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload[JSON_PARSE_PROVENANCE_KEY]["generated_at"]


def test_json_cache_rebuilds_for_same_name_pdf_content_change(tmp_path):
    pdf_path, md_path, json_path, _ = _build(tmp_path)
    pdf_path.write_bytes(b"pdf-v2")
    expected = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=_config(),
        llm_client=SimpleNamespace(provider_name="test-provider"),
    )

    decision = inspect_json_cache(json_path, expected)

    assert decision.fresh is False
    assert decision.code == "SOURCE_PDF_CHANGED"


def test_json_cache_rebuilds_when_only_markdown_changes(tmp_path):
    pdf_path, md_path, json_path, _ = _build(tmp_path)
    md_path.write_text("# sample changed\n", encoding="utf-8")
    expected = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=_config(),
        llm_client=SimpleNamespace(provider_name="test-provider"),
    )

    decision = inspect_json_cache(json_path, expected)

    assert decision.fresh is False
    assert decision.code == "SOURCE_MD_CHANGED"


def test_json_cache_rebuilds_when_parser_identity_changes(tmp_path):
    _, _, json_path, provenance = _build(tmp_path)
    changed = json.loads(json.dumps(provenance))
    changed["parser"]["version"] = "changed-parser-version"

    decision = inspect_json_cache(json_path, changed)

    assert decision.fresh is False
    assert decision.code == "PARSER_CHANGED"


def test_json_cache_rebuilds_when_llm_configuration_changes(tmp_path):
    pdf_path, md_path, json_path, _ = _build(tmp_path)
    expected = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=_config(model="different-model"),
        llm_client=SimpleNamespace(provider_name="test-provider"),
    )

    decision = inspect_json_cache(json_path, expected)

    assert decision.fresh is False
    assert decision.code == "PARSER_CONFIG_CHANGED"


def test_legacy_json_without_provenance_rebuilds_once(tmp_path):
    pdf_path, md_path = _prepare_sources(tmp_path)
    json_path = tmp_path / "sample.json"
    json_path.write_text(
        json.dumps(_valid_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    expected = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=_config(),
        llm_client=SimpleNamespace(provider_name="test-provider"),
    )

    decision = inspect_json_cache(json_path, expected)

    assert decision.fresh is False
    assert decision.code == "PROVENANCE_MISSING"


def test_json_cache_rebuilds_when_quality_gate_fails(tmp_path):
    pdf_path, md_path = _prepare_sources(tmp_path)
    expected = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=_config(),
        llm_client=SimpleNamespace(provider_name="test-provider"),
    )
    source_path = tmp_path / "bad-output.json"
    bad_payload = _valid_payload()
    bad_payload["依据参数_中间数据"] = []
    source_path.write_text(
        json.dumps(bad_payload, ensure_ascii=False),
        encoding="utf-8",
    )
    json_path = tmp_path / "sample.json"
    publish_json_with_provenance(source_path, json_path, expected)

    decision = inspect_json_cache(json_path, expected)

    assert decision.fresh is False
    assert decision.code == "QUALITY_PARAMETER_ROWS_EMPTY"


def test_quality_gate_accepts_legitimate_frequency_channel_three():
    payload = _valid_payload()
    version = parameter_contract_schema_version()
    payload["依据参数_中间数据"] = [
        {
            "测量值": "4 频率测量误差(Frequency Measurement Error)",
            "数据明细": {
                "通道 (Channel)": "3",
                "标准值 (Reference)": "6.000000000 GHz",
                "指示值 (Indicated)": "6.00000164 GHz",
                "误差 (Error)": "0.0016 MHz",
                "允许误差 (Limit)": "±0.0120 MHz",
            },
            "schema_version": version,
            "__parameter_contract": {"schema_version": version},
        }
    ]

    decision = inspect_json_quality(payload)

    assert decision.fresh is True
    assert decision.code == "QUALITY_OK"


def test_quality_gate_rejects_decimal_measurement_value_in_channel_column():
    payload = _valid_payload()
    version = parameter_contract_schema_version()
    payload["依据参数_中间数据"] = [
        {
            "测量值": "4 频率测量误差(Frequency Measurement Error)",
            "数据明细": {
                "通道 (Channel)": "10.0000000",
                "标准值 (Reference)": "10.0000000 MHz",
                "指示值 (Indicated)": "10.0000000 MHz",
                "误差 (Error)": "0.0000 kHz",
            },
            "schema_version": version,
            "__parameter_contract": {"schema_version": version},
        }
    ]

    decision = inspect_json_quality(payload)

    assert decision.fresh is False
    assert decision.code == "QUALITY_CHANNEL_VALUE_INVALID"
    assert "row 0" in decision.message
    assert "10.0000000" in decision.message


def test_quality_gate_rejects_row_that_lost_expected_system_context():
    payload = _valid_payload()
    payload["__document_parser_meta"] = {
        "system_context_schema_version": 1,
        "system_context_count": 1,
        "detected_system_contexts": [{"系统名称": "RDSS-S", "系统标识": "RDSS-S"}],
    }
    payload["依据参数_中间数据"][0]["__parser_meta"] = {
        "system_context_expected": True,
        "system_context_key": "rdss-s",
    }

    decision = inspect_json_quality(payload)

    assert decision.fresh is False
    assert decision.code == "QUALITY_SYSTEM_CONTEXT_MISSING"


def test_quality_gate_accepts_complete_system_context():
    payload = _valid_payload()
    payload["__document_parser_meta"] = {
        "system_context_schema_version": 1,
        "system_context_count": 1,
        "detected_system_contexts": [{"系统名称": "RDSS-S", "系统标识": "RDSS-S"}],
    }
    payload["依据参数_中间数据"][0].update(
        {
            "系统上下文": {
                "系统名称": "RDSS-S",
                "系统标识": "RDSS-S",
                "子模块": "",
                "章节号": "",
                "原始标题": "RDSS-S",
            },
            "__parser_meta": {
                "system_context_expected": True,
                "system_context_key": "rdss-s",
            },
        }
    )

    decision = inspect_json_quality(payload)

    assert decision.fresh is True
    assert decision.code == "QUALITY_OK"


def test_quality_gate_accepts_ghz_and_dbm_input_sensitivity_units():
    payload = _valid_payload()
    version = parameter_contract_schema_version()
    payload["依据参数_中间数据"] = [
        {
            "测量值": "3 输入灵敏度检查(Input Sensitivity Check)",
            "数据明细": {
                "通道 (Channel)": "3",
                "频率 (Frequency)": "6 GHz",
                "灵敏度 (Sensitivity)": "-33.0 dBm",
            },
            "schema_version": version,
            "__parameter_contract": {"schema_version": version},
        }
    ]

    decision = inspect_json_quality(payload)

    assert decision.fresh is True
    assert decision.code == "QUALITY_OK"


def test_pdf_identity_can_be_recovered_from_trusted_markdown_sidecar(tmp_path):
    md_path = tmp_path / "sample.md"
    md_path.write_text("# sample\n", encoding="utf-8")
    sidecar = md_path.with_name(f"{md_path.name}.meta.json")
    sidecar.write_text(
        json.dumps(
            {
                "cache_schema_version": 1,
                "source_name": "sample.pdf",
                "source_sha256": "a" * 64,
                "source_size": 123,
            }
        ),
        encoding="utf-8",
    )

    provenance = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=None,
        config=_config(),
        llm_client=SimpleNamespace(provider_name="test-provider"),
    )

    assert provenance["source_pdf"] == {
        "name": "sample.pdf",
        "sha256": "a" * 64,
        "size": 123,
    }
