from langchain_app.checks.environment import _check_value_in_range
from langchain_app.checks.location import (
    extract_basis_code,
    is_specific_location,
    norm_code,
    verify_calibration_location,
)
from langchain_app.utils.config import get_app_config


def test_location_basis_code_preserves_chinese_qualifier():
    assert extract_basis_code("JJF(电子)0029-2019") == "JJF电子 0029"
    assert norm_code("JJF(电子)0029-2019") == "JJF电子0029"


def test_location_star_site_falls_back_to_regex_when_llm_unavailable():
    cfg = get_app_config().with_overrides(use_llm_location_check=True)
    for addr in (
        "广州经济技术开发区东区骏成路128号总厂一楼车间",
        "东莞松山湖高新技术产业开发区环湖路9号华为溪流背坡村G7负一楼库房",
        "东莞市常平镇岗梓大埔工业区华荣六厂1F-工具房",
        "东莞市松山湖高雄路2号终端团泊洼工厂（蓝思）33栋-5F仓库",
    ):
        assert is_specific_location(addr), f"Expected specific location: {addr}"
        res = verify_calibration_location(
            cfg=cfg,
            location_text=addr,
            has_star=True,
            llm_client=None,
            _preloaded_hits=[],
        )
        assert res["status"] == "PASS"
        assert res["specificity_source"] == "regex"


def test_environment_parses_max_temp_delta_phrase():
    res_ok = _check_value_in_range(0.5, "温度变化不超过±1℃", "温差", "℃")
    assert res_ok["deterministic"] is True
    assert res_ok["pass"] is True

    res_fail = _check_value_in_range(2.5, "温度变化不超过±2℃", "温差", "℃")
    assert res_fail["deterministic"] is True
    assert res_fail["pass"] is False


def test_analytics_classifies_default_fallback_pass_and_overall_pass():
    from api.analytics import classify_check, overall_outcome

    env_report = (
        "# 第二步：环境条件核验\n"
        "## 依据 JJG 238 向量数据库检索结果：\n"
        "> **诊断码:** NO_SAME_BASIS\n\n"
        "## 依据 JJG 238 核验结果（默认标准兜底）：\n"
        "> **默认标准(政策兜底):** 温度知识库未匹配到与 JJG 238 对应的有效要求（诊断码: NO_SAME_BASIS），已按默认环境条件核验。\n"
        "| 项目 | 要求 | 实际 | 判定 | 说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 温度 | 15℃～30℃ | 21.0℃ | PASS | 符合 |\n"
        "| 湿度 | ≤80% | 55.0 % | PASS | 符合 |\n"
        "| 温差 | ≤2℃ | 单值记录(无区间温差) | PASS | 默认通过 |\n"
    )
    cycle_report = (
        "# [报告] 校准周期合理性核验报告\n"
        "### [完成] 核验项 1 **[PASS / 政策兜底]** **[确定性比较]**\n"
        "| 证书周期 | 知识库建议 | 来源 | 判定 | 说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 12个月 | ≤12个月(12个月) | 默认标准(兜底) | PASS | 满足默认标准 |\n"
        "> [完成] 接收日期早于或等于校准日期\n"
    )
    checks = {
        "integrity": "**状态**：PASS",
        "location": "- 判定: **PASS**",
        "environment": env_report,
        "cycle": cycle_report,
        "parameter": "## 📊 最终核验统计\n- **通过(PASS)**: 6 个测量点\n- **总数**: 6 个测量点\n",
    }
    assert classify_check("environment", env_report) == "PASS"
    assert classify_check("cycle", cycle_report) == "PASS"
    assert overall_outcome(checks) == "PASS"
