"""Sequentially verify certificate PDFs under ``local_pdf``.

Each PDF is processed in an independent Python process so that one failed sample does
not stop the remaining samples.  Console output is streamed live and also saved to a
per-PDF log.  A CSV and a Markdown summary are written after the batch finishes.

The ``local_pdf/_cnas_uploads`` directory is deliberately excluded because it stores
CNAS capability-scope PDFs rather than calibration certificates.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from langchain_app.utils import get_app_config


PROJECT_ROOT = Path(__file__).resolve().parent
PIPELINE_ENTRY = PROJECT_ROOT / "main_pipeline.py"
EXCLUDED_DIRECTORY_NAMES = {"_cnas_uploads"}
REPORT_STATUS_PATTERN = re.compile(r"\b(PASS|FAIL|REVIEW|ERROR)\b", re.IGNORECASE)
INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*]+')


@dataclass
class RunResult:
    index: int
    pdf: str
    status: str
    exit_code: int
    duration_seconds: float
    report_updated: bool
    pass_count: int
    fail_count: int
    review_count: int
    error_count: int
    warning_count: int
    issue_summary: str
    report_path: str
    log_path: str


def parse_args() -> argparse.Namespace:
    config = get_app_config()
    parser = argparse.ArgumentParser(
        description="顺序核验 local_pdf 下的所有证书 PDF，并生成测试汇总。"
    )
    parser.add_argument(
        "--pdf-dir",
        type=Path,
        default=config.local_pdf_dir,
        help="待核验证书目录；默认使用 AppConfig 中的 LOCAL_PDF_DIR。",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "reports" / "batch_runs",
        help="批次日志和汇总的父目录。",
    )
    return parser.parse_args()


def discover_pdfs(pdf_dir: Path) -> list[Path]:
    """Find certificate PDFs recursively while excluding known non-certificate data."""
    return sorted(
        (
            path.resolve()
            for path in pdf_dir.rglob("*.pdf")
            if not any(part.lower() in EXCLUDED_DIRECTORY_NAMES for part in path.parts)
        ),
        key=lambda path: str(path).casefold(),
    )


def safe_log_name(index: int, pdf_path: Path) -> str:
    stem = INVALID_FILENAME_CHARS.sub("_", pdf_path.stem).strip(" .") or "certificate"
    return f"{index:03d}_{stem}.log"


def report_status_counts(report_path: Path) -> dict[str, int]:
    counts = {"PASS": 0, "FAIL": 0, "REVIEW": 0, "ERROR": 0}
    if not report_path.is_file():
        return counts

    text = report_path.read_text(encoding="utf-8", errors="replace")
    for match in REPORT_STATUS_PATTERN.finditer(text):
        counts[match.group(1).upper()] += 1
    return counts


def extract_issues(output_lines: list[str]) -> tuple[int, list[str]]:
    """Extract diagnostic-looking lines without interpreting business semantics."""
    warning_count = 0
    issues: list[str] = []
    seen: set[str] = set()

    for raw_line in output_lines:
        line = " ".join(raw_line.strip().split())
        if not line:
            continue

        lower = line.casefold()
        if "warning:" in lower:
            warning_count += 1

        is_issue = any(
            marker in lower
            for marker in ("warning:", "error:", " failed", "failed ", "traceback")
        ) or "[跳过]" in line
        if is_issue and line not in seen:
            seen.add(line)
            issues.append(line[:500])

    return warning_count, issues


def file_signature(path: Path) -> tuple[int, int] | None:
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def run_one(
    *,
    index: int,
    total: int,
    pdf_path: Path,
    log_path: Path,
    final_reports_dir: Path,
) -> RunResult:
    report_path = final_reports_dir / f"Report_{pdf_path.stem}.md"
    report_before = file_signature(report_path)
    started = time.monotonic()
    output_lines: list[str] = []

    print(f"\n{'=' * 78}")
    print(f"[{index}/{total}] {pdf_path}")
    print(f"{'=' * 78}")

    child_env = os.environ.copy()
    child_env["PYTHONUTF8"] = "1"
    child_env["PYTHONIOENCODING"] = "utf-8"

    with log_path.open("w", encoding="utf-8", newline="") as log_file:
        process = subprocess.Popen(
            [sys.executable, str(PIPELINE_ENTRY), str(pdf_path)],
            cwd=PROJECT_ROOT,
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        try:
            for line in process.stdout:
                output_lines.append(line)
                log_file.write(line)
                log_file.flush()
                print(line, end="", flush=True)
            exit_code = process.wait()
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise

    duration = time.monotonic() - started
    report_after = file_signature(report_path)
    report_updated = report_after is not None and report_after != report_before
    counts = report_status_counts(report_path) if report_updated else {
        "PASS": 0,
        "FAIL": 0,
        "REVIEW": 0,
        "ERROR": 0,
    }
    warning_count, issues = extract_issues(output_lines)

    if exit_code != 0:
        status = "FAILED"
    elif not report_updated:
        status = "NO_UPDATED_REPORT"
        issues.insert(0, "流程退出码为 0，但没有生成或更新核验报告。")
    elif counts["FAIL"] or counts["REVIEW"] or counts["ERROR"] or issues:
        status = "COMPLETED_WITH_ISSUES"
    else:
        status = "SUCCESS"

    return RunResult(
        index=index,
        pdf=str(pdf_path),
        status=status,
        exit_code=exit_code,
        duration_seconds=round(duration, 1),
        report_updated=report_updated,
        pass_count=counts["PASS"],
        fail_count=counts["FAIL"],
        review_count=counts["REVIEW"],
        error_count=counts["ERROR"],
        warning_count=warning_count,
        issue_summary=" | ".join(issues[:10]),
        report_path=str(report_path),
        log_path=str(log_path),
    )


def write_csv(results: list[RunResult], path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(asdict(results[0]).keys()))
        writer.writeheader()
        writer.writerows(asdict(result) for result in results)


def markdown_cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def write_markdown(results: list[RunResult], path: Path, started_at: str) -> None:
    issue_results = [result for result in results if result.status != "SUCCESS"]
    lines = [
        "# 证书 PDF 批量核验汇总",
        "",
        f"- 开始时间：{started_at}",
        f"- PDF 数量：{len(results)}",
        f"- SUCCESS：{sum(result.status == 'SUCCESS' for result in results)}",
        f"- 需要查看日志/报告：{len(issue_results)}",
        "",
        "> PASS/FAIL/REVIEW/ERROR 数量来自报告中的英文状态词文本统计，仅用于快速筛选，最终结论请以对应报告内容为准。",
        "",
        "| # | PDF | 执行状态 | 耗时(s) | PASS | FAIL | REVIEW | ERROR | WARNING |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for result in results:
        lines.append(
            "| "
            + " | ".join(
                markdown_cell(value)
                for value in (
                    result.index,
                    Path(result.pdf).name,
                    result.status,
                    result.duration_seconds,
                    result.pass_count,
                    result.fail_count,
                    result.review_count,
                    result.error_count,
                    result.warning_count,
                )
            )
            + " |"
        )

    lines.extend(["", "## 需关注项", ""])
    if not issue_results:
        lines.append("未从退出码、报告状态词或控制台诊断中发现需关注项。")
    else:
        for result in issue_results:
            lines.extend(
                [
                    f"### {result.index}. {Path(result.pdf).name}",
                    "",
                    f"- 执行状态：`{result.status}`；退出码：`{result.exit_code}`",
                    f"- 报告：`{result.report_path}`",
                    f"- 日志：`{result.log_path}`",
                    f"- 控制台诊断摘录：{result.issue_summary or '无'}",
                    "",
                ]
            )

    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    args = parse_args()
    config = get_app_config()
    pdf_dir = args.pdf_dir.resolve()
    output_parent = args.output_dir.resolve()

    if not PIPELINE_ENTRY.is_file():
        print(f"ERROR: 找不到核验入口：{PIPELINE_ENTRY}", file=sys.stderr)
        return 2
    if not pdf_dir.is_dir():
        print(f"ERROR: PDF 目录不存在：{pdf_dir}", file=sys.stderr)
        return 2

    pdf_paths = discover_pdfs(pdf_dir)
    if not pdf_paths:
        print(f"未找到待核验的证书 PDF：{pdf_dir}")
        return 0

    duplicate_stems = sorted(
        stem
        for stem in {path.stem for path in pdf_paths}
        if sum(path.stem == stem for path in pdf_paths) > 1
    )
    if duplicate_stems:
        print(
            "ERROR: 以下 PDF 文件名（不含扩展名）重复，会覆盖同名核验报告："
            + ", ".join(duplicate_stems),
            file=sys.stderr,
        )
        return 2

    started_at = datetime.now().astimezone().isoformat(timespec="seconds")
    batch_name = datetime.now().strftime("%Y%m%d_%H%M%S")
    batch_dir = output_parent / batch_name
    logs_dir = batch_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=False)

    print(f"发现 {len(pdf_paths)} 份证书 PDF，将按文件路径顺序执行。")
    print(f"批次输出目录：{batch_dir}")
    print("已排除目录：" + ", ".join(sorted(EXCLUDED_DIRECTORY_NAMES)))

    results: list[RunResult] = []
    try:
        for index, pdf_path in enumerate(pdf_paths, start=1):
            result = run_one(
                index=index,
                total=len(pdf_paths),
                pdf_path=pdf_path,
                log_path=logs_dir / safe_log_name(index, pdf_path),
                final_reports_dir=config.final_reports_dir.resolve(),
            )
            results.append(result)
            print(
                f"[{index}/{len(pdf_paths)}] 完成：{result.status}，"
                f"退出码={result.exit_code}，耗时={result.duration_seconds}s"
            )
    except KeyboardInterrupt:
        print("\n用户中断批量核验。", file=sys.stderr)

    if not results:
        return 130

    csv_path = batch_dir / "summary.csv"
    markdown_path = batch_dir / "summary.md"
    write_csv(results, csv_path)
    write_markdown(results, markdown_path, started_at)

    print(f"\nCSV 汇总：{csv_path}")
    print(f"Markdown 汇总：{markdown_path}")

    if len(results) != len(pdf_paths):
        return 130
    return 1 if any(result.exit_code != 0 for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
