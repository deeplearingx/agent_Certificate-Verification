from md_parser_no_llm import parse_md_to_json, parse_table_cells, parse_table_to_rows
from langchain_app.services.md_parser_pipeline import (
    ContextualBlock,
    _phase2_collect_artifacts,
    _phase4_parse_artifact_rows,
    _is_recognized_unit,
    _repair_markdown_mojibake,
    parse_md_to_json as parse_pipeline_md_to_json,
)
from langchain_app.checks.parameter.foundation.contracts import contract_source_value
from langchain_app.services.md_parser_pipeline import extract_certificate_specs, extract_meta_generic


def test_table_source_warning_survives_markdown_to_parameter_review(tmp_path):
    import base64
    import json
    from langchain_app.checks.parameter.reporting.batch import _resolve_document_parameter_review_reason

    warnings = [{"page": 5, "section": "输出幅度", "warning_code": "TABLE_SOURCE_UNCONFIRMED"}]
    encoded = base64.b64encode(json.dumps(warnings, ensure_ascii=False).encode("utf-8")).decode("ascii")
    md_path = tmp_path / "warning.md"
    md_path.write_text(
        f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->\n\n"
        "2 输出幅度(Output Amplitude)\n\n端口 测量值 U\n\n(Port) (Value of measurement) (k=2)\n\n(/) (V) (V)\n\n1 3.01 0.12\n",
        encoding="utf-8",
    )
    result = parse_pipeline_md_to_json(str(md_path))
    assert result["__document_parser_meta"]["table_cell_warnings"] == warnings
    rows = result["依据参数_中间数据"]
    reason = _resolve_document_parameter_review_reason(result, rows)
    # This fixture is a nonstandard whitespace table, so its independent
    # parser policy remains global; the table warning itself is still scoped.
    assert "flat_text_table" in reason
    assert rows
    assert rows[0]["__table_cell_warnings"][0]["warning_code"] == "TABLE_SOURCE_UNCONFIRMED"


def test_multiple_table_warning_markers_are_not_lost(tmp_path):
    import base64
    import json

    warnings = [{"page": 1}, {"page": 2}]
    markers = [base64.b64encode(json.dumps([warning]).encode()).decode() for warning in warnings]
    md_path = tmp_path / "pages.md"
    md_path.write_text("\n".join(f"<!-- TABLE_CELL_WARNINGS_BASE64:{marker} -->" for marker in markers), encoding="utf-8")
    result = parse_pipeline_md_to_json(str(md_path))
    assert result["__document_parser_meta"]["table_cell_warnings"] == warnings


def test_table_source_coordinates_reach_parameter_rows():
    table_html = (
        '<table data-docverify-source-page="5" data-docverify-source-table="2" '
        'data-docverify-source-bbox="55,105,497,329">'
        "<tr><td>频率 (Frequency)</td><td>测量值 (Measurement Value)</td><td>U (k=2)</td></tr>"
        "<tr><td>10 MHz</td><td>8.9×10-8</td><td>4.0×10-8</td></tr>"
        "</table>"
    )
    blocks = [ContextualBlock(
        title="9 相对频率偏差(Relative Frequency Deviation)",
        content=table_html,
        source_order=0,
    )]

    table_artifacts, flat_artifacts = _phase2_collect_artifacts(blocks)
    rows = _phase4_parse_artifact_rows(table_artifacts, flat_artifacts)

    assert len(table_artifacts) == 1
    assert table_artifacts[0].source_page == 5
    assert table_artifacts[0].source_table == 2
    assert table_artifacts[0].source_bbox == (55.0, 105.0, 497.0, 329.0)
    assert rows
    assert rows[0]["__parser_meta"]["source_page"] == 5
    assert rows[0]["__parser_meta"]["source_table"] == 2
    assert rows[0]["__parser_meta"]["source_bbox"] == [55.0, 105.0, 497.0, 329.0]


def test_table_raw_row_indexes_survive_interleaved_unit_rows():
    html = ('<table data-docverify-source-page="6" data-docverify-source-table="0">'
            '<tr><td>参数</td><td>标准值</td><td>U</td></tr>'
            '<tr><td></td><td>(%)</td><td>(%)</td></tr>'
            '<tr><td>EVM</td><td>4.22</td><td>0.80</td></tr>'
            '<tr><td></td><td>(°)</td><td>(°)</td></tr>'
            '<tr><td>Phase Error</td><td>1.05</td><td>0.58</td></tr></table>')
    artifacts, flats = _phase2_collect_artifacts([ContextualBlock(title="7 信号质量(Signal Quality)", content=html, source_order=0)])
    rows = _phase4_parse_artifact_rows(artifacts, flats)
    assert [r["__parser_meta"]["source_table_raw_row"] for r in rows] == [2, 4]


def test_empty_html_row_disables_raw_row_provenance():
    html = ('<table data-docverify-source-page="6" data-docverify-source-table="0">'
            '<tr><td>参数</td><td>标准值</td><td>U</td></tr><tr></tr>'
            '<tr><td>EVM</td><td>4.22</td><td>0.80</td></tr></table>')
    artifacts, flats = _phase2_collect_artifacts([ContextualBlock(title="7 信号质量(Signal Quality)", content=html, source_order=0)])
    rows = _phase4_parse_artifact_rows(artifacts, flats)
    assert rows and all("source_table_raw_row" not in row["__parser_meta"] for row in rows)


