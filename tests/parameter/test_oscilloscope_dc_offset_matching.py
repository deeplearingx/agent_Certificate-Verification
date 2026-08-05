from __future__ import annotations

import unittest
import json

from langchain_app.checks.parameter.judgment.evaluation import (
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
)
from langchain_app.checks.parameter.knowledge.semantic import select_basis_with_audit
from langchain_app.checks.parameter.rule_sets.oscilloscope_matching import (
    adapt_oscilloscope_kb_entries,
    adapt_oscilloscope_parameter,
)
from langchain_app.checks.parameter.rule_sets.router import resolve_parameter_rule_context
from langchain_app.checks.parameter.judgment.validator import verify_range_logic
from langchain_app.checks.parameter.parsing.param_fields import _extract_param_condition_text
from langchain_app.checks.parameter.reporting.report_render import _summarize_check_result


def _kb(measured: str, measure_range: str, u_text: str) -> dict:
    return {
        "file_code": "GJB 7691",
        "measured": measured,
        "measure_range_text": measure_range,
        "u_text": u_text,
        "uncertainty": u_text,
    }


VOLTAGE_KB = adapt_oscilloscope_kb_entries(
    [
        _kb("电压", "1mV/div～10mV/div", "Urel=0.27%Ux+0.01mV"),
        _kb("电压", "10mV/div～20V/div", "Urel=0.28%"),
        _kb("输入阻抗", "800kΩ～1.2MΩ", "Urel=0.12%"),
    ]
)

OSCILLOSCOPE_CONTEXT = resolve_parameter_rule_context(
    instrument_name="数字存储示波器",
    criterion="GJB 7691",
)


