from pathlib import Path

from langchain_app.checks.parameter.knowledge import selector as selector_module
from langchain_app.checks.parameter.knowledge import semantic as semantic_module
from langchain_app.services.md_parser_pipeline import parse_md_to_json


SAMPLE_PATH = Path(
    "local_md/02addaf9-dc44-4fb9-b1a9-74d1c758572a_1GA26001622-0012.md"
)


def _sine_amplitude_rows():
    result = parse_md_to_json(str(SAMPLE_PATH))
    return [
        row
        for row in result["依据参数_中间数据"]
        if "Sine Wave Amplitude" in row["项目名称"]
    ]


def test_cnas_amplitude_maps_to_voltage_amplitude_subtype():
    capability = semantic_module.infer_kb_capability(
        {
            "file_code": "JJG 840-2015",
            "measured": "幅度",
            "measure_range_text": "100mV～100V",
            "u_text": "Urel=0.05%",
        }
    )

    assert capability.capability_target == "power_accuracy"
    assert capability.semantic_subtype == "voltage_amplitude"
    assert capability.primary_quantity == "voltage_amplitude"
    assert capability.result_quantity == "voltage_amplitude"
    assert capability.unit_family == "voltage_power"


def test_cnas_amplitude_maps_by_function_generator_instrument_name_without_basis_code():
    capability = semantic_module.infer_kb_capability(
        {
            "measured": "幅度",
            "measure_range_text": "10mV～100mV",
            "u_text": "Urel=0.1%",
            "仪器名称": "*函数信号发生器",
        }
    )

    assert capability.capability_target == "power_accuracy"
    assert capability.semantic_subtype == "voltage_amplitude"


def test_generic_amplitude_outside_function_generator_is_not_voltage_amplitude():
    capability = semantic_module.infer_kb_capability(
        {
            "file_code": "JJF 9999",
            "measured": "幅度",
            "measure_range_text": "1%～100%",
            "u_text": "Urel=1%",
            "仪器名称": "调制度测量仪",
        }
    )

    assert capability.semantic_subtype != "voltage_amplitude"
    assert capability.primary_quantity != "voltage_amplitude"


def test_amplitude_flatness_is_not_mapped_to_voltage_amplitude():
    capability = semantic_module.infer_kb_capability(
        {
            "file_code": "JJG 840",
            "measured": "幅度平坦度",
            "measure_range_text": "1kHz～100MHz",
            "u_text": "U=0.1dB",
            "仪器名称": "*函数信号发生器",
        }
    )

    assert capability.capability_target == "amplitude_flatness"
    assert capability.semantic_subtype != "voltage_amplitude"


def test_dc_offset_is_not_mapped_to_voltage_amplitude():
    capability = semantic_module.infer_kb_capability(
        {
            "file_code": "JJG 840",
            "measured": "直流偏置",
            "measure_range_text": "10mV～100mV",
            "u_text": "Urel=0.050%",
            "仪器名称": "*函数信号发生器",
        }
    )

    assert capability.semantic_subtype != "voltage_amplitude"
    assert capability.primary_quantity != "voltage_amplitude"


def test_real_function_generator_amplitude_rows_bind_frequency_as_condition():
    rows = _sine_amplitude_rows()

    assert len(rows) == 9
    for row in rows:
        normalized = row["__normalized_fields"]
        contract = row["__parameter_contract"]
        assert normalized["measure_value"] == normalized["reference_value"]
        assert contract["semantic_target"] == "power_accuracy"
        assert contract["semantic_subtype"] == "voltage_amplitude"
        assert contract["condition_axis"] == "carrier_frequency"
        assert contract["condition_value"] == "1 kHz"
        assert contract["measure_value"] == contract["reference_value"]
        assert contract["unit_family"] == "voltage_power"


def test_all_real_output_amplitude_waveforms_bind_reference_and_vpp_units():
    result = parse_md_to_json(str(SAMPLE_PATH))
    rows = [
        row
        for row in result["依据参数_中间数据"]
        if row["__parameter_contract"].get("semantic_subtype") == "voltage_amplitude"
    ]

    assert len(rows) == 27
    for row in rows:
        contract = row["__parameter_contract"]
        assert contract["condition_value"] == "1 kHz"
        assert contract["measure_value"] == contract["reference_value"]
        assert "Vp-p" in contract["reference_value"]
        assert contract["unit_family"] == "voltage_power"


def test_voltage_amplitude_selector_chooses_matching_cnas_range():
    rows = _sine_amplitude_rows()
    kb_entries = [
        {
            "file_code": "JJG 840-2015",
            "measured": "幅度",
            "measure_range_text": "10mV～100mV",
            "u_text": "Urel=0.1%",
        },
        {
            "file_code": "JJG 840-2015",
            "measured": "幅度",
            "measure_range_text": "100mV～100V",
            "u_text": "Urel=0.05%",
        },
    ]

    selected_ranges = []
    for row in (rows[0], rows[4]):
        normalized = row["__normalized_fields"]
        cert_point, param_semantic = selector_module.normalize_cert_point(
            basis_code="JJG 840-2015",
            section_label=row["项目名称"],
            param_name=row["项目名称"],
            point_text="",
            cert_u=normalized["cert_u"],
            measure_value=normalized["measure_value"],
            reference_value=normalized["reference_value"],
            error_value=normalized["error_value"],
            point_value=normalized.get("point_value", ""),
            parameter_contract=row["__parameter_contract"],
            parser_meta=row["__parser_meta"],
        )
        outcome = selector_module.select_kb_candidates(
            cert_point,
            param_semantic,
            kb_entries,
        )
        assert outcome.selected_candidate is not None
        selected_ranges.append(outcome.selected_candidate.source["measure_range_text"])

    assert selected_ranges == ["100mV～100V", "10mV～100mV"]


def test_voltage_amplitude_boundary_prefers_narrower_conservative_range():
    row = _sine_amplitude_rows()[0]
    contract = {
        **row["__parameter_contract"],
        "nominal_value": "100 mVp-p",
        "reference_value": "100 mVp-p",
        "measure_value": "100 mVp-p",
        "error_value": "0 mVp-p",
        "cert_u": "0.1 mVp-p",
    }
    cert_point, param_semantic = selector_module.normalize_cert_point(
        basis_code="JJG 840-2015",
        section_label=row["项目名称"],
        param_name=row["项目名称"],
        point_text="",
        cert_u="0.1 mVp-p",
        measure_value="100 mVp-p",
        reference_value="100 mVp-p",
        error_value="0 mVp-p",
        point_value="CH1",
        parameter_contract=contract,
        parser_meta=row["__parser_meta"],
    )
    outcome = selector_module.select_kb_candidates(
        cert_point,
        param_semantic,
        [
            {
                "file_code": "JJG 840-2015",
                "measured": "幅度",
                "measure_range_text": "10mV～100mV",
                "u_text": "Urel=0.1%",
            },
            {
                "file_code": "JJG 840-2015",
                "measured": "幅度",
                "measure_range_text": "100mV～100V",
                "u_text": "Urel=0.05%",
            },
        ],
    )

    assert outcome.selected_candidate is not None
    assert outcome.selected_candidate.source["measure_range_text"] == "10mV～100mV"