def test_hybrid_page_offset_updates_warning_and_table_coordinates():
    import base64
    import json
    from langchain_app.services.parsing import _offset_table_warning_pages

    warnings = [{"page": 1, "table": 0}]
    encoded = base64.b64encode(json.dumps(warnings).encode("utf-8")).decode("ascii")
    resolutions = [{
        "warning": {"page": 1, "table": 0, "row": 4},
        "evidence": {"page": 1, "table": 0, "raw_row": 4},
    }]
    resolutions_encoded = base64.b64encode(json.dumps(resolutions).encode("utf-8")).decode("ascii")
    markdown = (
        f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->\n"
        f"<!-- TABLE_CELL_WARNING_RESOLUTIONS_BASE64:{resolutions_encoded} -->\n"
        '<table data-docverify-source-page="1" data-docverify-source-table="0"><tr><td>x</td></tr></table>'
    )

    shifted = _offset_table_warning_pages(markdown, 4)
    shifted_warning = json.loads(base64.b64decode(
        __import__("re").search(r"TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+)", shifted).group(1)
    ))
    shifted_resolutions = json.loads(base64.b64decode(
        __import__("re").search(r"TABLE_CELL_WARNING_RESOLUTIONS_BASE64:([A-Za-z0-9+/=]+)", shifted).group(1)
    ))

    assert shifted_warning[0]["page"] == 5
    assert shifted_resolutions[0]["warning"]["page"] == 5
    assert shifted_resolutions[0]["evidence"]["page"] == 5
    assert 'data-docverify-source-page="5"' in shifted


def test_parameter_row_llm_reuses_validated_table_mapping(monkeypatch):
    from langchain_app.services import md_parser_pipeline as pipeline

    rows = []
    for measured_value in ("10.0002 MHz", "20.0001 MHz"):
        rows.append({
            "项目名称": "2 输出频率(Output Frequency)",
            "测量值": "2 输出频率(Output Frequency)",
            "数据明细": {
                "频率 (Frequency)": "10 MHz",
                "校准结果 (Calibrated Result)": measured_value,
                "U (k=2)": "0.05 kHz",
            },
            "__normalized_fields": {"measure_value": measured_value},
            "__parameter_contract": {"semantic_target": "unknown"},
            "__parser_meta": {
                "parse_source": "html_table",
                "section_rule": "unknown",
                "source_page": 5,
                "source_table": 1,
                "source_header_units": {
                    "频率 (Frequency)": "MHz",
                    "校准结果 (Calibrated Result)": "MHz",
                    "U (k=2)": "kHz",
                },
            },
        })

    decision = pipeline.ParserFallbackDecision(
        action="suggest",
        section_rule="frequency_accuracy",
        field_bindings={
            "measure_value": "校准结果 (Calibrated Result)",
            "cert_u": "U (k=2)",
        },
        unit_family="frequency",
        confidence=0.96,
        reason="existing result column bound",
    )
    calls = []

    def request(**kwargs):
        calls.append(kwargs)
        return decision

    monkeypatch.setattr(pipeline, "_request_llm_parameter_row_repair", request)
    repaired = pipeline._repair_parameter_rows_with_llm(rows, llm_client=object())

    assert len(calls) == 1
    assert all(row["__parser_meta"]["llm_fallback_applied"] for row in repaired)
    assert repaired[0]["__normalized_fields"]["measure_value"] == "10.0002 MHz"
    assert repaired[1]["__normalized_fields"]["measure_value"] == "20.0001 MHz"
    assert repaired[0]["__normalized_fields"]["cert_u"] == "0.05 kHz"


def test_parameter_row_llm_rejects_non_numeric_value_binding():
    from langchain_app.services import md_parser_pipeline as pipeline

    row = {
        "项目名称": "输出频率", "数据明细": {"结论": "P", "U": "0.1 Hz"},
        "__normalized_fields": {}, "__parser_meta": {},
    }
    decision = pipeline.ParserFallbackDecision(
        action="suggest", section_rule="frequency_accuracy",
        field_bindings={"measure_value": "结论", "cert_u": "U"},
        confidence=0.99,
    )
    result = pipeline._apply_llm_parameter_row_repair(row, decision)
    assert result["__parser_meta"]["llm_fallback_status"] == "invalid_value_binding"
    assert result["__normalized_fields"] == {}
    assert not result["__parser_meta"].get("llm_fallback_applied")


def test_invalid_warning_payload_requires_review(tmp_path):
    from langchain_app.checks.parameter.reporting.batch import _resolve_document_parameter_review_reason

    md_path = tmp_path / "damaged.md"
    md_path.write_text("<!-- TABLE_CELL_WARNINGS_BASE64:not-base64! -->\n", encoding="utf-8")
    result = parse_pipeline_md_to_json(str(md_path))
    assert result["__document_parser_meta"]["table_cell_warnings"] == [{"reason": "warning_metadata_invalid"}]
    assert "人工" in _resolve_document_parameter_review_reason(result, [])


def test_pdf_text_fallback_cannot_produce_automatic_parameter_pass(tmp_path):
    from langchain_app.checks.parameter.reporting.batch import _resolve_document_parameter_review_reason

    md_path = tmp_path / "fallback.md"
    md_path.write_text(
        "<!-- PDF_PARSE_FALLBACK: pymupdf-text -->\n\n"
        "2 输出幅度\n\n端口 测量值 U\n\n(Port) (Value of measurement) (k=2)\n\n(/) (V) (V)\n\n1 3.01 0.12\n",
        encoding="utf-8",
    )
    result = parse_pipeline_md_to_json(str(md_path))
    assert result["__document_parser_meta"]["pdf_text_fallback"] is True
    assert "降级" in _resolve_document_parameter_review_reason(result, [])


