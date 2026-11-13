from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.app import APP


def test_cnas_web_flow_requires_parse_before_sync(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("LOCAL_PDF_DIR", str(tmp_path / "local_pdf"))
    monkeypatch.setenv("LOCAL_JSON_DIR", str(tmp_path / "local_json"))
    monkeypatch.setenv("CNAS_INTERMEDIATE_DIR", str(tmp_path / "local_json" / "cnas"))
    monkeypatch.setenv("CNAS_DB_DIR", str(tmp_path / "vector_db" / "cnas_calibration"))

    from langchain_app.services import cnas_parser, cnas_intermediate
    from langchain_app.retrieval.sync import sync_api

    records = [("scope", "示波器校准能力", {"仪器名称": "示波器", "被测量": "电压", "测量范围": "0-10 V"})]

    def fake_parse(pdf_path, config, **_kwargs):
        assert Path(pdf_path).read_bytes() == b"%PDF-test"
        intermediate = Path(config.cnas_intermediate_dir) / "scope.cnas.json"
        intermediate.parent.mkdir(parents=True, exist_ok=True)
        intermediate.write_text("preview", encoding="utf-8")
        return SimpleNamespace(records=records, backend="pdfplumber", cache_hit=False,
                               quality={"warnings": []}, intermediate_path=intermediate)

    def fake_sync(_config, **kwargs):
        assert kwargs["source_type"] == "cnas"
        assert kwargs["source_records"] == records
        assert kwargs["source_file"] == "scope.pdf"
        return SimpleNamespace(success=True, kb_version="v1", changes=SimpleNamespace(adds=[1], updates=[], deletes=[]),
                               validation_warnings=[], error_message="", duration_seconds=0.1,
                               total_after_sync=1, needs_rebuild=False)

    monkeypatch.setattr(cnas_parser, "parse_cnas_pdf_detailed", fake_parse)
    monkeypatch.setattr(cnas_intermediate, "load_cnas_records", lambda _path: SimpleNamespace(records=records, provenance={"source_pdf_name": "scope.pdf"}))
    monkeypatch.setattr(cnas_intermediate, "cnas_intermediate_is_stale", lambda _prov, _config: (False, ""))
    monkeypatch.setattr(sync_api, "run_sync", fake_sync)

    client = TestClient(APP)
    missing = client.post("/api/v1/knowledge-base/cnas/sync", json={"parse_id": "bad", "kb_version": "v1"})
    assert missing.status_code == 400

    parsed = client.post("/api/v1/knowledge-base/cnas/parse", files={"file": ("scope.pdf", b"%PDF-test", "application/pdf")})
    assert parsed.status_code == 200, parsed.text
    payload = parsed.json()
    assert payload["preview"]["total"] == 1
    assert payload["preview"]["instrument_count"] == 1

    synced = client.post("/api/v1/knowledge-base/cnas/sync", json={"parse_id": payload["parse_id"], "kb_version": "v1"})
    assert synced.status_code == 200, synced.text
    assert synced.json()["total_after_sync"] == 1
    repeated = client.post("/api/v1/knowledge-base/cnas/sync", json={"parse_id": payload["parse_id"], "kb_version": "v1"})
    assert repeated.status_code == 400
