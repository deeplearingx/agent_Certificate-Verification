import importlib

from langchain_app.core.report_generator import MarkdownReport, separate_markdown_tables


BROKEN_TABLE = "> **诊断码：** 未匹配\n| 项目 | 结果 |\n| --- | --- |\n| 温度 | REVIEW |"
FIXED_TABLE = "> **诊断码：** 未匹配\n\n| 项目 | 结果 |\n| --- | --- |\n| 温度 | REVIEW |"


def test_table_after_blockquote_is_separated_in_new_reports():
    report = MarkdownReport(title="# 核验报告")
    report.add_section("> **诊断码：** 未匹配")
    report.add_section("| 项目 | 结果 |")
    report.add_section("| --- | --- |")
    report.add_section("| 温度 | REVIEW |")
    assert FIXED_TABLE in report.render()


def test_spacing_is_idempotent_and_does_not_change_fenced_examples():
    content = "```md\n" + BROKEN_TABLE + "\n```\n\n" + BROKEN_TABLE
    fixed = separate_markdown_tables(content)
    assert fixed.startswith("```md\n" + BROKEN_TABLE + "\n```")
    assert fixed.endswith(FIXED_TABLE)
    assert separate_markdown_tables(fixed) == fixed


def test_old_report_and_check_results_are_repaired_on_read(monkeypatch):
    service = importlib.import_module("api.app")
    monkeypatch.setattr(service, "_get_task", lambda _: {
        "status": "completed", "report": BROKEN_TABLE,
        "checks": {"environment": BROKEN_TABLE}, "report_path": None,
    })
    assert service.get_task_report("old-task").report == FIXED_TABLE
    assert service.get_task_checks("old-task")["environment"] == FIXED_TABLE
