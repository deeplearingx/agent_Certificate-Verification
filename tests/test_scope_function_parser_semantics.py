from pathlib import Path

from langchain_app.services.md_parser_pipeline import parse_md_to_json, parse_table_to_rows


def _write_scope_function_sample(tmp_path: Path) -> Path:
    md_path = tmp_path / "scope_function_sample.md"
    md_path.write_text(
        """
# 校准证书
证书编号：TEST-JJG840
仪器名称：函数信号发生器
校准依据：JJG 840-2015

2 输出频率(Output Frequency)

<table><tr><td>功能(Function)</td><td>标称值(Nominal)</td><td>标准值(Reference)</td><td>误差(Error)</td><td>允许误差(Limit)</td><td>结论(Pass/Fail)</td><td>U(k=2)</td></tr><tr><td></td><td>(MHz)</td><td>(MHz)</td><td>(kHz)</td><td>(kHz)</td><td></td><td>(kHz)</td></tr><tr><td>Sine Wave</td><td>120</td><td>119.99988</td><td>0.12</td><td>±0.24</td><td>P</td><td>0.04</td></tr><tr><td></td><td>50</td><td>49.99995</td><td>0.05</td><td>±0.10</td><td>P</td><td>0.02</td></tr></table>

3 正弦波输出幅度(Sine Wave Amplitude)(50Ω)

<table><tr><td>频率(Frequency)</td><td>通道(Channel)</td><td>标称值(Nominal)</td><td>标准值(Reference)</td><td>误差(Error)</td><td>允许误差(Limit)</td><td>结论(Pass/Fail)</td><td>U(k=2)</td></tr><tr><td>(kHz)</td><td></td><td>(Vp-p)</td><td>(Vp-p)</td><td>(Vp-p)</td><td>(Vp-p)</td><td></td><td>(Vp-p)</td></tr><tr><td>1</td><td>CH1</td><td>10.0</td><td>10.076</td><td>-0.076</td><td>±0.202</td><td>P</td><td>0.008</td></tr><tr><td></td><td></td><td>1.0</td><td>1.004</td><td>-0.004</td><td>±0.022</td><td>P</td><td>0.001</td></tr><tr><td></td><td>CH2</td><td>3.0</td><td>3.028</td><td>-0.028</td><td>±0.062</td><td>P</td><td>0.002</td></tr><tr><td></td><td></td><td>1.0</td><td>1.005</td><td>-0.005</td><td>±0.022</td><td>P</td><td>0.001</td></tr></table>

7 幅度平坦度(Amplitude Flatness)(Sine Wave,50Ω)

<table><tr><td>通道(Channel)</td><td>频率(Frequency)</td><td>输出幅度(Amplitude)</td><td>平坦度(Flatness)</td><td>允许范围(Limit)</td><td>结论(Pass/Fail)</td><td>U(k=2)</td></tr><tr><td rowspan="3">CH1</td><td>(kHz)</td><td>(mVp-p)</td><td>(dB)</td><td>(dB)</td><td></td><td>(dB)</td></tr><tr><td>1</td><td>100</td><td>0.00</td><td>(Ref.)</td><td>---</td><td></td></tr><tr><td>50</td><td>100</td><td>-0.01</td><td></td><td></td><td>0.02</td></tr><tr><td colspan="2">(MHz)</td><td>(Vp-p)</td><td>(dB)</td><td>(dB)</td><td></td><td>(dB)</td></tr><tr><td colspan="2">8</td><td>5.0</td><td>-0.04</td><td>±0.30</td><td>P</td><td>0.12</td></tr></table>

8 方波上升时间(Square Wave Rise Time) (50Ω、最大输出电压)

<table><tr><td></td><td>频率(Frequency)</td><td>通道(Channel)</td><td>标准值(Reference)</td><td>U(k=2)</td></tr><tr><td></td><td>(MHz)</td><td></td><td>(ns)</td><td>(ns)</td></tr><tr><td>上升时间</td><td>1</td><td>CH1</td><td>9.0</td><td>0.3</td></tr><tr><td></td><td></td><td>CH2</td><td>9.4</td><td>0.3</td></tr><tr><td></td><td>(MHz)</td><td></td><td>(%)</td><td>(%)</td></tr><tr><td>过冲</td><td>1</td><td>CH1</td><td>2.0</td><td>0.5</td></tr><tr><td></td><td></td><td>CH2</td><td>2.4</td><td>0.5</td></tr></table>

9 脉冲波占空比(Pulse Wave Duty Cycle)(50Ω、10Vpp)

<table><tr><td>通道(Channel)</td><td>频率(Frequency)</td><td>标称值(Nominal)</td><td>标准值(Reference)</td><td>误差(Error)</td><td>U(k=2)</td></tr><tr><td></td><td>(kHz)</td><td>(%)</td><td>(%)</td><td>(%)</td><td>(%)</td></tr><tr><td>CH1</td><td>100.00</td><td>50</td><td>50.00</td><td>0.00</td><td>0.12</td></tr><tr><td></td><td></td><td>20</td><td>20.00</td><td>0.00</td><td>0.12</td></tr></table>
""".strip(),
        encoding="utf-8",
    )
    return md_path


