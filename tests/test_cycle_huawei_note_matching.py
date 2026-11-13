# -*- coding: utf-8 -*-
from langchain_app.checks.cycle import (
    _basis_matches,
    _cycle_entry_matches_note,
)
from langchain_app.checks.basic_reference_match import model_matches


def test_models_with_same_numeric_prefix_are_not_interchangeable():
    assert not model_matches("OLP15", "OLP1")
    assert not model_matches("OLP1", "OLP15")
    assert model_matches("OLP15 Model/Type", "OLP15")
    assert model_matches("OLP15", "OLP15/OLP18")


def test_basis_match_ignores_year_suffix():
    assert _basis_matches("JJG 965-2013 通信用光功率计检定规程", "JJG 965")
    assert _basis_matches("JJG965", "JJG 965-2013")
    assert not _basis_matches("JJG 840-2015", "JJG 965-2013")
    assert not _basis_matches("JJF1019-2021", "JJF(浙)1019-2008")
    assert _basis_matches("JJF（浙）1019-2008", "JJF(浙)1019")


def test_huawei_note_model_and_basis_must_both_match():
    entry = {
        "仪器名称": "光功率计",
        "型号规格": "OLP-15",
        "依据": "JJG 965-2013 通信用光功率计检定规程",
        "建议校准周期": "2年",
        "备注": "字段：型号且依据",
    }

    assert _cycle_entry_matches_note(
        entry,
        instrument_name="光功率计",
        model_name="OLP-15",
        criterion="JJG 965",
    )
    assert not _cycle_entry_matches_note(
        entry,
        instrument_name="函数信号发生器Description",
        model_name="DG1022UModel/Type",
        criterion="JJG 840-2015",
    )


def test_note_basis_only_matches_same_standard_code():
    entry = {
        "仪器名称": "塞尺",
        "型号规格": "所有型号",
        "依据": "JJG 62-2017 塞尺检定规程",
        "建议校准周期": "0.5年",
        "备注": "字段：依据",
    }

    assert _cycle_entry_matches_note(
        entry,
        instrument_name="塞尺",
        model_name="任意型号",
        criterion="JJG 62",
    )
    assert not _cycle_entry_matches_note(
        entry,
        instrument_name="函数信号发生器",
        model_name="DG1022U",
        criterion="JJG 840-2015",
    )


def test_general_cycle_note_basis_uses_basis_not_vector_similarity():
    entry = {
        "仪器名称": "光功率计",
        "依据": "JJG 965-2013 通信用光功率计检定规程",
        "建议校准周期": "1年",
        "备注": "字段：依据",
    }

    assert _cycle_entry_matches_note(
        entry,
        instrument_name="不相关仪器",
        model_name="不相关型号",
        criterion="JJG 965",
    )
    assert not _cycle_entry_matches_note(
        entry,
        instrument_name="光功率计",
        model_name="OLP-15",
        criterion="JJG 840-2015",
    )
