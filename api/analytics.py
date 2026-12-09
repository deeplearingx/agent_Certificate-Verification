"""Conservative analytics over persisted verification results.

Check modules currently return Markdown. Only explicit result markers are
classified; ambiguous or missing output is kept as UNKNOWN.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any


CHECKS = {
    "integrity": "信息完整性",
    "environment": "环境条件",
    "location": "校准地点",
    "cycle": "校准周期",
    "parameter": "参数与不确定度",
}
STATUSES = ("PASS", "REVIEW", "FAIL", "ERROR", "UNKNOWN")
CN_TIMEZONE = timezone(timedelta(hours=8))
PORTRAIT_BUCKETS = (
    ("cycle_review", "周期需复核", "REVIEW"),
    ("parameter_review", "参数需复核", "REVIEW"),
    ("location_review", "地点需复核", "REVIEW"),
    ("other_review", "其他需复核", "REVIEW"),
    ("parameter_fail", "参数不通过", "FAIL"),
    ("location_fail", "地点不通过", "FAIL"),
    ("environment_fail", "环境不通过", "FAIL"),
    ("other_fail", "其他不通过", "FAIL"),
    ("system_error", "核验异常", "ERROR"),
)


def _priority(values: list[str]) -> str:
    for status in ("ERROR", "FAIL", "REVIEW", "PASS"):
        if status in values:
            return status
    return "UNKNOWN"


def classify_check(key: str, content: str | None) -> str:
    if not content:
        return "UNKNOWN"
    if key == "integrity":
        marker = re.search(r"\*\*状态\*\*[：:]\s*(PASS|REVIEW|FAIL|ERROR)\b", content)
        return marker.group(1) if marker else "UNKNOWN"
    if key == "location":
        marker = re.search(r"-\s*判定:\s*\*\*(PASS|REVIEW|FAIL|ERROR)\*\*", content)
        return marker.group(1) if marker else "UNKNOWN"
    if key == "parameter":
        summary = content.rsplit("最终核验统计", 1)[-1]
        if summary == content:
            return "UNKNOWN"
        summary = re.split(r"\n(?:---|##\s*依据级明细)", summary, maxsplit=1)[0]
        counts = {
            "PASS": r"\*\*通过\(PASS\)\*\*:\s*(\d+)",
            "FAIL": r"\*\*失败\(FAIL\)\*\*:\s*(\d+)",
            "REVIEW": r"\*\*需人工复核\(REVIEW\)\*\*:\s*(\d+)",
            "ERROR": r"\*\*错误\(ERROR\)\*\*:\s*(\d+)",
        }
        found = {status: int(match.group(1)) for status, pattern in counts.items() if (match := re.search(pattern, summary))}
        policy = re.search(r"\*\*策略放行\(PASS\)\*\*:\s*(\d+)", summary)
        if policy and int(policy.group(1)) > 0:
            found["PASS"] = found.get("PASS", 0) + int(policy.group(1))
        pending = re.search(r"\*\*未完成\*\*:\s*(\d+)", summary)
        if pending and int(pending.group(1)) > 0:
            found["REVIEW"] = found.get("REVIEW", 0) + int(pending.group(1))
        if not found or not any(found.values()):
            return "UNKNOWN"
        return _priority([status for status, count in found.items() if count > 0])
    # Environment and cycle outputs contain explicit status cells and callouts.
    markers = re.findall(r"\|\s*(PASS|REVIEW|FAIL|ERROR)\s*\|", content)
    markers += re.findall(r">\s*\*\*(?:🔴\s*)?(PASS|REVIEW|FAIL|ERROR)\b", content)
    markers += re.findall(r"\*\*\[(REVIEW)\s*/", content)
    if key == "cycle" and re.search(r">\s*\[错误\]", content):
        markers.append("FAIL")
    return _priority(markers)


def overall_outcome(checks: dict[str, str | None]) -> str:
    """Single task-level conclusion derived from the five checks."""
    statuses = [classify_check(key, (checks or {}).get(key)) for key in CHECKS]
    if any(status in statuses for status in ("ERROR", "FAIL", "REVIEW")):
        return _priority(statuses)
    return "UNKNOWN" if "UNKNOWN" in statuses else "PASS"


def instrument_type(checks: dict[str, str | None]) -> str:
    text = checks.get("integrity") or ""
    marker = re.search(r"^-\s*仪器名称[：:]\s*(.+)$", text, re.MULTILINE)
    name = marker.group(1).strip() if marker else ""
    for keyword in ("示波器", "信号发生器", "功率计", "频率计", "万用表", "频谱分析仪"):
        if keyword in name:
            return keyword
    return "其他仪器" if name and name not in {"N/A", "unknown"} else "未识别"


def parameter_points(checks: dict[str, str | None]) -> int | None:
    text = checks.get("parameter") or ""
    summary = text.rsplit("最终核验统计", 1)[-1]
    if summary == text:
        return None
    marker = re.search(r"\*\*总数\*\*:\s*(\d+)\s*个测量点", summary)
    return int(marker.group(1)) if marker else None


def portrait_bucket(outcome: str, statuses: dict[str, str]) -> str | None:
    if outcome == "ERROR":
        return "system_error"
    if outcome == "FAIL":
        for key in ("parameter", "location", "environment"):
            if statuses[key] == "FAIL":
                return f"{key}_fail"
        return "other_fail"
    if outcome == "REVIEW":
        for key in ("cycle", "parameter", "location"):
            if statuses[key] == "REVIEW":
                return f"{key}_review"
        return "other_review"
    return None


def _local_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(CN_TIMEZONE).date().isoformat()
    except ValueError:
        return None


def _duration_seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    try:
        return max(0.0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())
    except ValueError:
        return None


def build_analytics(rows: list[dict[str, Any]], *, start: str, end: str, instrument: str = "") -> dict[str, Any]:
    check_counts: dict[str, Counter[str]] = {key: Counter() for key in CHECKS}
    category_checks: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: {key: Counter() for key in CHECKS})
    outcomes: Counter[str] = Counter()
    issues: Counter[tuple[str, str]] = Counter()
    portrait_counts: Counter[str] = Counter()
    portrait_check_counts: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: {key: Counter() for key in CHECKS})
    daily: dict[str, Counter[str]] = defaultdict(Counter)
    scatter: list[dict[str, Any]] = []
    attention: list[dict[str, Any]] = []
    available_instruments: set[str] = set()
    included = 0
    for row in rows:
        day = _local_date(row.get("created_at"))
        if day is None or not (start <= day <= end):
            continue
        checks = row.get("checks") or {}
        category = instrument_type(checks)
        # Dry runs and unfinished tasks have no certificate verdict.
        if row.get("status") in {"pending", "running", "cancelling", "cancelled"}:
            continue
        if (row.get("report_intro") or "").startswith("# Dry Run Verification Report"):
            continue
        available_instruments.add(category)
        if instrument and category != instrument:
            continue
        included += 1
        statuses = {key: classify_check(key, checks.get(key)) for key in CHECKS}
        if row.get("status") == "failed":
            outcome = "ERROR"
        elif not any(value != "UNKNOWN" for value in statuses.values()):
            outcome = "UNKNOWN"
        elif "ERROR" in statuses.values():
            outcome = "ERROR"
        elif "FAIL" in statuses.values():
            outcome = "FAIL"
        elif "REVIEW" in statuses.values():
            outcome = "REVIEW"
        elif "UNKNOWN" in statuses.values():
            outcome = "UNKNOWN"
        else:
            outcome = "PASS"
        outcomes[outcome] += 1
        bucket = portrait_bucket(outcome, statuses)
        if bucket:
            portrait_counts[bucket] += 1
            for key, status in statuses.items():
                portrait_check_counts[bucket][key][status] += 1
        daily[day]["total"] += 1
        daily[day][outcome] += 1
        for key, status in statuses.items():
            check_counts[key][status] += 1
            category_checks[category][key][status] += 1
            if status in {"REVIEW", "FAIL", "ERROR"}:
                issues[(key, status)] += 1
        if row.get("status") == "failed":
            issues[("execution", "ERROR")] += 1
        if outcome == "UNKNOWN":
            issues[("unknown", "UNKNOWN")] += 1
        duration = _duration_seconds(row.get("created_at"), row.get("finished_at") or row.get("updated_at"))
        points = parameter_points(checks)
        if duration is not None and points is not None:
            scatter.append({"task_id": row["task_id"], "filename": row["filename"], "points": points, "seconds": round(duration, 1), "outcome": outcome})
        if outcome in {"REVIEW", "FAIL", "ERROR", "UNKNOWN"}:
            attention.append({"task_id": row["task_id"], "filename": row["filename"], "certificate_no": row.get("certificate_no"), "outcome": outcome, "instrument": category, "created_at": row["created_at"]})
    dates = []
    cursor = datetime.fromisoformat(start).date()
    last = datetime.fromisoformat(end).date()
    while cursor <= last:
        day = cursor.isoformat()
        dates.append({"date": day, "total": daily[day]["total"], **{status: daily[day][status] for status in STATUSES}})
        cursor += timedelta(days=1)
    matrix = []
    for category, item in sorted(category_checks.items()):
        for key in CHECKS:
            count = item[key]
            known = sum(count[status] for status in ("PASS", "REVIEW", "FAIL", "ERROR"))
            concern = sum(count[status] for status in ("REVIEW", "FAIL", "ERROR"))
            matrix.append({"instrument": category, "check": key, "rate": round(100 * concern / known, 1) if known else None, "count": known})
    issue_labels = {"REVIEW": "需复核", "FAIL": "不通过", "ERROR": "系统异常", "UNKNOWN": "待归类"}
    issue_items = [{"check": key, "status": status, "name": f"{CHECKS.get(key, '任务执行' if key == 'execution' else '核验结果')} · {issue_labels[status]}", "value": count} for (key, status), count in issues.most_common()]
    portrait = []
    for key, label, status in PORTRAIT_BUCKETS:
        if not portrait_counts[key]:
            continue
        dominant = {}
        for check in CHECKS:
            counts = portrait_check_counts[key][check]
            dominant[check] = max(STATUSES, key=lambda item: counts[item]) if counts else "UNKNOWN"
        portrait.append({"key": key, "label": label, "status": status, "count": portrait_counts[key], "checks": dominant})
    return {
        "start": start, "end": end, "total": included,
        "outcomes": {status: outcomes[status] for status in STATUSES},
        "daily": dates, "issues": issue_items, "portrait": portrait, "matrix": matrix,
        "instruments": sorted(available_instruments), "scatter": scatter,
        "attention": sorted(attention, key=lambda item: item["created_at"], reverse=True)[:20],
        "check_counts": {key: {status: check_counts[key][status] for status in STATUSES} for key in CHECKS},
    }
