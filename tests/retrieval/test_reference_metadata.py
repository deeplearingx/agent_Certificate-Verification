from langchain_app.retrieval.reference_metadata import normalize_reference_metadata


def test_existing_temperature_row_preserves_requirements_and_instrument():
    metadata = {"依据": "JJG965-2013", "温度": "18℃～28℃", "相对湿度": "≤75%",
                "Unnamed: 6": "温度变化不超过±1℃", "备注": "字段：依据"}
    result = normalize_reference_metadata(metadata, "光功率计")
    assert result["仪器名称"] == "光功率计"
    assert result["FILE_CODE"] == "JJG965-2013"
    assert result["温度要求"] == "18℃～28℃"
    assert result["相对湿度要求"] == "≤75%"
    assert result["最大温度变化范围"] == "温度变化不超过±1℃"
    assert "仪器名称" not in metadata  # no mutation of stored source data


def test_canonical_columns_take_priority_and_arbitrary_prose_is_not_a_name():
    result = normalize_reference_metadata({"温度要求": "20±5℃", "温度": "18~28℃",
                                           "Unnamed: 6": "其他说明"},
                                          "依据 JJG965，温度要求 18~28℃")
    assert result["温度要求"] == "20±5℃"
    assert result["仪器名称"] == ""
    assert result["最大温度变化范围"] == ""


def test_labeled_document_and_model_alias():
    result = normalize_reference_metadata({"型号": "OLP15", "NOTE": "字段：型号"},
                                          "仪器名称 光功率计，依据 JJG965")
    assert result["仪器名称"] == "光功率计"
    assert result["型号规格"] == "OLP15"
    assert result["备注"] == "字段：型号"
