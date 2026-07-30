from md_parser_no_llm import parse_md_to_json, parse_table_cells, parse_table_to_rows
from langchain_app.services.md_parser_pipeline import _is_recognized_unit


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
    assert rows[0]["__normalized_fields"]["error_value"] == "3.5×10^-13"
    assert rows[0]["__parameter_contract"]["item_label"] == "1 s"
    assert rows[0]["__parameter_contract"]["error_value"] == "3.5×10^-13"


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