def test_scope_function_output_frequency_binds_reference_as_measure(tmp_path):
    result = parse_md_to_json(str(_write_scope_function_sample(tmp_path)))
    rows = [
        row
        for row in result["依据参数_中间数据"]
        if "输出频率" in row["项目名称"]
    ]

    assert len(rows) == 2
    assert {row["__parameter_contract"]["semantic_target"] for row in rows} == {
        "frequency_accuracy"
    }
    assert {row["__parameter_contract"]["semantic_subtype"] for row in rows} == {
        "output_frequency"
    }
    assert [row["__parameter_contract"]["nominal_value"] for row in rows] == [
        "120 MHz",
        "50 MHz",
    ]
    assert [row["__parameter_contract"]["reference_value"] for row in rows] == [
        "119.99988 MHz",
        "49.99995 MHz",
    ]
    assert all(
        row["__normalized_fields"]["measure_value"]
        == row["__normalized_fields"]["reference_value"]
        == row["__parameter_contract"]["measure_value"]
        for row in rows
    )


def test_scope_function_parser_keeps_flatness_separate_from_amplitude(tmp_path):
    result = parse_md_to_json(str(_write_scope_function_sample(tmp_path)))
    rows = result["依据参数_中间数据"]

    amplitude = next(row for row in rows if "正弦波输出幅度" in row["项目名称"])
    assert amplitude["__parameter_contract"]["semantic_target"] == "power_accuracy"

    flatness_rows = [row for row in rows if "幅度平坦度" in row["项目名称"]]
    assert len(flatness_rows) == 3
    assert {row["__parameter_contract"]["semantic_target"] for row in flatness_rows} == {
        "amplitude_flatness"
    }
    assert [row["__normalized_fields"]["measure_value"] for row in flatness_rows] == [
        "0.00 dB",
        "-0.01 dB",
        "-0.04 dB",
    ]
    assert [row["__parameter_contract"]["condition_value"] for row in flatness_rows] == [
        "1 kHz",
        "50 kHz",
        "8 MHz",
    ]
    assert flatness_rows[-1]["__normalized_fields"]["point_value"] == "CH1"
    assert flatness_rows[-1]["__normalized_fields"]["setting_value"] == "5.0 Vp-p"


def test_scope_function_parser_forward_fills_non_first_channel_column(tmp_path):
    result = parse_md_to_json(str(_write_scope_function_sample(tmp_path)))
    rows = [
        row
        for row in result["依据参数_中间数据"]
        if "正弦波输出幅度" in row["项目名称"]
    ]

    assert [row["__normalized_fields"]["point_value"] for row in rows] == [
        "CH1",
        "CH1",
        "CH2",
        "CH2",
    ]
    assert [row["__parameter_contract"]["item_label"] for row in rows] == [
        "CH1",
        "CH1",
        "CH2",
        "CH2",
    ]
    assert all(not row["__parser_meta"].get("deterministic_repairs") for row in rows)


