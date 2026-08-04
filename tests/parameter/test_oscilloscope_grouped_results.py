from __future__ import annotations

import unittest

from langchain_app.checks.parameter.foundation.param_types import (
    EvaluationRecord,
    ParamCheckRow,
)
from langchain_app.checks.parameter.reporting.report_render import (
    _render_merged_summary_section,
)
from langchain_app.services.md_parser_pipeline import parse_table_to_rows


class OscilloscopeGroupedResultTests(unittest.TestCase):
    def test_parser_applies_percent_and_time_transition_rows_to_following_subitem(self):
        rows = parse_table_to_rows(
            [
                [
                    "通道(Channel)",
                    "参数(Parameter)",
                    "指示值(Indicated)",
                    "允许误差(Limit)",
                    "结论(Pass/Fail)",
                    "U(k=2)",
                ],
                ["通道(Channel)", "参数(Parameter)", "(ns)", "(ns)", "", "(ns)"],
                ["CH1", "Rise-Time", "1.77", "≤4.00", "P", "0.15"],
                ["CH1", "Rise-Time", "(%)", "", "", "(%)"],
                ["CH1", "Overshoot", "1.1", "", "", "0.4"],
                ["CH1", "Overshoot", "(ns)", "(ns)", "", "(ns)"],
                ["CH2", "Rise-Time", "1.71", "≤4.00", "P", "0.15"],
                ["CH2", "Rise-Time", "(%)", "", "", "(%)"],
                ["CH2", "Overshoot", "1.1", "", "", "0.4"],
            ],
            "6 上升时间及过冲(Rise Time & Overshoot)",
        )

        self.assertEqual(len(rows), 4)
        self.assertEqual(
            [row["__parameter_contract"]["semantic_target"] for row in rows],
            ["rise_time", "overshoot", "rise_time", "overshoot"],
        )
        self.assertEqual(
            [row["__parameter_contract"]["measure_value"] for row in rows],
            ["1.77 ns", "1.1 %", "1.71 ns", "1.1 %"],
        )
        self.assertEqual(
            [row["__parameter_contract"]["cert_u"] for row in rows],
            ["0.15 ns", "0.4 %", "0.15 ns", "0.4 %"],
        )

    def test_parser_supports_parameter_column_in_other_positions_and_title_variants(self):
        layout_cases = [
            (
                "6 Rise-Time/Overshoot Performance",
                [
                    ["Parameter", "Channel", "Indicated", "Limit", "Pass/Fail", "U(k=2)"],
                    ["Parameter", "Channel", "(ns)", "(ns)", "", "(ns)"],
                    ["Rise Time", "CH5", "2.01", "≤4.00", "P", "0.15"],
                    ["Rise Time", "CH5", "(%)", "", "", "(%)"],
                    ["Overshoot", "CH5", "1.2", "", "", "0.4"],
                    ["Overshoot", "CH5", "(ns)", "(ns)", "", "(ns)"],
                    ["Rising-Time", "CH6", "2.03", "≤4.00", "P", "0.15"],
                    ["Rising-Time", "CH6", "(%)", "", "", "(%)"],
                    ["Overshoot", "CH6", "1.3", "", "", "0.4"],
                ],
            ),
            (
                "6 上升时间和过冲",
                [
                    ["Channel", "Item", "Indicated", "Limit", "Pass/Fail", "U(k=2)"],
                    ["Channel", "Item", "(ns)", "(ns)", "", "(ns)"],
                    ["CH7", "上升时间", "2.05", "≤4.00", "P", "0.15"],
                    ["CH7", "上升时间", "(%)", "", "", "(%)"],
                    ["CH7", "过冲", "1.4", "", "", "0.4"],
                ],
            ),
        ]

        for title, table in layout_cases:
            with self.subTest(title=title):
                rows = parse_table_to_rows(table, title)
                self.assertEqual(
                    [row["__parameter_contract"]["semantic_target"] for row in rows],
                    ["rise_time", "overshoot"] * (len(rows) // 2),
                )
                self.assertTrue(
                    all(
                        row["__parameter_contract"]["measure_value"].endswith(
                            "ns" if index % 2 == 0 else "%"
                        )
                        for index, row in enumerate(rows)
                    )
                )

    def test_final_oscilloscope_summary_combines_eight_rows_in_requested_shape(self):
        values = [
            ("CH1", "rise_time", "1.77 ns", "≤4.00 ns", "0.15 ns", "上升时间", "PASS"),
            ("CH1", "overshoot", "1.1 %", "N/A", "0.4 %", "N/A", "REVIEW"),
            ("CH2", "rise_time", "1.71 ns", "≤4.00 ns", "0.15 ns", "上升时间", "PASS"),
            ("CH2", "overshoot", "1.1 %", "N/A", "0.4 %", "N/A", "REVIEW"),
            ("CH3", "rise_time", "1.74 ns", "≤4.00 ns", "0.15 ns", "上升时间", "PASS"),
            ("CH3", "overshoot", "1.0 %", "N/A", "0.4 %", "N/A", "REVIEW"),
            ("CH4", "rise_time", "1.73 ns", "≤4.00 ns", "0.15 ns", "上升时间", "PASS"),
            ("CH4", "overshoot", "1.1 %", "N/A", "0.4 %", "N/A", "REVIEW"),
        ]
        rows = [
            self._make_row(index, *value)
            for index, value in enumerate(values, 1)
        ]

        rendered = "\n".join(
            _render_merged_summary_section(
                criteria_list=["GJB 7691"],
                instrument_name="数字示波器",
                total_params=1,
                total_measurement_points=8,
                merged_rows=rows,
            )
        )

        self.assertIn("### 参数：6 上升时间及过冲(Rise Time & Overshoot)", rendered)
        self.assertIn(
            "| 序号 | 点位 | 测量点 | 测试条件 | KB编号 | KB条目 | 证书匹配项 | 范围 | "
            "证书误差 | 允许误差 | 证书U | KB_U | 判定 | 说明 |",
            rendered,
        )
        expected_rows = [
            ("1", "CH1", "上升时间", "1.77 ns", "PASS"),
            ("2", "CH1", "过冲", "1.1 %", "REVIEW"),
            ("3", "CH2", "上升时间", "1.71 ns", "PASS"),
            ("4", "CH2", "过冲", "1.1 %", "REVIEW"),
            ("5", "CH3", "上升时间", "1.74 ns", "PASS"),
            ("6", "CH3", "过冲", "1.0 %", "REVIEW"),
            ("7", "CH4", "上升时间", "1.73 ns", "PASS"),
            ("8", "CH4", "过冲", "1.1 %", "REVIEW"),
        ]
        table_rows = [line for line in rendered.splitlines() if line.startswith("| ")]
        grouped_rows = [line for line in table_rows if "上升时间及过冲" in line]
        self.assertEqual(len(grouped_rows), 8)
        for line, (number, channel, subitem, indicated, status) in zip(grouped_rows, expected_rows):
            self.assertTrue(line.startswith(f"| {number} | {channel} |"), line)
            self.assertIn(f" / {subitem} |", line)
            self.assertIn(f"| {indicated} |", line)
            self.assertIn(f"| {status} |", line)
            expected_reason = (
                "范围、误差及不确定度比较均通过"
                if status == "PASS"
                else "同规程下没有可直接匹配的KB条目，需人工核验"
            )
            self.assertIn(f"| {expected_reason} |", line)
        self.assertNotIn("### 参数：6 上升时间及过冲(Rise Time & Overshoot) / 过冲", rendered)

    def test_special_summary_shape_is_not_applied_to_other_instruments(self):
        rows = [
            self._make_row(1, "CH1", "rise_time", "1.77 ns", "≤4.00 ns", "0.15 ns", "上升时间", "PASS"),
            self._make_row(2, "CH1", "overshoot", "1.1 %", "N/A", "0.4 %", "N/A", "REVIEW"),
        ]
        rendered = "\n".join(
            _render_merged_summary_section(
                criteria_list=["JJG 840"],
                instrument_name="函数信号发生器",
                total_params=1,
                total_measurement_points=2,
                merged_rows=rows,
            )
        )

        self.assertIn("| 序号 | 点位 | 测量点 |", rendered)

    def test_special_summary_supports_oscilloscope_name_and_title_variants(self):
        cases = [
            ("Digital Storage Oscilloscope", "6 Rise-Time/Overshoot Performance"),
            ("高速示波记录仪", "6 上升时间和过冲"),
            ("Digital Oscillograph", "6 Rising Time and Overshoot"),
        ]
        for instrument_name, parent_name in cases:
            with self.subTest(instrument=instrument_name, title=parent_name):
                rows = [
                    self._make_row(
                        1,
                        "CH12",
                        "rise_time",
                        "2.00 ns",
                        "≤4.00 ns",
                        "0.15 ns",
                        "上升时间",
                        "PASS",
                        parent_name=parent_name,
                    ),
                    self._make_row(
                        2,
                        "CH12",
                        "overshoot",
                        "1.2 %",
                        "N/A",
                        "0.4 %",
                        "N/A",
                        "REVIEW",
                        parent_name=parent_name,
                    ),
                ]
                rendered = "\n".join(
                    _render_merged_summary_section(
                        criteria_list=["GJB 7691"],
                        instrument_name=instrument_name,
                        total_params=1,
                        total_measurement_points=2,
                        merged_rows=rows,
                    )
                )
                self.assertIn(f"### 参数：{parent_name}", rendered)
                grouped_rows = [
                    line
                    for line in rendered.splitlines()
                    if line.startswith("| ") and parent_name in line
                ]
                self.assertEqual(len(grouped_rows), 2)
                self.assertIn("| 1 | CH12 |", grouped_rows[0])
                self.assertIn(" / 上升时间 |", grouped_rows[0])
                self.assertIn("| 2.00 ns |", grouped_rows[0])
                self.assertIn("| PASS |", grouped_rows[0])
                self.assertIn("| 2 | CH12 |", grouped_rows[1])
                self.assertIn(" / 过冲 |", grouped_rows[1])
                self.assertIn("| 1.2 % |", grouped_rows[1])
                self.assertIn("| REVIEW |", grouped_rows[1])

    def test_resolved_oscilloscope_profile_groups_rows_when_instrument_name_is_missing(self):
        rows = [
            self._make_row(1, "CH1", "rise_time", "1.77 ns", "≤4.00 ns", "0.15 ns", "上升时间", "PASS"),
            self._make_row(2, "CH1", "overshoot", "1.1 %", "N/A", "0.4 %", "N/A", "REVIEW"),
        ]
        rendered = "\n".join(
            _render_merged_summary_section(
                criteria_list=["GJB 7691"],
                instrument_name="N/A",
                total_params=1,
                total_measurement_points=2,
                merged_rows=rows,
                profile_ids=("scope_function.oscilloscope",),
            )
        )

        self.assertIn("### 参数：6 上升时间及过冲(Rise Time & Overshoot)", rendered)
        self.assertNotIn("### 参数：6 上升时间及过冲(Rise Time & Overshoot) / 过冲", rendered)

    @staticmethod
    def _make_row(
        index: int,
        channel: str,
        semantic_target: str,
        indicated: str,
        limit_value: str,
        cert_u: str,
        kb_item: str,
        status: str,
        *,
        parent_name: str = "6 上升时间及过冲(Rise Time & Overshoot)",
    ) -> ParamCheckRow:
        suffix = " / 上升时间" if semantic_target == "rise_time" else " / 过冲"
        param_name = f"{parent_name}{suffix}"
        reason = (
            "范围、误差及不确定度比较均通过"
            if status == "PASS"
            else "同规程下没有可直接匹配的KB条目，需人工核验"
        )
        raw_row = {
            "点位": channel,
            "测量点": param_name,
            "测试条件": "N/A",
            "KB编号": "GJB7691" if kb_item != "N/A" else "无",
            "KB条目": kb_item,
            "证书匹配项": indicated,
            "范围": "251ps～0.5ms" if semantic_target == "rise_time" else "N/A",
            "证书误差": "N/A",
            "允许误差": limit_value,
            "证书U": cert_u,
            "KB_U": "Urel=1.6%" if semantic_target == "rise_time" else "N/A",
            "判定": status,
            "说明": reason,
        }
        record = EvaluationRecord(
            basis_code="GJB 7691",
            batch_label="Batch 1",
            batch_index=1,
            row_index=index,
            cert_index=index,
            param_name=param_name,
            point_key=f"{channel}|{semantic_target}",
            match_value=indicated,
            point_value=channel,
            status=status,
            reason=reason,
            semantic_target=semantic_target,
            display_fields=raw_row,
        )
        return ParamCheckRow(
            basis_code="GJB 7691",
            batch_label="Batch 1",
            batch_index=1,
            row_index=index,
            cert_index=index,
            param_name=param_name,
            point_key=f"{channel}|{semantic_target}",
            match_value=indicated,
            point_value=channel,
            status=status,
            reason=reason,
            kb_code=raw_row["KB编号"],
            kb_item=kb_item,
            range_text=raw_row["范围"],
            cert_error="N/A",
            limit_text=limit_value,
            cert_u=cert_u,
            kb_u=raw_row["KB_U"],
            raw_row=raw_row,
            evaluation_record=record,
        )


if __name__ == "__main__":
    unittest.main()
