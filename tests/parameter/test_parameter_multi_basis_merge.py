import unittest
import sys
import types


if "pydantic" not in sys.modules:
    pydantic_stub = types.ModuleType("pydantic")
    pydantic_stub.BaseModel = object
    sys.modules["pydantic"] = pydantic_stub

if "chromadb" not in sys.modules:
    chromadb_stub = types.ModuleType("chromadb")

    class _Settings:
        def __init__(self, *args, **kwargs):
            pass

    class _PersistentClient:
        def __init__(self, *args, **kwargs):
            pass

    chromadb_stub.PersistentClient = _PersistentClient
    chromadb_stub.config = types.SimpleNamespace(Settings=_Settings)
    sys.modules["chromadb"] = chromadb_stub

from langchain_app.checks.parameter.parameter import (
    ParamCheckRow,
    _build_point_key,
    _merge_param_rows,
)
from langchain_app.checks.parameter.reporting.report_render import _summarize_structured_rows


def _make_row(
    *,
    basis_code: str,
    status: str,
    point_key: str,
    cert_index: int = 1,
    param_name: str = "频率",
    review_reason_type: str = "",
    reason: str = "",
) -> ParamCheckRow:
    raw_row = {
        "点位": "N/A",
        "测量点": param_name,
        "KB编号": basis_code,
        "KB条目": "KB条目",
        "证书匹配项": "10 MHz",
        "范围": "10 Hz～18 GHz",
        "证书误差": "N/A",
        "允许误差": "N/A",
        "证书U": "U=1",
        "KB_U": "U=1",
        "判定": status,
        "说明": reason or f"{basis_code}:{status}",
    }
    return ParamCheckRow(
        basis_code=basis_code,
        batch_label="Batch 1",
        batch_index=1,
        row_index=1,
        cert_index=cert_index,
        param_name=param_name,
        point_key=point_key,
        match_value="10 MHz",
        point_value="N/A",
        status=status,
        reason=reason or f"{basis_code}:{status}",
        kb_code=basis_code,
        kb_item="KB条目",
        range_text="10 Hz～18 GHz",
        cert_error="N/A",
        limit_text="N/A",
        cert_u="U=1",
        kb_u="U=1",
        raw_row=raw_row,
        review_reason_type=review_reason_type,
    )


class ParameterMultiBasisMergeTest(unittest.TestCase):
    def test_policy_pass_count_survives_merge(self):
        row = _make_row(
            basis_code="JJF1282", status="PASS", point_key="p1",
            reason="证书测量点带 ▽，按非CNAS认可范围规则跳过KB判定并判定PASS",
        )
        merged = _merge_param_rows([row])
        self.assertEqual(_summarize_structured_rows(merged)["policy_pass"], 1)

    def test_merge_prefers_pass_over_fail(self):
        rows = [
            _make_row(basis_code="JJF1282", status="PASS", point_key="p1"),
            _make_row(basis_code="JJF1686", status="FAIL", point_key="p1"),
        ]
        merged = _merge_param_rows(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].status, "PASS")

    def test_merge_prefers_review_over_fail(self):
        rows = [
            _make_row(basis_code="JJF1282", status="REVIEW", point_key="p1"),
            _make_row(basis_code="JJF1686", status="FAIL", point_key="p1"),
        ]
        merged = _merge_param_rows(rows)
        self.assertEqual(merged[0].status, "REVIEW")

    def test_merge_ignores_kb_coverage_gap_review_when_another_basis_fails(self):
        rows = [
            _make_row(
                basis_code="JJF1282",
                status="REVIEW",
                point_key="p1",
                review_reason_type="kb_coverage_gap",
                reason="KB能力范围未覆盖",
            ),
            _make_row(basis_code="JJF1686", status="FAIL", point_key="p1"),
        ]
        merged = _merge_param_rows(rows)
        self.assertEqual(merged[0].status, "FAIL")

    def test_merge_all_fail_stays_fail(self):
        rows = [
            _make_row(basis_code="JJF1282", status="FAIL", point_key="p1"),
            _make_row(basis_code="JJF1686", status="FAIL", point_key="p1"),
        ]
        merged = _merge_param_rows(rows)
        self.assertEqual(merged[0].status, "FAIL")

    def test_merge_all_error_stays_error(self):
        rows = [
            _make_row(basis_code="JJF1282", status="ERROR", point_key="p1"),
            _make_row(basis_code="JJF1686", status="ERROR", point_key="p1"),
        ]
        merged = _merge_param_rows(rows)
        self.assertEqual(merged[0].status, "ERROR")

    def test_merge_fail_and_error_falls_back_to_review(self):
        rows = [
            _make_row(basis_code="JJF1282", status="FAIL", point_key="p1"),
            _make_row(basis_code="JJF1686", status="ERROR", point_key="p1"),
        ]
        merged = _merge_param_rows(rows)
        self.assertEqual(merged[0].status, "REVIEW")

    def test_build_point_key_keeps_duplicate_text_points_distinct_by_cert_index(self):
        key1 = _build_point_key(
            param={"param_name": "频率", "__cert_index": 1},
            param_name="频率",
            match_value="10 MHz",
            point_value="N/A",
            measure_value="10 MHz",
        )
        key2 = _build_point_key(
            param={"param_name": "频率", "__cert_index": 2},
            param_name="频率",
            match_value="10 MHz",
            point_value="N/A",
            measure_value="10 MHz",
        )
        self.assertNotEqual(key1, key2)

    def test_same_source_row_is_stable_across_basis_display_fields(self):
        kwargs = {"param": {"__cert_index": 7}, "param_name": "幅度", "point_value": "CH2"}
        first = _build_point_key(**kwargs, match_value="10 V", measure_value="10 V")
        second = _build_point_key(**kwargs, match_value="9.9 V", measure_value="9.9 V")
        self.assertEqual(first, second)

    def test_table_source_conflict_cannot_be_hidden_by_other_basis_pass(self):
        warning = _make_row(basis_code="A", status="REVIEW", point_key="p1", reason="PDF 单元格冲突")
        warning.review_reason_code = "TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED"
        warning.evidence_location = "PDF 第5页 / 表1"
        passing = _make_row(basis_code="B", status="PASS", point_key="p1")
        merged = _merge_param_rows([warning, passing])
        self.assertEqual(merged[0].status, "REVIEW")
        self.assertEqual(merged[0].review_reason_code, warning.review_reason_code)
        self.assertEqual(merged[0].evidence_location, warning.evidence_location)


if __name__ == "__main__":
    unittest.main()
