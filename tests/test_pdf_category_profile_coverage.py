"""PDF 分类目录必须稳定路由到对应的参数核验 profile。

这个测试以 ``pdf/`` 中真实存在、且直接包含 PDF 的叶目录为边界。新增目录时，
必须先在 ``CATEGORY_PROFILE_EXPECTATIONS`` 中声明归属，再补 profile/rule/fixture；
这样不会把新证书悄然降级到 generic 核验流程。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from langchain_app.checks.parameter.profiles import match_profiles
from langchain_app.checks.parameter.rule_sets import resolve_parameter_rule_context


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PDF_ROOT = REPOSITORY_ROOT / "pdf"


# 目录名 -> 预期 profile。清单覆盖当前五个一级目录，以及时间频率目录的全部
# 叶分类；它既是批量处理的路由契约，也是在新增 PDF 分类时的开发待办清单。
CATEGORY_PROFILE_EXPECTATIONS = {
    "函数": "scope_function.function_generator",
    "频率计": "time_frequency.counter",
    "示波器": "scope_function.oscilloscope",
    "通用计数器": "time_frequency.counter",
    "时间和频率证书2026/GNSS导航信号采集回放仪": "time_frequency.gnss",
    "时间和频率证书2026/JJG 488-2018瞬时日差测量仪": "time_frequency.stopwatch_timer",
    "时间和频率证书2026/全球导航卫星系统(GNSS) 信号模拟器": "time_frequency.gnss",
    "时间和频率证书2026/全球导航卫星系统（GNSS）信号转发器": "time_frequency.gnss",
    "时间和频率证书2026/微波频率计数器": "time_frequency.counter",
    "时间和频率证书2026/时间检定仪": "time_frequency.time_interval",
    "时间和频率证书2026/时间继电器计时器": "time_frequency.stopwatch_timer",
    "时间和频率证书2026/时间间隔发生器": "time_frequency.time_interval",
    "时间和频率证书2026/时间间隔测量仪": "time_frequency.time_interval",
    "时间和频率证书2026/石英晶体振荡器": "time_frequency.frequency_standard",
    "时间和频率证书2026/石英晶体频率标准": "time_frequency.frequency_standard",
    "时间和频率证书2026/秒表": "time_frequency.stopwatch_timer",
    "时间和频率证书2026/脉冲分配放大器": "time_frequency.time_interval",
    "时间和频率证书2026/脉冲计数器": "time_frequency.time_interval",
    "时间和频率证书2026/通用计数器": "time_frequency.counter",
    "时间和频率证书2026/铷原子频率标准": "time_frequency.frequency_standard",
    "时间和频率证书2026/频标比对器": "time_frequency.frequency_standard",
}


def _pdf_leaf_categories() -> set[str]:
    return {
        directory.relative_to(PDF_ROOT).as_posix()
        for directory in PDF_ROOT.rglob("*")
        if directory.is_dir() and any(directory.glob("*.pdf"))
    }


def test_all_current_pdf_leaf_categories_have_an_explicit_profile_contract():
    assert PDF_ROOT.is_dir(), "缺少 pdf/ 目录，无法执行分类核验"
    assert _pdf_leaf_categories() == set(CATEGORY_PROFILE_EXPECTATIONS), (
        "pdf 分类目录已变化；请先为新增/删除目录更新 profile、rule set、fixture，再更新本清单"
    )


@pytest.mark.parametrize("pdf_category, expected_profile_id", CATEGORY_PROFILE_EXPECTATIONS.items())
def test_pdf_category_routes_to_the_expected_non_generic_profile(
    pdf_category: str,
    expected_profile_id: str,
):
    matches = match_profiles(pdf_category=pdf_category)

    assert [match.profile.profile_id for match in matches] == [expected_profile_id]
    assert matches[0].reason == "pdf_category_alias"


def test_pdf_category_overrides_incorrect_metadata_in_rule_set_router():
    context = resolve_parameter_rule_context(
        instrument_name="Counter/Timer",
        criterion="JJF 1984-2022",
        pdf_category="时间和频率证书2026/石英晶体振荡器",
    )

    assert context.profile_ids == ("time_frequency.frequency_standard",)