def test_parse_whitespace_measurement_table_keeps_numeric_rows(tmp_path):
    """PDF text extraction must not treat numeric data rows as headings."""
    md_path = tmp_path / "sample.md"
    md_path.write_text(
        """2 输出幅度(Output Amplitude)

端口 测量值 U

(Port) (Value of measurement) (k=2)

(/) (V) (V)

1 3.01 0.12
2 3.02 0.12
""",
        encoding="utf-8",
    )

    result = parse_pipeline_md_to_json(str(md_path))
    rows = next(value for value in result.values() if isinstance(value, list))

    assert len(rows) == 2
    assert rows[0]["__normalized_fields"]["measure_value"] == "3.01 V"
    assert rows[1]["__normalized_fields"]["cert_u"] == "0.12 V"


def test_parse_table_to_rows_attaches_units_from_unit_rows():
    table_data = [
        ["通道 (Channel)", "频率 (Frequency)", "灵敏度 (Sensitivity)"],
        ["", "(kHz)", "(mV)"],
        ["1", "100", "4"],
        ["", "(MHz)", "(mV)"],
        ["", "10", "4"],
    ]

    rows = parse_table_to_rows(table_data, "输入灵敏度检查")

    assert rows[0]["数据明细"]["频率 (Frequency)"] == "100 kHz"
    assert rows[0]["数据明细"]["灵敏度 (Sensitivity)"] == "4 mV"
    assert rows[1]["数据明细"]["通道 (Channel)"] == "1"
    assert rows[1]["数据明细"]["频率 (Frequency)"] == "10 MHz"


def test_parse_table_to_rows_splits_embedded_oscillator_section_heading():
    """A merged HTML table must not turn the next section heading into data."""
    table_data = [
        ["频率\n(Frequency)", "测量值\n(Measurement Value)", "U\n(k=2)"],
        ["(MHz)", "(/)", "(/)"],
        ["10", "8.9×10-8", "4.0×10-8"],
        [
            "10 1s频率稳定度(1s Frequency Stability)",
            "10 1s频率稳定度(1s Frequency Stability)",
            "10 1s频率稳定度(1s Frequency Stability)",
        ],
        ["频率", "测量值", "U"],
        ["(Frequency)", "(Measurement Value)", "(k=2)"],
        ["(MHz)", "(/)", "(/)"],
        ["10", "2.5×10-10", "1.0×10-10"],
    ]

    rows = parse_table_to_rows(table_data, "9 相对频率偏差(Relative Frequency Deviation)")

    assert [row["项目名称"] for row in rows] == [
        "9 相对频率偏差(Relative Frequency Deviation)",
        "10 1s频率稳定度(1s Frequency Stability)",
    ]
    assert rows[0]["__normalized_fields"]["condition_value"] == "10 MHz"
    assert rows[0]["__normalized_fields"]["measure_value"] == "8.9×10^-8"
    assert rows[1]["__normalized_fields"]["condition_value"] == "10 MHz"
    assert rows[1]["__normalized_fields"]["measure_value"] == "2.5×10^-10"

    table_data[3] = ["10 1s频率稳定度(1s Frequency Stability)", "", ""]
    rows = parse_table_to_rows(table_data, "9 相对频率偏差(Relative Frequency Deviation)")
    assert [row["项目名称"] for row in rows] == [
        "9 相对频率偏差(Relative Frequency Deviation)",
        "10 1s频率稳定度(1s Frequency Stability)",
    ]
    assert rows[1]["__normalized_fields"]["measure_value"] == "2.5×10^-10"


def test_extracts_explicitly_non_accredited_basis():
    metadata = {}
    extract_certificate_specs(
        "3. 本次校准的技术依据及CNAS认可范围\n"
        "JJF 1471-2014 全球导航卫星系统信号模拟器\n"
        "非CNAS认可范围的技术依据：JJF1922-2021 GNSS导航信号采集回放仪\n"
        "4. 其他说明\n",
        metadata,
    )
    assert metadata["非CNAS认可范围的技术依据"] == ["JJF1922-2021"]
    assert set(metadata["校准依据"]) == {"JJF 1471-2014", "JJF1922-2021"}


def test_parse_table_to_rows_backfills_unit_row_emitted_after_first_data_row():
    """MinerU may emit a unit row after the first period measurement row."""
    rows = parse_table_to_rows(
        [
            ["通道(Channel)", "标准值(Reference)", "指示值(Indicated)", "误差(Error)", "U(k=2)"],
            ["A", "10.0", "9.999999780", "-0.000220", "0.000006"],
            ["", "(μs)", "(μs)", "(ns)", "(ns)"],
            ["", "0.1", "0.1000000002", "0.0000002", "0.0000006"],
            ["", "(ns)", "(ns)", "(ns)", "(ns)"],
            ["", "2.5", "2.50000000", "0.00000000", "0.00000006"],
        ],
        "5 周期测量(Period Measurement)",
    )

    assert rows[0]["数据明细"]["标准值(Reference)"] == "10.0 μs"
    assert rows[0]["数据明细"]["指示值(Indicated)"] == "9.999999780 μs"
    assert rows[0]["数据明细"]["误差(Error)"] == "-0.000220 ns"
    assert rows[0]["数据明细"]["U(k=2)"] == "0.000006 ns"
    assert rows[0]["__parser_meta"]["unit_inherited"] is True


