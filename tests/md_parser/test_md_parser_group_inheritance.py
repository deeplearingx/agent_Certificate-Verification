from md_parser_no_llm import parse_table_to_rows


def test_inherits_wavelength_group_dimension_across_measurement_rows():
    table_data = [
        ["波长 (Wavelength)", "标准值 (Reference)", "指示值 (Indicated)", "U (k=2)"],
        ["(μm)", "(dBm)", "(dBm)", "(dB)"],
        ["1.55", "0.000", "-0.69", "0.03"],
        ["", "-10.000", "-10.66", "0.03"],
        ["1.31", "0.000", "-0.70", "0.03"],
        ["", "-10.000", "-10.70", "0.03"],
    ]

    rows = parse_table_to_rows(table_data, "功率测量线性")

    assert [row["数据明细"]["波长 (Wavelength)"] for row in rows] == [
        "1.55 μm",
        "1.55 μm",
        "1.31 μm",
        "1.31 μm",
    ]


def test_inherits_range_group_dimension_across_nominal_points():
    table_data = [
        ["量程 (Range)", "标称值 (Nominal)", "标准值 (Reference)", "U (k=2)"],
        ["", "(s)", "(s)", "(s)"],
        ["0.01ms~9.99999s", "0.001", "0.00099", "0.00001"],
        ["", "9.9", "9.90000", "0.00001"],
        ["0.1ms~99.9999s", "0.001", "0.0010", "0.0001"],
        ["", "80", "80.0000", "0.0001"],
    ]

    rows = parse_table_to_rows(table_data, "计时(Time)")

    assert [row["数据明细"]["量程 (Range)"] for row in rows] == [
        "0.01ms~9.99999s",
        "0.01ms~9.99999s",
        "0.1ms~99.9999s",
        "0.1ms~99.9999s",
    ]


def test_inherits_frequency_without_requiring_channel_column():
    table_data = [
        ["输出频率 (Frequency)", "短期频率稳定度 (Short-Term)", "U (k=2)"],
        ["(MHz)", "", ""],
        ["10", "1.8×10-11", "2.4×10-12"],
        ["", "2.5×10-12", "2.4×10-12"],
        ["5", "2.4×10-11", "2.4×10-12"],
        ["", "2.5×10-12", "2.4×10-12"],
    ]

    rows = parse_table_to_rows(table_data, "短期频率稳定度")

    assert [row["数据明细"]["输出频率 (Frequency)"] for row in rows] == [
        "10 MHz",
        "10 MHz",
        "5 MHz",
        "5 MHz",
    ]


def test_inherits_proven_unnamed_leading_group_with_frequency():
    table_data = [
        ["", "频率(Frequency)", "偏置(offset)", "标准值(Reference)", "U(k=2)"],
        ["", "(MHz)", "(kHz)", "(dBc/Hz)", "(dB)"],
        ["BD-B1", "1561.098", "1", "-65.4", "1.0"],
        ["", "", "10", "-70.5", "1.0"],
        ["GPS-L1", "1575.42", "1", "-65.2", "1.0"],
        ["", "", "10", "-70.3", "1.0"],
    ]

    rows = parse_table_to_rows(table_data, "相位噪声(Phase Noise)")

    assert [row["数据明细"]["列1"] for row in rows] == ["BD-B1", "BD-B1", "GPS-L1", "GPS-L1"]
    assert [row["数据明细"]["频率(Frequency)"] for row in rows] == [
        "1561.098 MHz",
        "1561.098 MHz",
        "1575.42 MHz",
        "1575.42 MHz",
    ]


def test_does_not_inherit_measurement_or_result_columns():
    table_data = [
        ["带宽(Bandwidth)", "标准值 (Reference)", "误差 (Error)", "结论 (Pass/Fail)", "U (k=2)"],
        ["(MHz)", "(MHz)", "(MHz)", "", "(MHz)"],
        ["10", "10.1", "-0.1", "P", "0.2"],
        ["", "", "", "P", "0.2"],
    ]

    rows = parse_table_to_rows(table_data, "频带宽度")

    assert len(rows) == 2
    assert "带宽(Bandwidth)" not in rows[1]["数据明细"]
    assert "标准值 (Reference)" not in rows[1]["数据明细"]
    assert "误差 (Error)" not in rows[1]["数据明细"]


def test_does_not_inherit_ambiguous_unnamed_column_with_single_anchor():
    table_data = [
        ["", "标准值 (Reference)", "U (k=2)"],
        ["", "(dBm)", "(dB)"],
        ["upper", "13.80", "0.20"],
        ["", "-23.55", "0.20"],
    ]

    rows = parse_table_to_rows(table_data, "功率准确度")

    assert rows[0]["数据明细"]["列1"] == "upper"
    assert "列1" not in rows[1]["数据明细"]


def test_does_not_treat_footer_blank_as_unnamed_group_pattern():
    table_data = [
        ["", "测量值 (Reference)", "U (k=2)"],
        ["point-a", "61", "1"],
        ["point-b", "76", "1"],
        ["备注:", "环境温度(℃):", "22~22.5"],
        ["", "相对湿度(%):", "42"],
    ]

    rows = parse_table_to_rows(table_data, "动态范围")

    assert rows[-2]["数据明细"]["列1"] == "备注:"
    assert "列1" not in rows[-1]["数据明细"]
