import json
from pathlib import Path

from langchain_app.checks.parameter.foundation.contracts import (
    parameter_contract_schema_version,
)
from langchain_app.graph.nodes import parse_json as parse_json_module
from langchain_app.graph.state import create_initial_state
from langchain_app.services.json_cache import JSON_PARSE_PROVENANCE_KEY
from langchain_app.services.md_parser_pipeline import md_parser_pipeline_signature
from langchain_app.utils.config import AppConfig


def test_parse_json_node_passes_shared_llm_client_to_md_parser(tmp_path, monkeypatch):
    seen = {}
    sentinel_llm = object()
    sentinel_hooks = object()
    config = AppConfig(
        root_dir=tmp_path,
        api_key="test-key",
        api_base="https://api.example.com",
        model="deepseek-chat",
        temperature=0.0,
        max_tokens=256,
        topk=20,
        batch_size=2,
        max_workers=1,
        embed_model_path=str(tmp_path / "models"),
        cnas_db_dir=str(tmp_path / "vector_db" / "cnas"),
        temperature_db_dir=str(tmp_path / "vector_db" / "temperature"),
        general_cycle_db_dir=str(tmp_path / "vector_db" / "general"),
        huawei_cycle_db_dir=str(tmp_path / "vector_db" / "huawei"),
        address_db_dir=str(tmp_path / "vector_db" / "address"),
        cnas_collection="calibration_data",
        address_collection="calibration_address",
        default_cycle="12个月",
        use_llm_verification=True,
        use_llm_location_check=True,
        must_match_threshold=0.45,
        optional_match_threshold=0.45,
        llm_temperature=0.0,
        llm_max_tokens=256,
        local_pdf_dir=tmp_path / "local_pdf",
        local_md_dir=tmp_path / "local_md",
        local_json_dir=tmp_path / "local_json",
        final_reports_dir=tmp_path / "final_reports",
        reports_dir=tmp_path / "reports",
    ).ensure_directories()
    pdf_path = config.local_pdf_dir / "sample.pdf"
    pdf_path.write_bytes(b"pdf")
    md_path = config.local_md_dir / "sample.md"
    md_path.write_text("# sample\n中国认可国际互认校准 CALIBRATION CNASL13344\n证书编号：TEST-001\n", encoding="utf-8")

    def fake_parse_md_to_json(
        md_path_arg,
        out_dir_arg,
        *,
        source_pdf_path=None,
        llm_client=None,
        allow_llm_fallback=False,
        hooks=None,
    ):
        seen["calls"] = seen.get("calls", 0) + 1
        seen["source_pdf_path"] = source_pdf_path
        seen["llm_client"] = llm_client
        seen["allow_llm_fallback"] = allow_llm_fallback
        seen["hooks"] = hooks
        hooks.parser_progress_callback("meta_extract_start", 0, 1, "头部信息解析")
        hooks.parser_progress_callback("meta_extract_done", 1, 1, "头部信息解析完成")
        json_path = Path(out_dir_arg) / "sample.json"
        version = parameter_contract_schema_version()
        json_path.write_text(
            json.dumps(
                {
                    "__parameter_contract_schema_version": version,
                    "__md_parser_pipeline_signature": md_parser_pipeline_signature(),
                    "properties": {"证书列表": {"items": {"properties": {}}}},
                    "依据参数_中间数据": [
                        {
                            "测量值": "placeholder",
                            "数据明细": {"值": "1"},
                            "schema_version": version,
                            "__parameter_contract": {"schema_version": version},
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return json_path

    monkeypatch.setattr(parse_json_module, "parse_md_to_json", fake_parse_md_to_json)

    state = create_initial_state(
        pdf_path=str(pdf_path),
        config=config,
        llm_client=sentinel_llm,
        hooks=sentinel_hooks,
    )
    state.md_path = str(md_path)
    updated = parse_json_module.parse_json_node(state)

    assert updated.json_path == str(config.local_json_dir / "sample.json")
    assert seen["llm_client"] is sentinel_llm
    assert seen["allow_llm_fallback"] is True
    assert seen["hooks"] is not None
    assert seen["source_pdf_path"] == pdf_path
    payload = json.loads(Path(updated.json_path).read_text(encoding="utf-8"))
    assert payload[JSON_PARSE_PROVENANCE_KEY]["source_md"]["name"] == "sample.md"
    assert payload[JSON_PARSE_PROVENANCE_KEY]["parser_config"]["llm_fallback_active"] is True

    parse_json_module.parse_json_node(updated)

    assert seen["calls"] == 1


def test_parse_json_node_records_failure_section_on_exception(tmp_path, monkeypatch):
    config = AppConfig(
        root_dir=tmp_path,
        api_key="test-key",
        api_base="https://api.example.com",
        model="deepseek-chat",
        temperature=0.0,
        max_tokens=256,
        topk=20,
        batch_size=2,
        max_workers=1,
        embed_model_path=str(tmp_path / "models"),
        cnas_db_dir=str(tmp_path / "vector_db" / "cnas"),
        temperature_db_dir=str(tmp_path / "vector_db" / "temperature"),
        general_cycle_db_dir=str(tmp_path / "vector_db" / "general"),
        huawei_cycle_db_dir=str(tmp_path / "vector_db" / "huawei"),
        address_db_dir=str(tmp_path / "vector_db" / "address"),
        cnas_collection="calibration_data",
        address_collection="calibration_address",
        default_cycle="12个月",
        use_llm_verification=True,
        use_llm_location_check=True,
        must_match_threshold=0.45,
        optional_match_threshold=0.45,
        llm_temperature=0.0,
        llm_max_tokens=256,
        local_pdf_dir=tmp_path / "local_pdf",
        local_md_dir=tmp_path / "local_md",
        local_json_dir=tmp_path / "local_json",
        final_reports_dir=tmp_path / "final_reports",
        reports_dir=tmp_path / "reports",
    ).ensure_directories()
    pdf_path = config.local_pdf_dir / "sample.pdf"
    pdf_path.write_bytes(b"pdf")
    md_path = config.local_md_dir / "sample.md"
    md_path.write_text("# sample\n中国认可国际互认校准 CALIBRATION CNASL13344\n证书编号：TEST-001\n", encoding="utf-8")
    existing_json_path = config.local_json_dir / "sample.json"
    existing_json_path.write_text('{"legacy": true}', encoding="utf-8")

    def fake_parse_md_to_json(*args, **kwargs):
        raise RuntimeError("parser boom")

    monkeypatch.setattr(parse_json_module, "parse_md_to_json", fake_parse_md_to_json)

    state = create_initial_state(pdf_path=str(pdf_path), config=config)
    state.md_path = str(md_path)
    updated = parse_json_module.parse_json_node(state)

    assert updated.should_stop is True
    assert any("## MD -> JSON 失败" in section for section in updated.report_sections)
    assert existing_json_path.read_text(encoding="utf-8") == '{"legacy": true}'