def test_power_linearity_inherits_blank_frequency_and_binds_metric_as_error():
    rows = parse_table_to_rows(
        [
            ["频率(Frequency)", "步进(Step)", "功率线性度(Power Linearity)", "U(k=2)"],
            ["(MHz)", "(dB)", "(dB)", "(dB)"],
            ["1602", "10", "-0.2", "0.1"],
            ["", "20", "0.4", "0.1"],
        ],
        "4 信号回放-功率线性度(Signal Playback-Power Linearity)",
    )

    assert rows[1]["数据明细"]["频率(Frequency)"] == "1602 MHz"
    contract = rows[1]["__parameter_contract"]
    assert contract_source_value(contract, "condition_value") == "1602 MHz"
    assert contract_source_value(contract, "error_value") == "0.4 dB"


def test_header_bound_u_unit_does_not_consume_the_sibling_unit_row_as_data():
    table_data = [
        ["幅度 (Amplitude)", "标称值 (Nominal)", "测量值 (Measurement Value)", "误差 (Error)", "U (k=2) (ns)"],
        ["(V)", "(ns)", "(ns)", "(ns)", "2.4"],
        ["+1", "5", "5.1", "-0.1", "2.4"],
    ]

    rows = parse_table_to_rows(table_data, "单脉冲宽度")

    assert len(rows) == 1
    assert rows[0]["数据明细"]["标称值 (Nominal)"] == "5 ns"
    assert rows[0]["数据明细"]["测量值 (Measurement Value)"] == "5.1 ns"


def test_pulse_time_amplitude_inherits_across_time_units_and_stops_at_the_next_group():
    table_data = [
        ["幅度 (Amplitude)", "标称值 (Nominal)", "测量值 (Measurement Value)", "误差 (Error)", "U (k=2)"],
        ["(V)", "(ns)", "(ns)", "(ns)", "(ns)"],
        ["+1", "20", "20.1", "-0.1", "2.4"],
        ["", "(μs)", "(μs)", "(ns)", "(ns)"],
        ["", "20", "20.001", "-1", "2.4"],
        ["(V)", "(ns)", "(ns)", "(ns)", "(ns)"],
        ["", "10", "10.1", "-0.1", "2.4"],
        ["−1", "20", "20.1", "-0.1", "2.4"],
        ["", "(ms)", "(ms)", "(μs)", "(μs)"],
        ["", "20", "20.001", "-1", "0.003"],
    ]

    rows = parse_table_to_rows(table_data, "3 连续脉冲宽度(Continuous Pulse Width)")
    details = [row["数据明细"] for row in rows]
    assert [detail.get("幅度 (Amplitude)") for detail in details] == ["+1 V", "+1 V", None, "-1 V", "-1 V"]
    assert [detail["标称值 (Nominal)"] for detail in details] == ["20 ns", "20 μs", "10 ns", "20 ns", "20 ms"]
    assert [detail["U (k=2)"] for detail in details] == ["2.4 ns"] * 4 + ["0.003 μs"]
    assert not rows[2]["__parser_meta"].get("pulse_amplitude_header")
    assert all(not contract_source_value(row["__parameter_contract"], "condition_value") for row in rows)

    other_rows = parse_table_to_rows(table_data, "脉冲输出幅度(Pulse Output Amplitude)")
    assert "幅度 (Amplitude)" not in other_rows[1]["数据明细"]


def test_extract_certificate_specs_preserves_parenthesized_jjf_qualifier():
    meta = {}
    extract_certificate_specs(
        "# 2. 本次校准的技术依据(Reference documents)：\n\n"
        "JJF(电子)0029-2019 全球导航卫星系统（GNSS）信号转发器校准规范\n"
        "# 6. 说明\nJJF1059.1-2012《测量不确定度评定与表示》",
        meta,
    )
    assert meta["校准依据"] == ["JJF(电子)0029-2019"]


def test_extract_certificate_specs_stops_at_plain_numbered_heading():
    """普通编号分节时，不能把后续不确定度评定规范作为校准依据。"""
    meta = {}
    extract_certificate_specs(
        "2. 本次校准的技术依据(Reference documents)：\n\n"
        "JJG 238-2018 时间间隔测量仪检定规程\n\n"
        "3. 本次校准所使用的主要测量标准：\n"
        "示波器\n\n"
        "6. 本证书中给出的扩展不确定度依据JJF1059.1-2012评定。",
        meta,
    )
    assert meta["校准依据"] == ["JJG 238-2018"]


def test_repair_markdown_mojibake_before_field_and_section_parsing():
    damaged = "ÒÇÆ÷Ãû³Æ£º Êý×ÖºÁÃë¼Æ\n2 ¼ÆÊ±(Time)\n"

    repaired = _repair_markdown_mojibake(damaged)

    assert "仪器名称： 数字毫秒计" in repaired
    assert "2 计时(Time)" in repaired


