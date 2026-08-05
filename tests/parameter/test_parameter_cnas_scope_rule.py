import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import types
import unittest
from unittest.mock import patch

from langchain_app.checks.parameter.reporting.batch import (
    _build_error_rows_for_params,
    _build_review_rows_for_params,
    _merge_param_rows,
    run_agentic_batch,
)
from langchain_app.checks.parameter.rule_sets.cnas_scope_rules import (
    CNAS_SCOPE_EXCLUSION_REASON,
    CNAS_SCOPE_EXCLUSION_RULE_ID,
    is_cnas_scope_excluded_parameter,
)
from langchain_app.checks.parameter.rule_sets.router import resolve_parameter_rule_context


class CnasScopeExclusionRuleTests(unittest.TestCase):
    def test_scope_exclusion_mark_is_recognized_only_at_end_of_name(self):
        cases = [
            {"param_name": "本底噪声 ▽"},
            {"项目名称": "非认可项目▽   "},
            {"测量点名称": "辅助输出 ▽\n"},
            {"__parameter_contract": {"project_title": "测试项目 ▽"}},
            {"parameter_contract": {"item_label": "测量点 ▽"}},
        ]
        for param in cases:
            with self.subTest(param=param):
                self.assertTrue(is_cnas_scope_excluded_parameter(param))

    def test_scope_exclusion_mark_does_not_match_non_name_or_non_suffix_text(self):
        cases = [
            {"param_name": "本底▽噪声"},
            {"param_name": "本底噪声", "备注": "不在认可范围 ▽"},
            {"param_name": "本底噪声", "指示值": "0.1 mV ▽"},
            {"param_name": "本底噪声"},
            {},
            None,
        ]
        for param in cases:
            with self.subTest(param=param):
                self.assertFalse(is_cnas_scope_excluded_parameter(param))

    def test_scope_exclusion_mark_short_circuits_every_instrument_profile(self):
        cases = [
            ("数字存储示波器", "GJB 7691"),
            ("函数信号发生器", "JJG 840"),
            ("数字多用表", "JJG 315"),
            ("数字频率计", "JJF 2196"),
        ]
        for instrument, criterion in cases:
            with self.subTest(instrument=instrument, criterion=criterion):
                self._assert_profile_short_circuits(instrument, criterion)

    def test_unmarked_row_continues_through_existing_verification_path(self):
        context = resolve_parameter_rule_context(
            instrument_name="数字多用表",
            criterion="JJG 315",
        )
        cfg = SimpleNamespace(model="", temperature=0.0, topk=3)
        unmarked = {
            "param_name": "直流电压",
            "标准值": "10 V",
            "指示值": "10.001 V",
            "允许误差": "±0.01 V",
            "U (k=2)": "0.001 V",
        }

        with patch(
            "langchain_app.checks.parameter.reporting.batch._run_parameter_planner",
            side_effect=AssertionError("existing verification path reached"),
        ):
            with self.assertRaisesRegex(AssertionError, "existing verification path reached"):
                run_agentic_batch(
                    llm_client=None,
                    llm_client_error=None,
                    batch_params=[unmarked],
                    kb_items=[],
                    instrument="数字多用表",
                    criterion="JJG 315",
                    cfg=cfg,
                    batch_index=1,
                    rule_context=context,
                )

    def test_scope_exclusion_mark_overrides_error_and_review_fallbacks(self):
        param = {
            "param_name": "辅助项目 ▽",
            "指示值": "123 V",
            "__cert_index": 7,
        }
        error_row = _build_error_rows_for_params(
            [param],
            basis_code="INVALID",
            reason="知识库访问失败",
        )[0]
        review_row = _build_review_rows_for_params(
            [param],
            basis_code="INVALID",
            reason="文档需人工复核",
        )[0]

        for row in (error_row, review_row):
            with self.subTest(source_status=row.status):
                self.assertEqual(row.status, "PASS")
                self.assertEqual(row.reason, CNAS_SCOPE_EXCLUSION_REASON)
                self.assertEqual(row.raw_row["说明"], CNAS_SCOPE_EXCLUSION_REASON)

    def test_final_merge_preserves_exact_special_rule_reason(self):
        param = {
            "param_name": "辅助项目 ▽",
            "指示值": "123 V",
            "__cert_index": 7,
        }
        basis_rows = []
        for basis_code in ("JJG 1", "JJF 2"):
            basis_rows.extend(
                _build_review_rows_for_params(
                    [param],
                    basis_code=basis_code,
                    reason="原路径中的人工复核原因",
                )
            )

        merged = _merge_param_rows(basis_rows)

        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].status, "PASS")
        self.assertEqual(merged[0].reason, CNAS_SCOPE_EXCLUSION_REASON)
        self.assertEqual(merged[0].raw_row["说明"], CNAS_SCOPE_EXCLUSION_REASON)

    def test_full_report_passes_marked_row_even_when_basis_has_no_kb_entry(self):
        if "chromadb" not in sys.modules:
            chromadb_stub = types.ModuleType("chromadb")
            chromadb_stub.PersistentClient = object
            sys.modules["chromadb"] = chromadb_stub
        from langchain_app.checks.parameter import parameter as parameter_module

        payload = {
            "properties": {
                "证书列表": {
                    "items": {
                        "properties": {
                            "证书编号": "SCOPE-MARK-001",
                            "仪器名称": "任意仪器",
                            "校准依据": ["JJG 9999"],
                        }
                    }
                }
            },
            "依据参数_中间数据": [
                {
                    "项目名称": "辅助项目 ▽",
                    "测量值": "辅助项目 ▽",
                    "数据明细": {
                        "指示值": "123 V",
                        "允许误差": "≤1 V",
                        "U (k=2)": "2 V",
                    },
                }
            ],
        }
        unrelated_kb = [
            {
                "page_content": "校准依据：JJG 1。",
                "metadata": {"file_code": "JJG 1"},
            }
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            json_path = Path(temp_dir) / "scope_mark.json"
            json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with (
                patch.object(parameter_module, "_refresh_runtime_dependency_bindings", lambda: None),
                patch.object(parameter_module, "search_calibration_data", return_value=unrelated_kb),
                patch.object(parameter_module, "_write_planner_trace_sidecar", lambda **_: None),
            ):
                report = parameter_module.check_parameters(
                    str(json_path),
                    llm_client=object(),
                )

        self.assertIn("PASS", report)
        self.assertIn(CNAS_SCOPE_EXCLUSION_REASON, report)
        self.assertIn("CNAS范围外专属规则PASS（▽）", report)
        self.assertNotIn("`三项比较`", report)

    def _assert_profile_short_circuits(self, instrument: str, criterion: str):
        context = resolve_parameter_rule_context(
            instrument_name=instrument,
            criterion=criterion,
        )
        param = {
            "param_name": "本底噪声 (Baseline Noise) ▽",
            "项目名称": "本底噪声 (Baseline Noise) ▽",
            "点位": "CH1",
            "指示值": "0.08 mV",
            "允许误差": "≤0.10 mV",
            "U (k=2)": "0.11 mV",
        }
        cfg = SimpleNamespace(model="", temperature=0.0, topk=3)

        # Any one of these calls would mean the universal short-circuit was too
        # late and the row entered instrument matching or one of the comparisons.
        with (
            patch(
                "langchain_app.checks.parameter.rule_sets.adapters.InstrumentParameterAdapter.adapt_parameter",
                side_effect=AssertionError("instrument adapter must be skipped"),
            ),
            patch(
                "langchain_app.checks.parameter.reporting.batch.select_basis_with_audit",
                side_effect=AssertionError("KB selection must be skipped"),
            ),
            patch(
                "langchain_app.checks.parameter.reporting.batch._run_parameter_planner",
                side_effect=AssertionError("planner must be skipped"),
            ),
            patch(
                "langchain_app.checks.parameter.reporting.batch._evaluate_selected_kb_results",
                side_effect=AssertionError("three comparisons must be skipped"),
            ),
        ):
            result = run_agentic_batch(
                llm_client=None,
                llm_client_error=None,
                batch_params=[param],
                kb_items=[],
                instrument=instrument,
                criterion=criterion,
                cfg=cfg,
                batch_index=1,
                rule_context=context,
            )

        self.assertEqual(len(result.rows), 1)
        row = result.rows[0]
        self.assertEqual(row.status, "PASS")
        self.assertEqual(row.reason, CNAS_SCOPE_EXCLUSION_REASON)
        self.assertEqual(row.raw_row["判定"], "PASS")
        self.assertEqual(row.raw_row["说明"], CNAS_SCOPE_EXCLUSION_REASON)
        self.assertEqual(row.raw_row["special_rule_id"], CNAS_SCOPE_EXCLUSION_RULE_ID)
        self.assertEqual(row.raw_row["comparison_skipped"], ["range", "error", "uncertainty"])
        self.assertEqual(row.evaluation_record.range_result, {})
        self.assertEqual(row.evaluation_record.error_result, {})
        self.assertEqual(row.evaluation_record.u_result, {})
        self.assertIn(CNAS_SCOPE_EXCLUSION_REASON, result.markdown)


if __name__ == "__main__":
    unittest.main()