def test_scope_function_parser_splits_rise_time_and_overshoot_subitems(tmp_path):
    result = parse_md_to_json(str(_write_scope_function_sample(tmp_path)))
    rows = [
        row
        for row in result["依据参数_中间数据"]
        if "方波上升时间" in row["项目名称"]
    ]

    assert [row["__parameter_contract"]["semantic_target"] for row in rows] == [
        "rise_time",
        "rise_time",
        "overshoot",
        "overshoot",
    ]
    assert [row["__normalized_fields"]["measure_value"] for row in rows] == [
        "9.0 ns",
        "9.4 ns",
        "2.0 %",
        "2.4 %",
    ]
    assert {row["__parameter_contract"]["condition_value"] for row in rows} == {"1 MHz"}
    assert [row["__parameter_contract"]["unit_family"] for row in rows] == [
        "time",
        "time",
        "ratio",
        "ratio",
    ]
    assert [row["__parameter_contract"]["item_label"] for row in rows] == [
        "CH1",
        "CH2",
        "CH1",
        "CH2",
    ]


def test_scope_function_parser_keeps_duty_cycle_out_of_period_accuracy(tmp_path):
    result = parse_md_to_json(str(_write_scope_function_sample(tmp_path)))
    rows = [row for row in result["依据参数_中间数据"] if "占空比" in row["项目名称"]]

    assert len(rows) == 2
    assert {row["__parameter_contract"]["semantic_target"] for row in rows} == {"duty_cycle"}
    assert [row["__normalized_fields"]["measure_value"] for row in rows] == [
        "50.00 %",
        "20.00 %",
    ]
    assert {row["__parameter_contract"]["condition_value"] for row in rows} == {"100.00 kHz"}
    assert {row["__parameter_contract"]["unit_family"] for row in rows} == {"ratio"}


def test_scope_function_impedance_layout_drops_unit_row_and_repairs_shifted_values():
    rows = parse_table_to_rows(
        [
            [
                "通道(Channel)",
                "输出电阻(Impedance)",
                "标称值(Nominal)",
                "标准值(Reference)",
                "误差(Error)",
                "允许误差(Limit)",
                "结论(Pass/Fail)",
                "U(k=2)",
            ],
            ["CH2", "50 Ω", "(Vp-p)", "(Vp-p)", "(Vp-p)", "(Vp-p)", "", "(Vp-p)"],
            ["High Z", "High Z", "20.000", "19.926", "0.074", "±0.201", "P", "0.010"],
            ["CH2", "High Z", "19.979", "0.021", "±0.201", "P", "0.010", "0.003"],
        ],
        "3 正弦波输出幅度(Sine Wave Amplitude)(at 1kHz)(Cont'd)",
    )

    assert len(rows) == 2
    assert {row["项目名称"] for row in rows} == {
        "3 正弦波输出幅度(Sine Wave Amplitude)(at 1kHz)"
    }
    assert [row["__parameter_contract"]["item_label"] for row in rows] == ["CH2", "CH2"]
    assert {row["__parameter_contract"]["condition_axis"] for row in rows} == {
        "carrier_frequency"
    }
    assert {row["__parameter_contract"]["condition_value"] for row in rows} == {"1 kHz"}
    assert {row["__normalized_fields"]["setting_value"] for row in rows} == {"High Z"}
    assert rows[0]["__parameter_contract"]["measure_value"] == "19.926 Vp-p"
    assert rows[1]["__parameter_contract"]["nominal_value"] == "20.000 Vp-p"
    assert rows[1]["__parameter_contract"]["reference_value"] == "19.979 Vp-p"
    assert rows[1]["__parameter_contract"]["error_value"] == "0.021 Vp-p"
    assert rows[1]["__parameter_contract"]["limit_value"] == "±0.201 Vp-p"
    assert rows[1]["__parameter_contract"]["cert_u"] == "0.010 Vp-p"
    assert "scope_voltage_amplitude_left_shift" in rows[1]["__parser_meta"][
        "deterministic_repairs"
    ]