class OscilloscopeDcOffsetMatchingTests(unittest.TestCase):
    def test_parenthetical_input_impedance_does_not_override_dc_offset_project(self):
        source = {
            "项目名称": "3 直流偏置准确度(DC Offset Accuracy)(Input Impedance:1MΩ)",
            "数据明细": {
                "通道 (Channel)": "CH1",
                "偏转因数 (Defection)": "2 mV/div",
                "偏置 (Offset)": "0 mV",
                "指示值 (Indicated)": "-0.07 mV",
                "允许误差 (Limit)": "±2.20 mV",
                "U (k=2)": "0.04 mV",
            },
        }

        adapted = adapt_oscilloscope_parameter(source)
        contract = adapted["__parameter_contract"]

        self.assertEqual(contract["semantic_target"], "power_accuracy")
        self.assertEqual(contract["semantic_subtype"], "oscilloscope_vertical_scale")
        self.assertEqual(contract["condition_axis"], "vertical_scale")
        self.assertEqual(contract["condition_value"], "2 mV/div")
        self.assertEqual(contract["reference_value"], "0 mV")
        self.assertEqual(contract["measure_value"], "-0.07 mV")
        self.assertEqual(contract["error_value"], "-0.07 mV")
        self.assertEqual(
            _extract_param_condition_text(adapted),
            "偏转因数 (Vertical Scale): 2 mV/div",
        )

    def test_nonzero_offset_derives_indicated_minus_offset_error(self):
        source = {
            "param_name": "直流偏置准确度 (DC Offset Accuracy) (Input Impedance:50Ω)",
            "通道": "CH2",
            "偏转因数": "100 mV/div",
            "偏置": "100 mV",
            "指示值": "99.4 mV",
            "允许误差": "±12.0 mV",
            "U (k=2)": "1.8 mV",
        }

        contract = adapt_oscilloscope_parameter(source)["__parameter_contract"]

        self.assertEqual(contract["condition_value"], "100 mV/div")
        self.assertEqual(contract["error_value"], "-0.6 mV")

    def test_dc_offset_scales_select_voltage_cnas_ranges(self):
        cases = [
            ("2 mV/div", "1mV/div～10mV/div"),
            ("100 mV/div", "10mV/div～20V/div"),
            ("1 V/div", "10mV/div～20V/div"),
        ]
        for scale, expected_range in cases:
            with self.subTest(scale=scale):
                source = {
                    "param_name": "3 DC Offset Accuracy (Input Impedance:1MΩ)",
                    "通道": "CH1",
                    "偏转因数": scale,
                    "偏置": "0 mV",
                    "指示值": "0.1 mV",
                    "允许误差": "±2.2 mV",
                    "U (k=2)": "0.04 mV",
                }
                adapted = adapt_oscilloscope_parameter(source)
                contract = adapted["__parameter_contract"]
                result = select_basis_with_audit(
                    param_name=adapted["param_name"],
                    point_text=str(adapted),
                    cert_u=contract["cert_u"],
                    kb_entries=VOLTAGE_KB,
                    basis_code="GJB 7691",
                    section_label=adapted["param_name"],
                    measure_value=contract["measure_value"],
                    reference_value=contract["reference_value"],
                    error_value=contract["error_value"],
                    point_value=contract["item_label"],
                    parameter_contract=contract,
                    semantic_whitelist=("power_accuracy", "impedance_accuracy", "oscilloscope_unmatched"),
                )

                self.assertTrue(result.selected, result.audit.rationale)
                self.assertEqual(result.selected[0].measured, "电压")
                self.assertEqual(result.selected[0].source["measure_range_text"], expected_range)

    def test_complete_three_part_evaluation_is_not_downgraded_by_scale_as_reference(self):
        source = {
            "param_name": "3 直流偏置准确度(DC Offset Accuracy)(Input Impedance:1MΩ)",
            "通道": "CH1",
            "偏转因数": "2 mV/div",
            "偏置": "0 mV",
            "指示值": "-0.07 mV",
            "允许误差": "±2.20 mV",
            "U (k=2)": "0.04 mV",
        }
        adapted = adapt_oscilloscope_parameter(source)
        contract = adapted["__parameter_contract"]
        selection = select_basis_with_audit(
            param_name=adapted["param_name"],
            point_text=str(adapted),
            cert_u=contract["cert_u"],
            kb_entries=VOLTAGE_KB,
            basis_code="GJB 7691",
            section_label=adapted["param_name"],
            measure_value=contract["measure_value"],
            reference_value=contract["reference_value"],
            error_value=contract["error_value"],
            point_value=contract["item_label"],
            parameter_contract=contract,
            semantic_whitelist=OSCILLOSCOPE_CONTEXT.semantic_whitelist,
        )
        evaluation = _evaluate_selected_kb_results(
            selection_result=selection,
            selected_candidate=selection.selected_candidate,
            selected_kb=selection.selected[0],
            param=adapted,
            measure_val=contract["measure_value"],
            reference_val=contract["reference_value"],
            error_val=contract["error_value"],
            cert_u=contract["cert_u"],
            rule_context=OSCILLOSCOPE_CONTEXT,
        )
        status = _resolve_selected_kb_status(
            evaluation["range_result"],
            evaluation["error_result"],
            evaluation["u_result"],
            evaluation["source_anomaly"],
            evaluation["semantic_ambiguity"],
        )

        self.assertEqual(evaluation["range_probe_value"], "2 mV/div")
        # Range selection remains V/div-specific, while the universal Urel
        # comparator uses the normalized certificate measurement value.
        self.assertEqual(evaluation["uncertainty_probe_value"], "-0.07 mV")
        self.assertFalse(evaluation["source_anomaly"]["detected"])
        self.assertEqual(evaluation["range_result"]["status"], "PASS")
        self.assertEqual(evaluation["error_result"]["status"], "PASS")
        self.assertEqual(evaluation["u_result"]["status"], "PASS")
        self.assertEqual(status, "PASS")

    def test_real_input_impedance_project_still_uses_impedance_rule(self):
        source = {
            "param_name": "5 输入阻抗(Input Impedance)(DC Coupled)",
            "通道": "CH1",
            "标称值": "1 MΩ",
            "标准值": "1.0016 MΩ",
            "误差": "-1.6 kΩ",
            "允许误差": "20.0 kΩ",
            "U (k=2)": "1.2 kΩ",
        }

        contract = adapt_oscilloscope_parameter(source)["__parameter_contract"]

        self.assertEqual(contract["semantic_target"], "impedance_accuracy")
        self.assertEqual(contract["semantic_subtype"], "oscilloscope_input_impedance")
        self.assertEqual(contract["condition_value"], "1 MΩ")

    def test_impedance_range_explanation_converts_base_ohms_back_to_kilohms(self):
        selected_candidate = select_basis_with_audit(
            param_name="5 输入阻抗(Input Impedance)",
            point_text="1 MΩ",
            cert_u="1.2 kΩ",
            kb_entries=VOLTAGE_KB,
            basis_code="GJB 7691",
            section_label="5 输入阻抗(Input Impedance)",
            measure_value="",
            reference_value="1.0016 MΩ",
            error_value="-1.6 kΩ",
            point_value="CH1",
            parameter_contract=adapt_oscilloscope_parameter(
                {
                    "param_name": "5 输入阻抗(Input Impedance)",
                    "通道": "CH1",
                    "标称值": "1 MΩ",
                    "标准值": "1.0016 MΩ",
                    "误差": "-1.6 kΩ",
                    "允许误差": "20.0 kΩ",
                    "U (k=2)": "1.2 kΩ",
                }
            )["__parameter_contract"],
            semantic_whitelist=OSCILLOSCOPE_CONTEXT.semantic_whitelist,
        ).selected_candidate
        payload = json.loads(
            verify_range_logic("1 MΩ", "800kΩ～1.2MΩ", selected_candidate)
        )

        self.assertEqual(payload["status"], "PASS")
        self.assertIn("[800 kΩ, 1200 kΩ]", payload["reason"])

    def test_calibration_signal_missing_limit_is_reported_as_not_applicable(self):
        text = _summarize_check_result(
            "误差",
            {
                "status": "PASS",
                "comparison_mode": "certificate_limit_not_applicable",
                "reason": "该示波器校准信号子项未规定证书允许误差，误差限比较不适用",
            },
        )
        self.assertIn("误差比较不适用", text)
        self.assertNotIn("误差比较PASS", text)


if __name__ == "__main__":
    unittest.main()