def test_extract_meta_generic_repairs_shifted_bilingual_header_values():
    text = """委托单位：
Client
委托方地址：
Address
仪器名称：
Description
型号/规格：
Model/Type
制造商：
Manufacturer
出厂编号：
Serial No.
管理号：
Asset No.
湖南卫导信息科技有限公司
湖南省长沙市高新开发区尖山路39号
GNSS卫星导航信号转发器
ZYRGB-R003
浙江中裕
CSKP-06-0468
/
# 1. 说明
"""
    meta = extract_meta_generic(text)
    assert meta["委托方地址"] == "湖南省长沙市高新开发区尖山路39号"
    assert meta["仪器名称"] == "GNSS卫星导航信号转发器"
    assert meta["型号规格"] == "ZYRGB-R003"
    assert meta["制造商"] == "浙江中裕"
    assert meta["机身号"] == "CSKP-06-0468"


def test_maximum_input_frequency_offset_binds_set_value_as_condition():
    rows = parse_table_to_rows(
        [
            ["设定值", "最大输入频差", "U"],
            ["()", "()", "()"],
            ["1.0×10^-8", "3.2×10^-8", "3.0×10^-8"],
        ],
        "4 最大输入频差(Maximum Input Frequency Offset)",
    )

    row = rows[0]
    assert row["__normalized_fields"]["condition_value"] == "1.0×10^-8"
    assert row["__normalized_fields"]["measure_value"] == "3.2×10^-8"
    assert row["__parameter_contract"]["condition_value"] == "1.0×10^-8"
    assert row["__parameter_contract"]["measure_value"] == "3.2×10^-8"


def test_comparison_uncertainty_uses_sampling_time_as_point_and_metric_as_measurement():
    rows = parse_table_to_rows(
        [
            ["频率 (Frequency)", "取样时间τ (Sampling Time)", "取样时间τ (Sampling Time)", "U"],
            ["(MHz)", "(s)", "()", "()"],
            ["10", "1", "3.5×10^-13", "1.0×10^-13"],
        ],
        "2 比对不确定度 (Comparison Uncertainty)",
    )

    row = rows[0]
    fields = row["__normalized_fields"]
    assert fields["condition_value"] == "10 MHz"
    assert fields["point_value"] == "1 s"
    assert fields["measure_value"] == "3.5×10^-13"
    assert "error_value" not in fields


def test_parse_table_to_rows_keeps_non_numeric_status_without_units():
    table_data = [
        ["通道 (Channel)", "结论 (Pass/Fail)", "U (k=2)"],
        ["", "", "(Hz)"],
        ["1", "P", "0.004"],
    ]

    rows = parse_table_to_rows(table_data, "频率测量误差")

    assert rows[0]["数据明细"]["结论 (Pass/Fail)"] == "P"
    assert rows[0]["数据明细"]["U (k=2)"] == "0.004 Hz"


def test_parse_table_to_rows_does_not_attach_units_to_channel_column():
    table_data = [
        ["通道 (Channel)", "参考值 (Reference)"],
        ["(kHz)", "(kHz)"],
        ["1", "100.000000"],
    ]

    rows = parse_table_to_rows(table_data, "频率测量误差")

    assert rows[0]["数据明细"]["通道 (Channel)"] == "1"
    assert rows[0]["数据明细"]["参考值 (Reference)"] == "100.000000 kHz"


def test_parse_table_to_rows_inherits_nonleading_channel_and_grouped_frequency():
    table_data = [
        [
            "频率(Frequency)",
            "通道(Channel)",
            "标称值(Nominal)",
            "标准值(Reference)",
            "误差(Error)",
            "允许误差(Limit)",
            "结论(Pass/Fail)",
            "U(k=2)",
        ],
        ["(kHz)", "", "(Vp-p)", "(Vp-p)", "(Vp-p)", "(Vp-p)", "", "(Vp-p)"],
        ["1", "CH1", "10.00", "10.076", "-0.076", "±0.202", "P", "0.008"],
        ["", "", "5.00", "5.065", "-0.065", "±0.102", "P", "0.004"],
        ["", "CH2", "3.00", "3.028", "-0.028", "±0.062", "P", "0.002"],
        ["", "", "1.00", "", "-0.005", "±0.022", "P", "0.001"],
    ]

    rows = parse_table_to_rows(table_data, "3 正弦波输出幅度(Sine Wave Amplitude)(50 Ω)")

    assert len(rows) == 4
    assert [row["数据明细"]["通道(Channel)"] for row in rows] == ["CH1", "CH1", "CH2", "CH2"]
    assert [row["数据明细"]["频率(Frequency)"] for row in rows] == ["1 kHz"] * 4
    assert "标准值(Reference)" not in rows[-1]["数据明细"]


def test_parse_table_to_rows_keeps_channel_across_frequency_colspan_rows():
    html = """
    <table>
      <tr>
        <td>通道(Channel)</td><td>频率(Frequency)</td><td>输出幅度(Amplitude)</td>
        <td>平坦度(Flatness)</td><td>U(k=2)</td>
      </tr>
      <tr>
        <td rowspan="3">CH1</td><td>(kHz)</td><td>(mVp-p)</td><td>(dB)</td><td>(dB)</td>
      </tr>
      <tr><td>1</td><td>100</td><td>0.00</td><td>0.02</td></tr>
      <tr><td>25</td><td>100</td><td>0.16</td><td>0.12</td></tr>
      <tr><td colspan="2">(kHz)</td><td>(Vp-p)</td><td>(dB)</td><td>(dB)</td></tr>
      <tr><td colspan="2">1</td><td>5.0</td><td>0.00</td><td>0.02</td></tr>
      <tr><td colspan="2">50</td><td>5.0</td><td>0.01</td><td>0.02</td></tr>
    </table>
    """

    rows = parse_table_to_rows(
        parse_table_cells(html),
        "7 幅度平坦度(Amplitude Flatness)(Sine Wave,50Ω)",
    )

    assert len(rows) == 4
    assert [row["数据明细"]["通道(Channel)"] for row in rows] == ["CH1"] * 4
    assert [row["数据明细"]["频率(Frequency)"] for row in rows] == [
        "1 kHz",
        "25 kHz",
        "1 kHz",
        "50 kHz",
    ]
    assert [row["数据明细"]["输出幅度(Amplitude)"] for row in rows] == [
        "100 mVp-p",
        "100 mVp-p",
        "5.0 Vp-p",
        "5.0 Vp-p",
    ]


