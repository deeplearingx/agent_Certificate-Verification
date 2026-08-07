"""Tests for CNAS intermediate file (.cnas.json) save/load/staleness."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from langchain_app.services import cnas_intermediate
from langchain_app.services.cnas_intermediate import (
    CNAS_INTERMEDIATE_FORMAT_VERSION,
    cnas_intermediate_is_stale,
    cnas_parser_version,
    default_cnas_intermediate_path,
    load_cnas_records,
    load_fresh_cnas_cache,
    save_cnas_records,
)

SAMPLE_RECORDS = [
    (
        "数字万用表|直流电压|JJG 1234-2020|0~1000V|U=0.01%|2024-01-01",
        "仪器名称: 数字万用表 | 被测量: 直流电压 | 校准依据: JJG 1234-2020"
        " | 测量范围: 0~1000V | 不确定度: U=0.01% | 生效日期: 2024-01-01",
        {
            "仪器名称": "数字万用表",
            "校准依据": "JJG 1234-2020",
            "file_code": "JJG 1234-2020",
            "被测量": "直流电压",
            "测量范围": "0~1000V",
            "不确定度": "U=0.01%",
            "生效日期": "2024-01-01",
        },
    ),
    (
        "示波器|频率|JJG 5678-2021|1Hz~100MHz|Urel=1e-6|2024-06-01",
        "仪器名称: 示波器 | 被测量: 频率 | 校准依据: JJG 5678-2021"
        " | 测量范围: 1Hz~100MHz | 不确定度: Urel=1e-6 | 生效日期: 2024-06-01",
        {
            "仪器名称": "示波器",
            "校准依据": "JJG 5678-2021",
            "file_code": "JJG 5678-2021",
            "被测量": "频率",
            "测量范围": "1Hz~100MHz",
            "不确定度": "Urel=1e-6",
            "生效日期": "2024-06-01",
        },
    ),
]

# 与 tests/sync/test_cnas_parser_smoke.py 同构的模拟表格
_MOCK_HTML = (
    "<table>\n"
    "<tr><th>序号</th><th>测量仪器名称</th><th>被测量</th><th>校准规范</th>"
    "<th>测量范围</th><th>扩展不确定度 (k=2)</th><th>说明</th><th>生效日期</th></tr>\n"
    "<tr><td>1</td><td>数字万用表</td><td>直流电压</td><td>JJG 1234-2020</td>"
    "<td>0~1000V</td><td>U=0.01%</td><td></td><td>2024-01-01</td></tr>\n"
    "<tr><td>2</td><td>示波器</td><td>频率</td><td>JJG 5678-2021</td>"
    "<td>1Hz~100MHz</td><td>Urel=1e-6</td><td></td><td>2024-06-01</td></tr>\n"
    "<tr><td>2</td><td>示波器</td><td>上升时间</td><td>JJG 5678-2021</td>"
    "<td>≤3.5ns</td><td>U=0.1ns</td><td></td><td>2024-06-01</td></tr>\n"
    "</table>"
)


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    pdf = tmp_path / "CNAS能力范围.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake pdf content for hashing")
    return pdf


class TestSaveLoad:
    def test_round_trip_fidelity(self, tmp_path, sample_pdf):
        out = tmp_path / "x.cnas.json"
        saved = save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        assert saved == out
        loaded = load_cnas_records(out)
        assert loaded.records == SAMPLE_RECORDS

    def test_default_path_uses_config_dir(self, sample_pdf):
        cfg = SimpleNamespace(
            cnas_intermediate_dir=Path("/tmp/inter"),
            local_json_dir=Path("/tmp/json"),
            cnas_parser_backend="auto",
            cnas_allow_mineru_fallback=True,
        )
        path = default_cnas_intermediate_path(cfg, sample_pdf)
        assert path.parent == Path("/tmp/inter")
        assert path.name.startswith("CNAS能力范围.")
        assert path.name.endswith(".cnas.json")

    def test_provenance_fields(self, tmp_path, sample_pdf):
        out = tmp_path / "prov.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        prov = load_cnas_records(out).provenance
        assert prov["format_version"] == CNAS_INTERMEDIATE_FORMAT_VERSION
        assert prov["source_pdf_name"] == "CNAS能力范围.pdf"
        assert len(prov["source_pdf_sha256"]) == 64
        assert prov["source_pdf_size"] == sample_pdf.stat().st_size
        assert prov["parser_version"] == cnas_parser_version()
        assert prov["record_count"] == len(SAMPLE_RECORDS)
        datetime.fromisoformat(prov["parsed_at"])  # 可解析则通过

    def test_utf8_embedded_not_escaped(self, tmp_path, sample_pdf):
        """ensure_ascii=False：文件中应保留中文原文，便于人工检查解析质量。"""
        out = tmp_path / "utf8.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        raw = out.read_text(encoding="utf-8")
        assert "数字万用表" in raw
        assert "\\u6570" not in raw

    def test_save_requires_path_or_config(self, sample_pdf):
        with pytest.raises(ValueError, match="config 或 out_path"):
            save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf)


class TestStaleness:
    def test_stale_detection(self, tmp_path, sample_pdf, monkeypatch):
        monkeypatch.setattr(cnas_intermediate, "cnas_parser_version", lambda backend="auto": "abc123")
        out = tmp_path / "s.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        prov = load_cnas_records(out).provenance

        # 解析器版本变化 → stale
        monkeypatch.setattr(cnas_intermediate, "cnas_parser_version", lambda backend="auto": "def456")
        stale, reason = cnas_intermediate_is_stale(prov)
        assert stale is True
        assert "重新解析" in reason

        # 版本一致 → 不 stale
        monkeypatch.setattr(cnas_intermediate, "cnas_parser_version", lambda backend="auto": "abc123")
        stale, _ = cnas_intermediate_is_stale(prov)
        assert stale is False


class TestLoadErrors:
    def test_missing_file(self, tmp_path):
        with pytest.raises(ValueError, match="不存在"):
            load_cnas_records(tmp_path / "nope.cnas.json")

    def test_not_json(self, tmp_path):
        p = tmp_path / "bad.cnas.json"
        p.write_text("not json {{{", encoding="utf-8")
        with pytest.raises(ValueError, match="有效 JSON"):
            load_cnas_records(p)

    def test_wrong_format_version(self, tmp_path, sample_pdf):
        out = tmp_path / "v.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        payload = json.loads(out.read_text(encoding="utf-8"))
        payload["format_version"] = 999
        out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError, match="格式版本不匹配"):
            load_cnas_records(out)

    def test_record_count_mismatch(self, tmp_path, sample_pdf):
        out = tmp_path / "rc.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        payload = json.loads(out.read_text(encoding="utf-8"))
        payload["provenance"]["record_count"] = 99
        out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError, match="完整性"):
            load_cnas_records(out)

    def test_record_missing_metadata(self, tmp_path, sample_pdf):
        out = tmp_path / "mm.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        payload = json.loads(out.read_text(encoding="utf-8"))
        del payload["records"][0]["metadata"]
        out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError, match="完整性"):
            load_cnas_records(out)

    def test_payload_integrity_detects_content_edit(self, tmp_path, sample_pdf):
        out = tmp_path / "integrity.cnas.json"
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, out_path=out)
        payload = json.loads(out.read_text(encoding="utf-8"))
        payload["records"][0]["text"] += " changed"
        out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError, match="完整性"):
            load_cnas_records(out)


class TestMatchesDirectParse:
    def test_load_matches_direct_parse(self, tmp_path, monkeypatch):
        """经真实表格逻辑解析 → 保存 → 读取，结果应与直接解析完全一致。"""
        from langchain_app.services import cnas_parser

        md_path = tmp_path / "mock.md"
        md_path.write_text(f"# 校准能力范围\n\n{_MOCK_HTML}", encoding="utf-8")

        def fake_pdf_to_md(pdf_path, config, *, hooks=None, stop_event=None, lang="ch"):
            return md_path

        monkeypatch.setattr(cnas_parser, "pdf_to_md_first_step", fake_pdf_to_md)

        pdf = tmp_path / "scope.pdf"
        pdf.write_bytes(b"%PDF-1.4")

        records = cnas_parser.parse_cnas_pdf(pdf, SimpleNamespace())
        assert len(records) >= 2

        out = tmp_path / "direct.cnas.json"
        save_cnas_records(records, pdf_path=pdf, out_path=out)
        loaded = load_cnas_records(out)
        assert loaded.records == records
        # metadata 含 file_code（与校准依据同源）
        assert all(m.get("file_code") for _, _, m in loaded.records)


class TestRecordIds:
    def test_normalize_record_ids_idempotent(self):
        """同一 source_file 重复归一化 → record_id 稳定（重复入库为幂等）。"""
        from langchain_app.retrieval.sync.sync_api import normalize_record_ids

        r1 = normalize_record_ids(SAMPLE_RECORDS, "cnas", "CNAS能力范围.pdf")
        r2 = normalize_record_ids(SAMPLE_RECORDS, "cnas", "CNAS能力范围.pdf")
        assert [x[0] for x in r1] == [x[0] for x in r2]
        assert r1[0][0] == "cnas||CNAS能力范围.pdf||" + SAMPLE_RECORDS[0][0]


class TestContentCache:
    def _config(self, tmp_path: Path, *, backend: str = "auto"):
        return SimpleNamespace(
            cnas_intermediate_dir=tmp_path / "intermediate",
            local_json_dir=tmp_path / "json",
            cnas_parser_backend=backend,
            cnas_allow_mineru_fallback=True,
            cnas_parse_cache_enabled=True,
        )

    def test_saved_artifact_is_reused_only_for_matching_identity(self, tmp_path, sample_pdf):
        cfg = self._config(tmp_path)
        saved = save_cnas_records(
            SAMPLE_RECORDS,
            pdf_path=sample_pdf,
            config=cfg,
            requested_backend="auto",
            actual_backend="pdfplumber",
            quality={"record_count": len(SAMPLE_RECORDS), "errors": []},
        )
        cached = load_fresh_cnas_cache(sample_pdf, cfg, requested_backend="auto")
        assert cached is not None
        assert cached[0] == saved
        assert cached[1].records == SAMPLE_RECORDS

        # Parser configuration participates in identity, so forcing a backend
        # cannot silently reuse an artifact generated under the auto policy.
        assert load_fresh_cnas_cache(sample_pdf, cfg, requested_backend="mineru") is None

    def test_pdf_content_change_invalidates_cache(self, tmp_path, sample_pdf):
        cfg = self._config(tmp_path)
        save_cnas_records(SAMPLE_RECORDS, pdf_path=sample_pdf, config=cfg)
        sample_pdf.write_bytes(sample_pdf.read_bytes() + b"changed")
        assert load_fresh_cnas_cache(sample_pdf, cfg) is None
