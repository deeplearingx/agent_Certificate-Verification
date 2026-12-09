"""对 ``pdf/`` 下所有（嵌套）文件夹中的证书 PDF 执行全量核验并逐份落盘记录.

设计要点：

- **原位置核验**：参数核验的类别路由取自 PDF 父文件夹名（仪器子文件夹是
  ``pdf_category_aliases`` 的一级输入），因此绝不能把 PDF 拷平到 ``local_pdf``。
- **逐份落盘**：每完成一份 PDF 立即追加 ``records.csv`` 并重写 ``summary.md``，
  进程随时可被中断；重跑时按已有记录断点续跑（ERROR 的证书会重试）。
- **进程内顺序执行**：复用生产入口 ``run_verification``，嵌入模型只加载一次；
  单份证书异常只记 ERROR，不中断批次。
- 结果按顶层文件夹分组统计 PASS / FAIL / REVIEW（含跳过与系统错误），
  并从报告 ``# 【主结果】`` 段提取 FAIL / REVIEW 的条目级原因。

用法（必须使用 docverify-gpu 环境）::

    D:/conda_envs/docverify-gpu/python.exe scripts/e2e_pdf_folders_verify.py
    D:/conda_envs/docverify-gpu/python.exe scripts/e2e_pdf_folders_verify.py --only-folder 频率计
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_app.windows_error_mode import suppress_windows_crash_dialogs

suppress_windows_crash_dialogs()

from langchain_app.utils.runtime_cache import apply_default_windows_ai_cache_env

apply_default_windows_ai_cache_env()

from langchain_app.core import PipelineHooks, run_verification, load_shared_embedder
from langchain_app.utils import get_app_config

ARTIFACT_ROOT = PROJECT_ROOT / "test_artifacts" / "e2e_pdf_folders"
DEFAULT_PDF_ROOT = PROJECT_ROOT / "pdf"

# 与 scripts/e2e_time_frequency_test.py 保持一致：只取跨依据归并后的主结果段。
PRIMARY_RESULT_PATTERN = re.compile(r"(?ms)^# 【主结果】.*?(?=^## 依据级明细\s*$|\Z)")
PASS_PATTERN = re.compile(r"- \*\*通过\(PASS\)\*\*: (\d+)")
POLICY_PASS_PATTERN = re.compile(r"- \*\*策略放行\(PASS\)\*\*: (\d+)")
FAIL_PATTERN = re.compile(r"- \*\*失败\(FAIL\)\*\*: (\d+)")
REVIEW_PATTERNS = (
    re.compile(r"- \*\*需人工复核\(REVIEW\)\*\*: (\d+)"),
    re.compile(r"- \*\*KB未覆盖型待人工核验\*\*: (\d+)"),
    re.compile(r"- \*\*源字段缺口型待人工核验\*\*: (\d+)"),
    re.compile(r"- \*\*语义/选择歧义型待人工核验\*\*: (\d+)"),
    re.compile(r"- \*\*其他待人工核验\*\*: (\d+)"),
)
PENDING_PATTERN = re.compile(r"- \*\*未完成\*\*: (\d+)")
TOTAL_POINTS_PATTERN = re.compile(r"- \*\*总数\*\*: (\d+) 个测量点")
SKIP_MARKERS = ("# [跳过]", "# [终止]")
REASON_ROW_MAX = 6
REASON_TEXT_MAX = 600

CSV_FIELDS = [
    "run_id", "top_folder", "rel_path", "status", "pass", "policy_pass",
    "fail", "review", "duration_s", "reasons", "review_reason_codes",
    "evidence_locations", "llm_calls", "llm_elapsed_ms", "report_snapshot",
    "measurement_points", "sha256", "duplicate_of", "log", "finished_at",
]
TERMINAL_STATUSES = {"PASS", "FAIL", "REVIEW", "SKIP"}


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def parse_report(report: str) -> dict:
    """从报告文本提取参数核验计数、整体状态与 FAIL/REVIEW 条目级原因。"""
    result = {
        "status": "PASS", "pass": 0, "policy_pass": 0, "fail": 0, "review": 0,
        "reasons": "", "notes": "", "review_reason_codes": "", "evidence_locations": "",
        "measurement_points": 0,
    }
    text = report or ""
    if any(marker in text for marker in SKIP_MARKERS):
        result["status"] = "SKIP"
        result["reasons"] = "非 CNAS 证书，输出跳过报告"
        return result

    # A pipeline exception is not a measurement-point review.  Keep system
    # failures visible as ERROR so they can be retried and do not inflate the
    # REVIEW counts used to assess certificate decisions.
    pipeline_error = re.search(
        r"(?ims)^##\s*流程异常\s*(.*?)(?=^#|\Z)",
        text,
    )
    if pipeline_error:
        details = "；".join(
            line.strip().lstrip("- >")
            for line in pipeline_error.group(1).splitlines()
            if line.strip()
        )
        result["status"] = "ERROR"
        result["reasons"] = (details or "核验流程异常")[:REASON_TEXT_MAX]
        return result

    primary = PRIMARY_RESULT_PATTERN.search(text)
    notes: list[str] = []
    if "PDF_PARSE_FALLBACK" in text or "## PDF -> MD 降级" in text:
        notes.append("PyMuPDF降级解析(参数结论需人工复核)")

    if primary:
        block = primary.group(0)
        result["pass"] = int(PASS_PATTERN.findall(block)[0]) if PASS_PATTERN.findall(block) else 0
        policy = POLICY_PASS_PATTERN.findall(block)
        result["policy_pass"] = int(policy[0]) if policy else 0
        fails = FAIL_PATTERN.findall(block)
        result["fail"] = int(fails[0]) if fails else 0
        total_review = REVIEW_PATTERNS[0].findall(block)
        result["review"] = (
            int(total_review[0]) if total_review
            else sum(int(v) for pattern in REVIEW_PATTERNS[1:] for v in pattern.findall(block))
        )
        total_points = TOTAL_POINTS_PATTERN.findall(block)
        result["measurement_points"] = int(total_points[0]) if total_points else 0
        pending_match = PENDING_PATTERN.search(block)
        pending_count = int(pending_match.group(1)) if pending_match else 0
        reasons = _extract_reason_rows(block)
        result["review_reason_codes"] = ";".join(
            dict.fromkeys(re.findall(r"原因码\s+([A-Za-z0-9_.-]+)", block))
        )
        result["evidence_locations"] = "; ".join(
            dict.fromkeys(
                value.strip()
                for value in re.findall(r"原文位置\s+([^；\n|]+)", block)
                if value.strip()
            )
        )
        if result["review"] and not reasons:
            reasons.append("待人工核验条目(见报告统计行)")
        result["reasons"] = "；".join(reasons)[:REASON_TEXT_MAX]
        if result["fail"] > 0:
            result["status"] = "FAIL"
        elif result["review"] > 0 or pending_count > 0:
            result["status"] = "REVIEW"
            if pending_count:
                result["reasons"] = (result["reasons"] + f"；未完成 {pending_count} 个测量点").strip("；")
        elif result["pass"] + result["policy_pass"] > 0:
            result["status"] = "PASS"
        else:
            result["status"] = "REVIEW"
            result["reasons"] = (result["reasons"] + "；主结果无计数条目")[:REASON_TEXT_MAX]
    else:
        # 没有参数主结果段（例如完整性核验不通过提前终止）：退回检查各段结论。
        verdict, note = _fallback_section_verdict(text)
        result["status"] = verdict
        result["reasons"] = note[:REASON_TEXT_MAX]
        notes.append("无参数主结果段")

    if notes:
        result["notes"] = "；".join(notes)
        if result["status"] == "PASS" and "降级" in result["notes"]:
            result["status"] = "REVIEW"
            result["reasons"] = (result["reasons"] + "；降级解析证书需人工复核")[:REASON_TEXT_MAX]
    return result


def _extract_reason_rows(block: str) -> list[str]:
    """提取主结果段中判定为 FAIL / REVIEW 的表格行，压缩成原因短句。"""
    reasons: list[str] = []
    for raw in block.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        if "| FAIL |" not in line and "| REVIEW |" not in line:
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 13:
            continue
        point, cert_err, allowed, verdict = cells[2], cells[8], cells[9], cells[12]
        note = cells[13].split("<br>")[0].strip("` ") if len(cells) > 13 else ""
        reason = f"{point}: 证书值 {cert_err} vs 允许 {allowed} → {verdict}"
        if note:
            reason += f" ({note[:60]})"
        reasons.append(reason)
        if len(reasons) >= REASON_ROW_MAX:
            break
    return reasons


def _llm_usage_for_document(config, pdf_stem: str, *, since: float | None = None) -> tuple[int, float]:
    """Summarize repair, planner and auditor requests recorded for one PDF."""
    calls = 0
    elapsed_ms = 0.0
    trace_path = Path(config.final_reports_dir) / "_planner_traces" / f"Report_{pdf_stem}.json"
    try:
        payload = json.loads(trace_path.read_text(encoding="utf-8")) if since is None or trace_path.stat().st_mtime >= since else {}
    except (OSError, json.JSONDecodeError):
        payload = {}
    traces = payload.get("traces", []) if isinstance(payload, dict) else []
    for trace in traces:
        request = trace.get("request") if isinstance(trace, dict) else None
        if not isinstance(request, dict):
            continue
        stage = str(request.get("error_stage") or "")
        attempt_count = int(request.get("attempt_count") or 0)
        if attempt_count == 0 and (request.get("ok") or stage not in {"client_missing", "client_init"}):
            attempt_count = 1
        calls += attempt_count
        try:
            elapsed_ms += float(request.get("elapsed_ms") or 0.0)
        except (TypeError, ValueError):
            pass

    json_path = Path(config.local_json_dir) / f"{pdf_stem}.json"
    try:
        parsed_json = json.loads(json_path.read_text(encoding="utf-8")) if since is None or json_path.stat().st_mtime >= since else {}
    except (OSError, json.JSONDecodeError):
        parsed_json = {}
    rows = parsed_json.get("依据参数_中间数据", []) if isinstance(parsed_json, dict) else []
    for row in rows if isinstance(rows, list) else []:
        parser_meta = row.get("__parser_meta", {}) if isinstance(row, dict) else {}
        if not isinstance(parser_meta, dict):
            continue
        calls += int(parser_meta.get("llm_fallback_request_count") or 0)
        try:
            elapsed_ms += float(parser_meta.get("llm_fallback_elapsed_ms") or 0.0)
        except (TypeError, ValueError):
            pass
    return calls, round(elapsed_ms, 1)


def _fallback_section_verdict(text: str) -> tuple[str, str]:
    """无主结果段时按完整性/周期/地点段的结论行判定整体状态。"""
    conclusion_blocks = []
    for header in ("## 五、综合结论", "## [智能] 智能核验结论", "### 结论"):
        match = re.search(rf"(?ms)^{re.escape(header)}.*?(?=^#|\Z)", text)
        if match:
            body = " / ".join(
                line.strip() for line in match.group(0).splitlines()
                if line.strip() and not line.startswith("#")
            )
            conclusion_blocks.append(body[:200])
    joined = " ".join(conclusion_blocks)
    if re.search(r"失败|不通过|不一致|无法通过", joined):
        return "FAIL", joined
    if re.search(r"需人工|待人工|无法判断|建议人工|缺少", joined):
        return "REVIEW", joined
    if conclusion_blocks:
        return "PASS", joined
    return "REVIEW", "报告缺少可解析的结论段"


def discover_pdfs(pdf_root: Path) -> list[Path]:
    return sorted(
        (path.resolve() for path in pdf_root.rglob("*.pdf")),
        key=lambda path: str(path).casefold(),
    )


def top_folder_of(pdf_root: Path, pdf: Path) -> str:
    try:
        return pdf.relative_to(pdf_root).parts[0]
    except ValueError:
        return "(root)"


def group_pdf_paths_by_sha256(pdfs: list[Path]) -> list[tuple[str, Path, list[Path]]]:
    """Reuse results only for identical bytes under the same routing category."""
    grouped: dict[tuple[str, str], list[Path]] = {}
    for pdf in pdfs:
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        grouped.setdefault((digest, pdf.parent.name.casefold()), []).append(pdf.resolve())
    return [(digest, paths[0], paths[1:]) for (digest, _), paths in grouped.items()]


def matching_source_records(done: dict[str, dict], expected_sha_by_path: dict[str, str]) -> tuple[dict[str, dict], list[str]]:
    """Keep resume records only when their current source PDF bytes still match."""
    matching: dict[str, dict] = {}
    stale: list[str] = []
    for rel_path, record in done.items():
        expected = expected_sha_by_path.get(rel_path)
        if expected and record.get("sha256") == expected:
            matching[rel_path] = record
        elif rel_path in expected_sha_by_path:
            stale.append(rel_path)
    return matching, stale


def _snapshot_path(reports_dir: Path, pdf: Path) -> Path:
    try:
        relative = pdf.resolve().relative_to(PROJECT_ROOT)
    except ValueError:
        relative = Path(pdf.name)
    return reports_dir / relative.with_suffix(".md")


def _linked_duplicate_record(
    source_record: dict,
    *,
    duplicate_pdf: Path,
    pdf_root: Path,
    reports_dir: Path,
    digest: str,
    run_id: str,
) -> dict:
    """Mirror a result to an identical path without adding evidence or LLM calls."""
    duplicate_rel_path = str(duplicate_pdf.resolve().relative_to(PROJECT_ROOT)).replace("\\", "/")
    source_snapshot = Path(source_record.get("report_snapshot") or "")
    duplicate_snapshot = _snapshot_path(reports_dir, duplicate_pdf)
    if source_snapshot.is_file():
        duplicate_snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_snapshot, duplicate_snapshot)

    duplicate = dict(source_record)
    duplicate.update({
        "run_id": run_id,
        "top_folder": top_folder_of(pdf_root, duplicate_pdf),
        "rel_path": duplicate_rel_path,
        "duration_s": 0,
        "llm_calls": 0,
        "llm_elapsed_ms": 0,
        "report_snapshot": str(duplicate_snapshot) if duplicate_snapshot.is_file() else "",
        "sha256": digest,
        "duplicate_of": source_record.get("rel_path", ""),
        "log": "",
        "finished_at": datetime.now().isoformat(timespec="seconds"),
    })
    return duplicate


def load_done_records(csv_path: Path) -> dict[str, dict]:
    """已完成的终态记录（PASS/FAIL/REVIEW/SKIP），用于断点续跑。"""
    done: dict[str, dict] = {}
    if not csv_path.exists():
        return done
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("status") in TERMINAL_STATUSES:
                done[row["rel_path"]] = row
    return done


def append_record(csv_path: Path, record: dict) -> None:
    is_new = not csv_path.exists()
    if not is_new:
        with csv_path.open("r", encoding="utf-8", newline="") as existing:
            header = next(csv.reader(existing), [])
        if header != CSV_FIELDS:
            raise ValueError("records.csv schema changed; resume with a new --run-id")
    with csv_path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow({key: record.get(key, "") for key in CSV_FIELDS})
        handle.flush()
        os.fsync(handle.fileno())


def write_summary(summary_path: Path, run_id: str, records: list[dict],
                  pending: list[str], started_at: str, *,
                  total_paths: int | None = None,
                  unique_certificates: int | None = None) -> None:
    """每份 PDF 完成后重写汇总：按顶层文件夹统计数量并给出原因。"""
    finished = bool(not pending)
    run_records = [record for record in records if not record.get("duplicate_of")]
    unique_records: dict[str, dict] = {}
    status_priority = {"PASS": 0, "SKIP": 1, "REVIEW": 2, "FAIL": 3, "ERROR": 4}
    for record in run_records:
        key = record.get("sha256") or record.get("rel_path")
        previous = unique_records.get(key)
        if previous is None or status_priority.get(record.get("status"), 4) > status_priority.get(previous.get("status"), 4):
            unique_records[key] = record
    primary_records = list(unique_records.values())
    path_count = total_paths if total_paths is not None else len(records) + len(pending)
    unique_count = (
        unique_certificates
        if unique_certificates is not None
        else len({record.get("sha256") or record.get("rel_path") for record in primary_records})
    )
    unique_completed = len({record.get("sha256") or record.get("rel_path") for record in primary_records})
    unique_measurement_points = sum(int(record.get("measurement_points") or 0) for record in primary_records)
    unique_llm_calls = sum(int(record.get("llm_calls") or 0) for record in run_records)
    unique_llm_elapsed = sum(float(record.get("llm_elapsed_ms") or 0) for record in run_records)
    lines = [
        f"# PDF 全量核验汇总（run_id: {run_id}）",
        "",
        f"- 状态: {'已完成（存在错误，需续跑）' if finished and any(r.get('status') == 'ERROR' for r in records) else '已完成' if finished else '运行中（可中断，重跑自动续）'}",
        f"- 开始时间: {started_at} ｜ 更新时间: {datetime.now().isoformat(timespec='seconds')}",
        f"- 文件路径数: {path_count}",
        f"- 去重证书数: {unique_count}",
        f"- 路径进度: 已记录 {len({record.get('rel_path') for record in records})}/{path_count}，剩余 {len(pending)} 条路径",
        f"- 唯一证书进度: 已核验 {unique_completed}/{unique_count}",
        f"- 唯一证书测量点数: {unique_measurement_points}",
        f"- LLM调用: {unique_llm_calls} 次，累计等待 {unique_llm_elapsed / 1000:.1f} 秒（仅行修补、Planner 和语义审计的已记录调用）",
        "- 状态统计以参数主结果为准；整份证书的环境、地点、周期等结论请查阅各报告。同一 PDF 多条路径结果不同时，去重统计采用最高风险状态。",
        "",
    ]
    folders: dict[str, list[dict]] = {}
    for record in records:
        folders.setdefault(record["top_folder"], []).append(record)
    lines.append("| 文件夹 | PDF数 | PASS | FAIL | REVIEW | SKIP | ERROR | 主要原因（FAIL/REVIEW） |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for folder in sorted(folders):
        rows = folders[folder]
        counts = {s: sum(1 for r in rows if r["status"] == s)
                  for s in ("PASS", "FAIL", "REVIEW", "SKIP", "ERROR")}
        cause: dict[str, int] = {}
        for row in rows:
            if row["status"] in ("FAIL", "REVIEW") and row.get("reasons"):
                head = row["reasons"].split("；")[0][:40]
                cause[head] = cause.get(head, 0) + 1
        cause_text = "；".join(f"{k}×{v}" for k, v in
                              sorted(cause.items(), key=lambda item: -item[1])[:3])
        lines.append(
            f"| {folder} | {len(rows)} | {counts['PASS']} | {counts['FAIL']} | "
            f"{counts['REVIEW']} | {counts['SKIP']} | {counts['ERROR']} | {cause_text} |"
        )
    unique_counts = {
        status: sum(1 for row in primary_records if row.get("status") == status)
        for status in ("PASS", "FAIL", "REVIEW", "SKIP", "ERROR")
    }
    lines += [
        "",
        "## 去重证书统计",
        "",
        "| 唯一证书 PASS | FAIL | REVIEW | SKIP | ERROR | 唯一测量点数 |",
        "|---:|---:|---:|---:|---:|---:|",
        f"| {unique_counts['PASS']} | {unique_counts['FAIL']} | {unique_counts['REVIEW']} | "
        f"{unique_counts['SKIP']} | {unique_counts['ERROR']} | {unique_measurement_points} |",
        "",
    ]
    lines += ["", "## 明细", ""]
    for folder in sorted(folders):
        lines.append(f"### {folder}")
        lines.append("| PDF | 状态 | pass | 放行 | fail | review | 耗时(s) | 原因 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for row in folders[folder]:
            reason = (row.get("reasons") or "")[:160].replace("|", "\\|")
            duplicate_note = (
                f" 重复于 {row['duplicate_of']}（不重复计证据）"
                if row.get("duplicate_of") else ""
            )
            lines.append(
                f"| {Path(row['rel_path']).name} | {row['status']} | {row.get('pass', '')} | "
                f"{row.get('policy_pass', '')} | {row.get('fail', '')} | {row.get('review', '')} | "
                f"{row.get('duration_s', '')} | {reason}{duplicate_note} |"
            )
        lines.append("")
    if pending:
        lines.append("## 待处理（中断后重跑将从此继续）")
        lines += [f"- {item}" for item in pending]
    summary_path.write_text("\n".join(lines), encoding="utf-8")


def make_hooks(log_handle):
    def _stamp(message: str) -> str:
        return f"[{datetime.now().strftime('%H:%M:%S')}] {message}"

    return PipelineHooks(
        set_status=lambda msg: (print(_stamp(msg), flush=True),
                                log_handle.write(_stamp(msg) + "\n")),
        set_progress=lambda value: None,
        info=lambda msg: log_handle.write(_stamp(f"INFO {msg}") + "\n"),
        warning=lambda msg: log_handle.write(_stamp(f"WARN {msg}") + "\n"),
        error=lambda msg: log_handle.write(_stamp(f"ERROR {msg}") + "\n"),
        success=lambda msg: log_handle.write(_stamp(f"OK {msg}") + "\n"),
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pdf-root", type=Path, default=DEFAULT_PDF_ROOT)
    parser.add_argument("--run-id", default=None, help="默认 pdfall_时间戳；同 run-id 重跑续传")
    parser.add_argument("--only-folder", default=None, help="只处理指定顶层文件夹")
    parser.add_argument("--limit", type=int, default=None, help="本次最多处理多少份（调试用）")
    parser.add_argument("--force", action="store_true", help="忽略已有记录全部重跑")
    return parser.parse_args()


def main() -> int:
    _reconfigure_stdio()
    # Match the API's killable MinerU worker while honoring operator overrides.
    os.environ.setdefault("DOC_VERIFICATION_MINERU_SUBPROCESS", "1")
    os.environ.setdefault("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", "600")
    args = parse_args()
    pdf_root = args.pdf_root.resolve()
    run_id = args.run_id or datetime.now().strftime("pdfall_%Y%m%d_%H%M%S")
    run_dir = ARTIFACT_ROOT / run_id
    logs_dir = run_dir / "logs"
    reports_dir = run_dir / "reports"
    for directory in (logs_dir, reports_dir):
        directory.mkdir(parents=True, exist_ok=True)
    csv_path = run_dir / "records.csv"
    summary_path = run_dir / "summary.md"

    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", newline="") as existing:
            header = next(csv.reader(existing), [])
        if header != CSV_FIELDS:
            print(f"[ERROR] records.csv schema mismatch for run {run_id}; choose a new --run-id")
            return 2

    config = get_app_config()
    config.ensure_directories()
    started_at = datetime.now().isoformat(timespec="seconds")

    pdfs = discover_pdfs(pdf_root)
    if args.only_folder:
        pdfs = [p for p in pdfs if top_folder_of(pdf_root, p) == args.only_folder]
    if not pdfs:
        print(f"[ERROR] no PDFs found under {pdf_root}")
        return 1

    groups = group_pdf_paths_by_sha256(pdfs)
    unique_certificates = len({digest for digest, _, _ in groups})
    sha_by_path = {
        str(path.relative_to(PROJECT_ROOT)).replace("\\", "/"): digest
        for digest, representative, duplicates in groups
        for path in [representative, *duplicates]
    }
    loaded_done = {} if args.force else load_done_records(csv_path)
    outside_scope = sorted(set(loaded_done) - set(sha_by_path))
    if outside_scope:
        print(f"[ERROR] run-id scope differs from this PDF selection; choose a new --run-id")
        return 2
    done, stale_records = matching_source_records(loaded_done, sha_by_path)
    if stale_records:
        print(f"[run {run_id}] source bytes changed; rechecking {len(stale_records)} recorded paths")
    records: list[dict] = list(done.values())
    done_paths = set(done)

    # If a run stopped between writing the representative and its duplicate
    # paths, finish the path-level records without re-running the document.
    for digest, representative, duplicates in groups:
        group_paths = [representative, *duplicates]
        group_rel_paths = [str(path.relative_to(PROJECT_ROOT)).replace("\\", "/") for path in group_paths]
        source_record = next(
            (done[path] for path in group_rel_paths if path in done and not done[path].get("duplicate_of")),
            None,
        )
        if source_record is None:
            continue
        source_record["sha256"] = digest
        source_rel_path = source_record["rel_path"]
        for path, rel_path in zip(group_paths, group_rel_paths):
            if rel_path == source_rel_path or rel_path in done_paths:
                continue
            linked = _linked_duplicate_record(
                source_record,
                duplicate_pdf=path,
                pdf_root=pdf_root,
                reports_dir=reports_dir,
                digest=digest,
                run_id=run_id,
            )
            append_record(csv_path, linked)
            records.append(linked)
            done[rel_path] = linked
            done_paths.add(rel_path)

    queue = []
    for group in groups:
        _, representative, duplicates = group
        group_rel_paths = [
            str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
            for path in [representative, *duplicates]
        ]
        if not any(rel_path in done_paths for rel_path in group_rel_paths):
            queue.append(group)
    if args.limit:
        queue = queue[: args.limit]

    print(f"[run {run_id}] PDF root={pdf_root} paths={len(pdfs)} "
          f"unique_sha256={unique_certificates} done(paths)={len(done_paths)} todo(routing groups)={len(queue)}")
    print(f"[run {run_id}] artifacts: {run_dir}")

    embedder = None
    if queue:
        print(f"[run {run_id}] loading embedder once: {config.embed_model_path}")
        embedder = load_shared_embedder(str(config.embed_model_path))

    for index, (digest, pdf_path, duplicate_paths) in enumerate(queue, start=1):
        rel_path = str(pdf_path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        top_folder = top_folder_of(pdf_root, pdf_path)
        log_path = logs_dir / f"{index:03d}_{pdf_path.stem}.log"
        print(
            f"\n[{index}/{len(queue)}] {rel_path} start "
            f"(same-content paths={1 + len(duplicate_paths)})",
            flush=True,
        )
        started = time.time()
        record = {
            "run_id": run_id, "top_folder": top_folder, "rel_path": rel_path,
            "status": "ERROR", "pass": "", "policy_pass": "", "fail": "",
            "review": "", "duration_s": "", "reasons": "", "review_reason_codes": "",
            "evidence_locations": "", "llm_calls": "", "llm_elapsed_ms": "", "report_snapshot": "",
            "measurement_points": 0, "sha256": digest, "duplicate_of": "",
            "log": str(log_path), "finished_at": "",
        }
        try:
            with log_path.open("w", encoding="utf-8") as log_handle:
                hooks = make_hooks(log_handle)
                report = run_verification(
                    pdf_file_path=pdf_path,
                    config=config,
                    hooks=hooks,
                    stop_event=None,
                    embedder=embedder,
                )
            duration = round(time.time() - started, 1)
            record["duration_s"] = duration
            if not report:
                record["reasons"] = "run_verification 未返回报告"
            else:
                production_path = config.final_reports_dir / f"Report_{pdf_path.stem}.md"
                production_path.write_text(report, encoding="utf-8")
                snapshot = _snapshot_path(reports_dir, pdf_path)
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                snapshot.write_text(report, encoding="utf-8")
                record["report_snapshot"] = str(snapshot)
                parsed = parse_report(report)
                record.update({
                    "status": parsed["status"], "pass": parsed["pass"],
                    "policy_pass": parsed["policy_pass"], "fail": parsed["fail"],
                    "review": parsed["review"], "reasons": parsed["reasons"],
                    "review_reason_codes": parsed.get("review_reason_codes", ""),
                    "evidence_locations": parsed.get("evidence_locations", ""),
                    "measurement_points": parsed.get("measurement_points", 0),
                })
                record["llm_calls"], record["llm_elapsed_ms"] = _llm_usage_for_document(config, pdf_path.stem, since=started)
                trace_path = config.final_reports_dir / "_planner_traces" / f"Report_{pdf_path.stem}.json"
                if trace_path.is_file() and trace_path.stat().st_mtime >= started:
                    trace_snapshot = snapshot.with_suffix(".planner_trace.json")
                    shutil.copyfile(trace_path, trace_snapshot)
                if parsed["notes"]:
                    record["reasons"] = (record["reasons"] + "｜" + parsed["notes"])[:REASON_TEXT_MAX]
        except KeyboardInterrupt:
            print(f"\n[run {run_id}] interrupted by user at {rel_path}; records preserved")
            pending = [
                str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
                for path in pdfs
                if str(path.relative_to(PROJECT_ROOT)).replace("\\", "/") not in done_paths
            ]
            write_summary(
                summary_path, run_id, records, pending, started_at,
                total_paths=len(pdfs), unique_certificates=unique_certificates,
            )
            return 130
        except Exception as exc:
            record["duration_s"] = round(time.time() - started, 1)
            record["reasons"] = f"EXCEPTION {type(exc).__name__}: {exc}"[:REASON_TEXT_MAX]
            with log_path.open("a", encoding="utf-8") as log_handle:
                log_handle.write(traceback.format_exc())
        record["finished_at"] = datetime.now().isoformat(timespec="seconds")
        append_record(csv_path, record)
        records.append(record)
        done_paths.add(rel_path)
        for duplicate_pdf in duplicate_paths:
            linked = _linked_duplicate_record(
                record,
                duplicate_pdf=duplicate_pdf,
                pdf_root=pdf_root,
                reports_dir=reports_dir,
                digest=digest,
                run_id=run_id,
            )
            append_record(csv_path, linked)
            records.append(linked)
            done_paths.add(linked["rel_path"])
        pending = [
            str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
            for path in pdfs
            if str(path.relative_to(PROJECT_ROOT)).replace("\\", "/") not in done_paths
        ]
        write_summary(
            summary_path, run_id, records, pending, started_at,
            total_paths=len(pdfs), unique_certificates=unique_certificates,
        )
        print(f"[{index}/{len(queue)}] {rel_path} -> {record['status']} "
              f"pass={record['pass']} fail={record['fail']} review={record['review']} "
              f"({record['duration_s']}s)", flush=True)

    pending = [
        str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        for path in pdfs
        if str(path.relative_to(PROJECT_ROOT)).replace("\\", "/") not in done_paths
    ]
    write_summary(
        summary_path, run_id, records, pending, started_at,
        total_paths=len(pdfs), unique_certificates=unique_certificates,
    )
    label = "ALL DONE" if not pending else "PARTIAL"
    print(f"\n[run {run_id}] {label}. summary: {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