def test_parse_table_to_rows_preserves_explicit_numeric_channels():
    table_data = [
        ["通道(Channel)", "频率(Frequency)", "标准值(Reference)", "U(k=2)"],
        ["1", "1", "10.0", "0.1"],
        ["2", "2", "20.0", "0.2"],
    ]

    rows = parse_table_to_rows(table_data, "Frequency Measurement")

    assert [row["数据明细"]["通道(Channel)"] for row in rows] == ["1", "2"]
    assert [row["数据明细"]["频率(Frequency)"] for row in rows] == ["1", "2"]


def test_parse_table_cells_expands_rowspan_and_preserves_column_alignment():
    html = """
    <table>
      <tr><td rowspan="2">1</td><td>100.000000</td><td>100.000000</td></tr>
      <tr><td>10.0000000</td><td>10.0000000</td></tr>
    </table>
    """

    table = parse_table_cells(html)

    assert table == [
        ["1", "100.000000", "100.000000"],
        ["1", "10.0000000", "10.0000000"],
    ]


def test_parse_table_to_rows_skips_unit_rows_with_rowspan_carryover():
    table_data = [
        ["通道 (Channel)", "标准值 (Reference)", "指示值 (Indicated)"],
        ["1", "100.000000", "100.000000"],
        ["1", "(MHz)", "(MHz)"],
        ["1", "10.0000000", "10.0000000"],
    ]

    rows = parse_table_to_rows(table_data, "频率测量误差")

    assert len(rows) == 2
    assert rows[1]["数据明细"]["通道 (Channel)"] == "1"
    assert rows[1]["数据明细"]["标准值 (Reference)"] == "10.0000000 MHz"


def test_parse_table_to_rows_preserves_sampling_time_from_grouped_reference_oscillator_table():
    html = """
    <table>
      <tr><td>频率(Frequency)</td><td colspan="2">取样时间τ(Sampling Time)</td><td>U(k=2)</td></tr>
      <tr><td>(MHz)</td><td>(s)</td><td>()</td><td>()</td></tr>
      <tr><td>10</td><td>1</td><td>3.5×10-13</td><td>1.0×10-13</td></tr>
    </table>
    """

    table_data = parse_table_cells(html)
    rows = parse_table_to_rows(table_data, "2 比对不确定度")

    assert rows[0]["数据明细"]["频率(Frequency) (MHz)"] == "10 MHz"
    assert rows[0]["数据明细"]["取样时间τ(Sampling Time) (s)"] == "1 s"
    assert rows[0]["数据明细"]["取样时间τ(Sampling Time)"] == "3.5×10^-13"
    assert rows[0]["__normalized_fields"]["point_value"] == "1 s"
    assert rows[0]["__normalized_fields"]["measure_value"] == "3.5×10^-13"
    assert "error_value" not in rows[0]["__normalized_fields"]
    assert rows[0]["__parameter_contract"]["item_label"] == "1 s"
    assert rows[0]["__parameter_contract"]["measure_value"] == "3.5×10^-13"