def test_scope_function_flatness_infers_only_proven_unnamed_limit_and_result_columns():
    rows = parse_table_to_rows(
        [
            [
                "通道(Channel)",
                "频率(Frequency)",
                "输出幅度(Amplitude)",
                "平坦度(Flatness)",
                "",
                "",
                "U(k=2)",
            ],
            ["", "(kHz)", "(mVp-p)", "(dB)", "", "", "(dB)"],
            ["CH1", "1", "100", "0.00", "(Ref.)", "", "0.02"],
            ["", "(kHz)", "(Vp-p)", "(dB)", "(dB)", "", "(dB)"],
            ["", "50", "4.0", "0.01", "±0.10", "P", "0.02"],
        ],
        "7 幅度平坦度(Amplitude Flatness)(50Ω)(Sine Wave)(Cont'd)",
    )

    assert len(rows) == 2
    assert {row["项目名称"] for row in rows} == {
        "7 幅度平坦度(Amplitude Flatness)(50Ω)(Sine Wave)"
    }
    assert rows[1]["__normalized_fields"]["point_value"] == "CH1"
    assert rows[1]["__normalized_fields"]["setting_value"] == "4.0 Vp-p"
    assert rows[1]["__normalized_fields"]["limit_value"] == "±0.10 dB"
    assert rows[1]["__normalized_fields"]["result_flag"] == "P"


def test_scope_function_grouped_percent_transition_and_duty_ocr_consistency_repair():
    grouped_rows = parse_table_to_rows(
        [
            [
                "",
                "频率(Frequency) (MHz)",
                "通道(Channel)",
                "标准值(Reference) (ns)",
                "允许误差(Limit) (ns)",
                "结论(Pass/Fail) (ns)",
                "U(k=2) (ns)",
            ],
            ["上升时间", "1", "CH1", "2.6", "≤4", "P", "0.1"],
            ["上升时间", "1", "CH2", "(%)", "(%)", "", "(%)"],
            ["过冲", "1", "CH1", "2.4", "<4", "P", "0.5"],
        ],
        "8 方波上升时间(Square Wave Rise Time) (50Ω, 10Vpp)",
    )
    assert len(grouped_rows) == 2
    assert grouped_rows[0]["__parameter_contract"]["measure_value"] == "2.6 ns"
    assert grouped_rows[1]["__parameter_contract"]["measure_value"] == "2.4 %"
    assert grouped_rows[1]["__parameter_contract"]["limit_value"] == "<4 %"
    assert grouped_rows[1]["__parameter_contract"]["cert_u"] == "0.5 %"

    duty_rows = parse_table_to_rows(
        [
            [
                "通道(Channel)",
                "频率(Frequency)",
                "标称值(Nominal)",
                "标准值(Reference)",
                "误差(Error)",
                "U(k=2)",
            ],
            ["CH2", "(kHz)", "(%)", "(%)", "(%)", "(%)"],
            ["CH1", "100.00", "50", "50.00", "0.00", "0.12"],
            ["CH1", "100.00", "20", "20.00", "0.00", "0.12"],
            ["CH2", "100.00", "90", "80.00", "0.00", "0.12"],
        ],
        "8 脉冲波占空比(Pulse Wave Duty Cycle)(50Ω、10Vpp)",
    )
    assert len(duty_rows) == 3
    assert duty_rows[-1]["__parameter_contract"]["reference_value"] == "90.00 %"
    assert duty_rows[-1]["__parameter_contract"]["measure_value"] == "90.00 %"
    assert duty_rows[-1]["__parser_meta"]["deterministic_repairs"] == (
        "scope_duty_cycle_zero_error_reference",
    )
