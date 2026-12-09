from langchain_app.services.md_parser_pipeline import parse_table_to_rows


def test_parse_table_to_rows_skips_channel_and_uk2_subheader_row():
    rows = parse_table_to_rows(
        [
            ["标称值 (Nominal)", "标准值 (Reference)", "标准值 (Reference)", "误差 (Error)", "误差 (Error)", "U (k=2)"],
            ["", "T1", "T2", "T1", "T2", "U\n(k=2)"],
            ["(s)", "(s)", "(s)", "(s)", "(s)", "(s)"],
            ["10", "10.02", "10.03", "-0.02", "-0.03", "0.01"],
            ["20", "20.04", "20.05", "-0.04", "-0.05", "0.01"],
        ],
        "3 时间(Time)-DHC9A",
    )
    assert len(rows) == 4
    assert [
        (
            row["__normalized_fields"]["point_value"],
            row["__normalized_fields"]["nominal_value"],
            row["__normalized_fields"]["reference_value"],
            row["__normalized_fields"]["error_value"],
        )
        for row in rows
    ] == [
        ("T1", "10 s", "10.02 s", "-0.02 s"),
        ("T2", "10 s", "10.03 s", "-0.03 s"),
        ("T1", "20 s", "20.04 s", "-0.04 s"),
        ("T2", "20 s", "20.05 s", "-0.05 s"),
    ]
    assert rows[0]["__parameter_contract"]["source_headers"]["reference_value"] == "标准值 (Reference) T1 (s)"
    assert rows[1]["__parameter_contract"]["source_headers"]["reference_value"] == "标准值 (Reference) T2 (s)"
    assert rows[1]["__parser_meta"]["parallel_channel_evidence"]["error_value"] == {
        "header": "误差 (Error) T2 (s)",
        "value": "-0.03 s",
    }
    assert rows[0]["__parser_meta"]["nominal_reference_error_convention"] == "reference_plus_error_equals_nominal"


def test_parse_table_to_rows_marks_non_linear_db_tables():
    rows = parse_table_to_rows(
        [
            ["标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "U (k=2)"],
            ["(dBm)", "(dBm)", "(dB)", "(dB)"],
            ["-60", "-60.12", "0.12", "0.20"],
            ["-80", "-80.03", "0.03", "0.30"],
        ],
        "3.2.2 功率准确度(Power Accuracy)",
    )
    assert len(rows) == 2
    assert rows[0]["__parser_meta"]["nominal_reference_error_convention"] == "not_applicable_non_linear_unit"