def test_parse_table_to_rows_attaches_ascii_motion_units_from_unit_rows():
    table_data = [
        ["标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "U (k=2)"],
        ["(m/s2)", "(m/s2)", "(m/s2)", "(m/s2)"],
        ["36000", "36000.005", "-0.005", "0.30"],
    ]

    rows = parse_table_to_rows(table_data, "3.3.2 加速度(Accelerated Speed)")

    assert rows[0]["数据明细"]["标称值 (Nominal)"] == "36000 m/s2"
    assert rows[0]["数据明细"]["标准值 (Reference)"] == "36000.005 m/s2"
    assert rows[0]["数据明细"]["误差 (Error)"] == "-0.005 m/s2"
    assert rows[0]["数据明细"]["U (k=2)"] == "0.30 m/s2"


def test_parse_table_to_rows_infers_error_convention_for_generic_rows_with_unrecognized_u_header():
    rows = parse_table_to_rows(
        [
            ["标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "其他信息"],
            ["(m/s2)", "(m/s2)", "(m/s2)", "(m/s2)"],
            ["36000", "36000.003", "-0.003", "0.30"],
            ["-36000", "-36000.000", "0.000", "0.30"],
        ],
        "5.3.2 加速度(Accelerated Speed)",
    )

    assert rows[0]["__parameter_contract"]["row_shape"] == "generic_structured_row"
    for row in rows:
        assert row["__parser_meta"]["nominal_reference_error_convention"] == (
            "reference_plus_error_equals_nominal"
        )
    assert rows[0]["__parser_meta"]["nominal_reference_error_convention_evidence"] == {
        "reference_plus_error_votes": 1,
        "reference_minus_error_votes": 0,
        "eligible_rows": 2,
    }


def test_parse_table_to_rows_recovers_u_k2_value_from_split_rowspan_header():
    rows = parse_table_to_rows(
        [
            ["标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "U (R)", "(k=2)"],
            ["(m/s2)", "(m/s2)", "(m/s2)", "", "(m/s2)"],
            ["36000", "36000.003", "-0.003", "0.30", ""],
            ["-36000", "-36000.000", "0.000", "0.30", ""],
        ],
        "5.3.2 加速度(Accelerated Speed)",
    )

    assert rows[0]["__normalized_fields"]["cert_u"] == "0.30 m/s2"
    assert rows[0]["__parameter_contract"]["cert_u"] == "0.30 m/s2"


def test_parse_table_to_rows_derives_missing_nominal_from_reference_minus_error():
    rows = parse_table_to_rows(
        [
            ["标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "U (k=2)"],
            ["(ms)", "(ms)", "(ms)", "(ms)"],
            ["100.000", "100.002", "0.002", "0.01"],
            ["", "200.002", "0.002", "0.01"],
        ],
        "时间间隔测量(Time Interval Measurement)",
    )

    row = rows[1]
    assert "标称值 (Nominal)" not in row["数据明细"]
    assert row["__normalized_fields"]["nominal_value"] == "200 ms"
    assert row["__parameter_contract"]["nominal_value"] == "200 ms"
    assert row["__parser_meta"]["derived_fields"]["nominal_value"] == "200 ms"
    assert row["__parser_meta"]["derived_fields"]["formula"] == "reference_value - error_value"


def test_parse_table_to_rows_marks_triangle_row_as_out_of_scope():
    rows = parse_table_to_rows(
        [
            ["Nominal", "Reference", "Error", "U (k=2)"],
            ["(ms)", "(ms)", "(ms)", "(ms)"],
            ["1 ▽", "1", "0", "0.1"],
        ],
        "Time Interval Measurement",
    )

    assert rows[0]["__cnas_scope"] == "out_of_scope"
    assert rows[0]["__parser_meta"]["cnas_scope_mark"] == "▽"


def test_parse_table_to_rows_marks_filled_triangle_row_as_out_of_scope():
    rows = parse_table_to_rows(
        [
            ["Nominal", "Reference", "Error", "U (k=2)"],
            ["(ms)", "(ms)", "(ms)", "(ms)"],
            ["1 ▼", "1", "0", "0.1"],
        ],
        "Time Interval Measurement",
    )

    assert rows[0]["__cnas_scope"] == "out_of_scope"
    assert rows[0]["__parser_meta"]["cnas_scope_mark"] == "▽"


def test_parse_table_to_rows_records_one_plus_error_convention_for_the_table():
    rows = parse_table_to_rows(
        [
            ["Nominal", "Reference", "Error", "U (k=2)"],
            ["(s)", "(s)", "(s)", "(s)"],
            ["10.0", "10.02", "-0.02", "0.01"],
            ["30.0", "30.03", "-0.03", "0.01"],
        ],
        "Time",
    )

    assert len(rows) == 2
    for row in rows:
        assert row["__parser_meta"]["nominal_reference_error_convention"] == (
            "reference_plus_error_equals_nominal"
        )
        assert row["__parser_meta"]["nominal_reference_error_convention_evidence"] == {
            "reference_plus_error_votes": 2,
            "reference_minus_error_votes": 0,
            "eligible_rows": 2,
        }


def test_parse_table_to_rows_accepts_zero_error_identity_as_minus_convention():
    rows = parse_table_to_rows(
        [
            ["Nominal", "Reference", "Error", "U (k=2)"],
            ["(次)", "(次)", "(次)", "(次)"],
            ["10", "10", "0", "1"],
            ["5000", "5000", "0", "1"],
        ],
        "Counter Accuracy",
    )

    assert len(rows) == 2
    for row in rows:
        assert row["__parser_meta"]["nominal_reference_error_convention"] == (
            "reference_minus_error_equals_nominal"
        )


def test_parse_table_to_rows_attaches_scope_and_impedance_units_from_contextual_unit_row():
    table_data = [
        ["Channel", "Deflection", "Nominal", "Reference", "Error", "Limit", "Pass/Fail", "U (k=2)"],
        ["CH1", "(mV/div)", "(MΩ)", "(MΩ)", "(kΩ)", "(kΩ)", "", "(kΩ)"],
        ["CH1", "100", "1", "1.0016", "-1.6", "±20.0", "P", "1.2"],
    ]

    rows = parse_table_to_rows(table_data, "Input Impedance")

    details = rows[0]["数据明细"]
    assert details["Channel"] == "CH1"
    assert details["Deflection"] == "100 mV/div"
    assert details["Nominal"] == "1 MΩ"
    assert details["Reference"] == "1.0016 MΩ"
    assert details["Error"] == "-1.6 kΩ"
    assert details["Limit"] == "±20.0 kΩ"
    assert details["U (k=2)"] == "1.2 kΩ"
    assert rows[0]["__parser_meta"]["unit_inherited"] is True
    assert rows[0]["__parser_meta"]["source_header_units"]["Reference"] == "MΩ"


def test_parse_table_to_rows_updates_compound_time_units_between_groups():
    table_data = [
        ["Deflection", "Reference", "Indicated", "Error", "U (k=2)"],
        ["(ns/div)", "(ns)", "(ns)", "(ns)", "(ns)"],
        ["100", "800", "800", "0", "0.1"],
        ["(μs/div)", "(μs)", "(μs)", "(μs)", "(μs)"],
        ["1", "8", "8", "0", "0.001"],
    ]

    rows = parse_table_to_rows(table_data, "Time Base")

    assert rows[0]["数据明细"]["Deflection"] == "100 ns/div"
    assert rows[0]["数据明细"]["Reference"] == "800 ns"
    assert rows[1]["数据明细"]["Deflection"] == "1 μs/div"
    assert rows[1]["数据明细"]["U (k=2)"] == "0.001 μs"


def test_parse_table_to_rows_attaches_composite_minute_second_units_positionally():
    table_data = [
        ["Resolution", "Reference", "Indicated", "Error", "Limit", "Pass/Fail", "U (k=2)"],
        ["(s)", "(s)", "(s)", "(s)", "(s)", "", "(s)"],
        ["0.1", "30.000", "30.1", "0.1", "±0.2", "P", "0.1"],
        ["", "(min)", "(min) (s)", "(s)", "(s)", "", "(s)"],
        ["", "15.00000", "15 0.1", "0.1", "±0.4", "P", "0.1"],
    ]

    rows = parse_table_to_rows(table_data, "Time Interval Measurement")

    assert rows[1]["数据明细"]["Reference"] == "15.00000 min"
    assert rows[1]["数据明细"]["Indicated"] == "15 min 0.1 s"
    assert rows[1]["数据明细"]["Error"] == "0.1 s"
    assert rows[1]["__parser_meta"]["source_header_units"]["Indicated"] == "min s"


def test_parse_table_to_rows_handles_vpp_count_and_full_width_header_units():
    voltage_rows = parse_table_to_rows(
        [
            ["Nominal", "Indicated", "Error"],
            ["(Vp-p)", "(mVp-p)", "(mVp-p)"],
            ["2.5", "2467", "33"],
        ],
        "Amplitude",
    )
    count_rows = parse_table_to_rows(
        [
            ["Reference", "Indicated", "Error", "U (k=2)"],
            ["(次)", "(次)", "(次)", "(次)"],
            ["99", "99", "0", "1"],
        ],
        "Count Accuracy",
    )
    length_rows = parse_table_to_rows(
        [["Reference（mm）", "Error[mm]"], ["1e-6", "2e-8"]],
        "Length Accuracy",
    )

    assert voltage_rows[0]["数据明细"]["Nominal"] == "2.5 Vp-p"
    assert voltage_rows[0]["数据明细"]["Indicated"] == "2467 mVp-p"
    assert count_rows[0]["数据明细"]["Reference"] == "99 次"
    assert count_rows[0]["数据明细"]["U (k=2)"] == "1 次"
    assert length_rows[0]["数据明细"]["Reference（mm）"] == "1e-6 mm"
    assert length_rows[0]["数据明细"]["Error[mm]"] == "2e-8 mm"


def test_unit_recognizer_rejects_labels_and_accepts_extended_engineering_units():
    for unit in ("Vp-p", "mVp-p", "mV/div", "V/div", "ns/div", "MΩ", "kΩ", "mm", "℃", "Pa", "次", "个"):
        assert _is_recognized_unit(unit), unit
    for label in ("k=2", "Reference", "Pass/Fail", "N/A", "/"):
        assert not _is_recognized_unit(label), label


def test_real_scope_input_impedance_rows_keep_units_from_markdown_unit_row():
    result = parse_md_to_json("local_md/1GA26000090-0004.md")
    rows = [
        row
        for row in result["依据参数_中间数据"]
        if row.get("__parameter_contract", {}).get("semantic_target") == "impedance_accuracy"
    ]

    assert rows
    assert all(row["__normalized_fields"]["nominal_value"] == "1 MΩ" for row in rows)
    assert all(row["__normalized_fields"]["reference_value"] == "1.0016 MΩ" for row in rows)
    assert all(row["__normalized_fields"]["error_value"] == "-1.6 kΩ" for row in rows)
    assert all(row["__normalized_fields"]["limit_value"] == "±20.0 kΩ" for row in rows)
    assert all(row["__normalized_fields"]["cert_u"] == "1.2 kΩ" for row in rows)
    assert all(row["__parser_meta"]["unit_inherited"] is True for row in rows)


def test_real_time_interval_sample_keeps_composite_minute_second_value():
    result = parse_md_to_json("local_md/2GB26000944-0004.md")
    rows = [
        row
        for row in result["依据参数_中间数据"]
        if row.get("__parameter_contract", {}).get("semantic_target") == "period_range"
    ]

    assert rows[1]["__normalized_fields"]["reference_value"] == "15.00000 min"
    assert rows[1]["__normalized_fields"]["measure_value"] == "15 min 0.1 s"
    assert rows[1]["__normalized_fields"]["error_value"] == "0.1 s"


def test_consecutive_phase_noise_and_bandwidth_headings_bind_by_table_signature():
    result = parse_md_to_json("local_md/2GB24013527-0009.md")
    rows = result["依据参数_中间数据"]
    phase_noise_rows = [
        row for row in rows
        if row.get("__parameter_contract", {}).get("semantic_target") == "phase_noise"
    ]
    bandwidth_rows = [
        row for row in rows
        if "通道带宽" in str(row.get("项目名称") or row.get("测量值") or "")
    ]

    assert len(phase_noise_rows) == 6
    assert all("dBc/Hz" in str(row["数据明细"]) for row in phase_noise_rows)
    assert len(bandwidth_rows) == 1
    assert "40.0 MHz" in str(bandwidth_rows[0]["数据明细"])
