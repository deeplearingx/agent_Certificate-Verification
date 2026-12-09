import base64
import json
import re


def test_mineru_output_preserves_table_warning(monkeypatch):
    import pdf_md

    monkeypatch.setattr(pdf_md, "vlm_union_make", lambda *args: "certificate body")

    class Writer:
        def write_string(self, name, content):
            self.name, self.content = name, content

    writer = Writer()
    warnings = [{"page": 5, "section": "输出幅度", "warning_code": "TABLE_SOURCE_UNCONFIRMED"}]
    resolutions = [{"warning": {"page": 5, "table": 0, "row": 4}, "evidence": {"page": 5, "source_bbox": [1, 2, 3, 4]}}]
    pdf_md._write_md_only([], "sample", "images", writer, None, False, warnings, resolutions)
    marker = re.search(r"TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+)", writer.content)
    assert marker is not None
    assert json.loads(base64.b64decode(marker.group(1))) == warnings
    resolution_marker = re.search(r"TABLE_CELL_WARNING_RESOLUTIONS_BASE64:([A-Za-z0-9+/=]+)", writer.content)
    assert resolution_marker is not None
    assert json.loads(base64.b64decode(resolution_marker.group(1))) == resolutions
    assert "certificate body" in writer.content


def test_page_retry_preserves_original_warning_page():
    from langchain_app.services.parsing import _offset_table_warning_pages

    encoded = base64.b64encode(json.dumps([{"page": 1, "section": "输出幅度"}]).encode()).decode()
    result = _offset_table_warning_pages(f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->", 4)
    marker = re.search(r"TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+)", result)
    assert json.loads(base64.b64decode(marker.group(1)))[0]["page"] == 5


def test_cached_wave_repair_clears_only_its_source_scoped_warning():
    from langchain_app.services.parsing import _clear_verified_wave_group_warnings

    warning = {
        "page": 5, "table": 0, "section": "输出幅度续表",
        "warning_code": "TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED", "reason": "unsupported_html_spans",
    }
    other_table = {**warning, "table": 1}
    other_reason = {**warning, "reason": "measurement_anchors_disagree"}
    encoded = base64.b64encode(json.dumps([warning, other_table, other_reason], ensure_ascii=False).encode()).decode()
    markdown = f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->\nbody"
    repair = {"page": 5, "table": 0, "section": "输出幅度续表", "repair_type": "wave_amplitude_group_span_from_pdf_text"}
    result = _clear_verified_wave_group_warnings(markdown, [repair])
    marker = re.search(r"TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+)", result)
    assert json.loads(base64.b64decode(marker.group(1))) == [other_table, other_reason]
    assert _clear_verified_wave_group_warnings(markdown, [{key: value for key, value in repair.items() if key != "table"}]) == markdown


def test_mineru_markdown_preserves_table_source_coordinates(monkeypatch):
    import pdf_md

    span = {"type": "table", "bbox": [55, 105, 497, 329], "html": "<table><tr><td>value</td></tr></table>"}
    pdf_info = [{
        "page_idx": 4,
        "para_blocks": [{"blocks": [{"bbox": [55, 105, 497, 329], "lines": [{"spans": [span]}]}]}],
    }]
    monkeypatch.setattr(pdf_md, "vlm_union_make", lambda info, *_: span["html"])

    class Writer:
        def write_string(self, name, content):
            self.content = content

    writer = Writer()
    pdf_md._write_md_only(pdf_info, "sample", "images", writer, None, False)

    assert 'data-docverify-source-page="5"' in writer.content
    assert 'data-docverify-source-table="0"' in writer.content
    assert 'data-docverify-source-bbox="55,105,497,329"' in writer.content
