from api.analytics import build_analytics, classify_check


def test_parameter_status_includes_pending_and_policy_points():
    header = "## 最终核验统计\n- **通过(PASS)**: 0\n- **失败(FAIL)**: 0\n"
    assert classify_check("parameter", header + "- **策略放行(PASS)**: 2") == "PASS"
    assert classify_check("parameter", header + "- **策略放行(PASS)**: 2\n- **未完成**: 1") == "REVIEW"
    assert classify_check("parameter", header.replace("**失败(FAIL)**: 0", "**失败(FAIL)**: 1") + "- **未完成**: 1") == "FAIL"


def test_check_classifier_uses_explicit_markers_only():
    assert classify_check("integrity", "**是否CNAS**：PASS 是\n> **状态**：REVIEW 数据不完整") == "REVIEW"
    assert classify_check("location", "### 结论\n- 判定: **FAIL**") == "FAIL"
    assert classify_check("environment", "| 温度 | PASS |\n| 湿度 | FAIL |") == "FAIL"
    assert classify_check("cycle", "**[REVIEW / 政策兜底]**") == "REVIEW"
    assert classify_check("cycle", "| 周期 | PASS |\n> [错误] 日期逻辑不满足") == "FAIL"
    assert classify_check("parameter", "## 最终核验统计\n- **通过(PASS)**: 4 个测量点\n- **失败(FAIL)**: 0 个测量点\n- **需人工复核(REVIEW)**: 1 个测量点\n- **总数**: 5 个测量点") == "REVIEW"
    assert classify_check("parameter", "PASS appears in a candidate table") == "UNKNOWN"


def test_analytics_keeps_unknown_separate_and_counts_checks():
    rows = [
        {
            "task_id": "one", "filename": "one.pdf", "status": "completed",
            "created_at": "2026-11-12T16:10:00+00:00", "updated_at": "2026-11-12T16:12:00+00:00",
            "finished_at": "2026-11-12T16:12:00+00:00", "report_intro": "# 全流程智能核验报告",
            "checks": {
                "integrity": "- 仪器名称：示波器\n> **状态**：PASS 信息完整",
                "environment": "| 温度 | PASS |", "location": "- 判定: **PASS**",
                "cycle": "| 校准周期 | PASS |",
                "parameter": "## 最终核验统计\n- **通过(PASS)**: 5 个测量点\n- **失败(FAIL)**: 0 个测量点\n- **总数**: 5 个测量点",
            },
        },
        {
            "task_id": "two", "filename": "two.pdf", "status": "completed",
            "created_at": "2026-11-13T01:10:00+00:00", "updated_at": "2026-11-13T01:11:00+00:00",
            "finished_at": "2026-11-13T01:11:00+00:00", "report_intro": "# 全流程智能核验报告", "checks": {},
        },
        {
            "task_id": "dry", "filename": "dry.pdf", "status": "completed",
            "created_at": "2026-11-13T01:10:00+00:00", "updated_at": "2026-11-13T01:11:00+00:00",
            "finished_at": None, "report_intro": "# Dry Run Verification Report", "checks": {},
        },
    ]
    result = build_analytics(rows, start="2026-11-13", end="2026-11-13")
    assert result["total"] == 2
    assert result["outcomes"]["PASS"] == 1
    assert result["outcomes"]["UNKNOWN"] == 1
    assert result["daily"][0]["total"] == 2
    assert result["check_counts"]["integrity"]["PASS"] == 1
    assert result["scatter"][0]["points"] == 5
    assert result["scatter"][0]["seconds"] == 120
    assert result["instruments"] == ["未识别", "示波器"]
    assert result["portrait"] == []


def test_portrait_counts_each_concerned_certificate_once():
    base = {
        "status": "completed", "created_at": "2026-11-13T01:10:00+00:00",
        "updated_at": "2026-11-13T01:11:00+00:00", "finished_at": "2026-11-13T01:11:00+00:00",
        "report_intro": "# 核验报告",
    }
    rows = [
        {**base, "task_id": "review", "filename": "review.pdf", "checks": {
            "integrity": "> **状态**：PASS", "location": "- 判定: **PASS**",
            "environment": "| 温度 | PASS |", "cycle": "| 周期 | REVIEW |",
            "parameter": "## 最终核验统计\n- **通过(PASS)**: 1\n- **失败(FAIL)**: 0\n- **需人工复核(REVIEW)**: 1",
        }},
        {**base, "task_id": "fail", "filename": "fail.pdf", "checks": {
            "integrity": "> **状态**：PASS", "location": "- 判定: **FAIL**",
            "environment": "| 温度 | FAIL |", "cycle": "| 周期 | PASS |",
            "parameter": "## 最终核验统计\n- **通过(PASS)**: 1\n- **失败(FAIL)**: 1",
        }},
        {**base, "task_id": "error", "filename": "error.pdf", "status": "failed", "checks": {}},
    ]
    result = build_analytics(rows, start="2026-11-13", end="2026-11-13")
    assert result["outcomes"]["REVIEW"] == 1
    assert result["outcomes"]["FAIL"] == 1
    assert result["outcomes"]["ERROR"] == 1
    assert {item["key"]: item["count"] for item in result["portrait"]} == {
        "cycle_review": 1, "parameter_fail": 1, "system_error": 1,
    }
    assert sum(item["count"] for item in result["portrait"]) == 3
