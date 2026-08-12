"""Run the production LangGraph flow from PDFs for time/frequency certificates.

This is intentionally different from ``reverify_time_frequency_parameters.py``:
it uses fresh, isolated PDF->Markdown and Markdown->JSON caches, then invokes the
same graph as the application.  It therefore detects parser and integration
regressions instead of only rechecking historical JSON files.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_app.core import create_llm_client
from langchain_app.graph import create_initial_state, run_verification_graph
from langchain_app.utils import get_app_config


DEFAULT_PDF_ROOT = PROJECT_ROOT / "pdf" / "时间和频率证书2026"
SUMMARY_PATTERN = re.compile(r"- \*\*(通过\(PASS\)|失败\(FAIL\)|需人工复核\(REVIEW\))\*\*: (\d+)")
PRIMARY_RESULT_PATTERN = re.compile(
    r"(?ms)^# 【主结果】.*?(?=^## 依据级明细\s*$|\Z)"
)
PRIMARY_SUMMARY_PATTERN = re.compile(
    r"(?ms)^## 📊 最终核验统计\s*$.*?(?=^## |^# |\Z)"
)


def _pdfs(pdf_root: Path, only: set[str], after: str | None) -> list[Path]:
    pdfs = sorted(pdf_root.rglob("*.pdf"), key=lambda path: path.stem)
    if only:
        pdfs = [path for path in pdfs if path.stem in only]
    if after:
        stems = [path.stem for path in pdfs]
        if after not in stems:
            raise ValueError(f"resume certificate is not in scope: {after}")
        pdfs = pdfs[stems.index(after) + 1 :]
    return pdfs


def _parameter_summary(report: str) -> dict[str, int]:
    """Read the merged primary result, not the last per-basis audit block.

    A certificate may be checked against several JJG/JJF bases.  The report
    intentionally contains one ``依据核验统计`` block per basis after the
    merged ``# 【主结果】`` section.  Taking the last matching line silently
    replaces the merged result with the last basis result and inflates REVIEW
    counts for multi-basis certificates.
    """
    text = report or ""
    primary = PRIMARY_RESULT_PATTERN.search(text)
    block = primary.group(0) if primary else ""
    if not block:
        # Compatibility with old reports that did not have a merged section:
        # use the first final-statistics block only.
        first = PRIMARY_SUMMARY_PATTERN.search(text)
        block = first.group(0) if first else text
    values = {name: int(value) for name, value in SUMMARY_PATTERN.findall(block)}
    return {
        "pass": values.get("通过(PASS)", 0),
        "fail": values.get("失败(FAIL)", 0),
        "review": values.get("需人工复核(REVIEW)", 0),
    }


def _write_summary(path: Path, summary: dict[str, Any]) -> None:
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf-root", type=Path, default=DEFAULT_PDF_ROOT)
    parser.add_argument("--only", action="append", default=[], metavar="CERT_NO")
    parser.add_argument("--after", metavar="CERT_NO", help="resume after the specified certificate")
    parser.add_argument(
        "--run-id",
        default=f"time_frequency_{datetime.now():%Y%m%d_%H%M%S}",
        help="artifact subdirectory name",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="resume an interrupted run-id and skip certificates already recorded in summary.json",
    )
    parser.add_argument(
        "--rerun-recorded",
        action="store_true",
        help=(
            "with --resume, re-run recorded certificates and replace their summary rows; "
            "use after parser or judgment-rule changes"
        ),
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="disable configured LLM checks; default keeps the application's configured behavior",
    )
    args = parser.parse_args()

    pdf_root = args.pdf_root.resolve()
    if not pdf_root.is_dir():
        parser.error(f"PDF root does not exist: {pdf_root}")
    try:
        pdfs = _pdfs(pdf_root, set(args.only), args.after)
    except ValueError as exc:
        parser.error(str(exc))
    if not pdfs:
        parser.error("No PDFs matched the requested scope")

    artifact_root = PROJECT_ROOT / "test_artifacts" / "e2e" / args.run_id
    summary_path = artifact_root / "summary.json"
    if artifact_root.exists() and any(artifact_root.iterdir()) and not args.resume:
        parser.error(f"artifact directory already contains data: {artifact_root}")
    if args.resume and not summary_path.is_file():
        parser.error(f"cannot resume without summary.json: {summary_path}")

    base_config = get_app_config()
    config = replace(
        base_config,
        local_md_dir=artifact_root / "local_md",
        local_json_dir=artifact_root / "local_json",
        final_reports_dir=artifact_root / "final_reports",
        reports_dir=artifact_root / "reports",
        use_llm_verification=False if args.no_llm else base_config.use_llm_verification,
        use_llm_location_check=False if args.no_llm else base_config.use_llm_location_check,
        parameter_planner_mode="off" if args.no_llm else base_config.parameter_planner_mode,
        parameter_semantic_auditor_mode="off" if args.no_llm else base_config.parameter_semantic_auditor_mode,
    ).ensure_directories()

    llm_client = None
    llm_error = ""
    if not args.no_llm:
        try:
            llm_client = create_llm_client(config)
        except Exception as exc:  # Let the graph keep its normal graceful-degradation behavior.
            llm_error = f"{type(exc).__name__}: {exc}"

    if args.rerun_recorded and not args.resume:
        parser.error("--rerun-recorded requires --resume")

    if args.resume:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if not args.rerun_recorded:
            completed = {
                str(row.get("certificate") or "")
                for row in summary.get("certificates", [])
                if row.get("report_written")
            }
            pdfs = [path for path in pdfs if path.stem not in completed]
        if not pdfs:
            print(f"Nothing to resume; all certificates are already recorded in {summary_path}", flush=True)
            return 0
        resume_event = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "rerun_recorded": args.rerun_recorded,
        }
        summary.setdefault("resumed_at", []).append(resume_event)
        summary["finished_at"] = None
    else:
        summary = {
            "run_id": args.run_id,
            "pdf_root": str(pdf_root),
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "llm_enabled": not args.no_llm,
            "llm_client_init_error": llm_error or None,
            "certificates": [],
        }
    _write_summary(summary_path, summary)

    for index, pdf_path in enumerate(pdfs, start=1):
        print(f"[{index}/{len(pdfs)}] START {pdf_path.stem}", flush=True)
        state = create_initial_state(
            pdf_path=str(pdf_path),
            config=config,
            llm_client=llm_client,
        )
        state = run_verification_graph(state)
        report = state.final_report or ""
        report_path = config.final_reports_dir / f"E2E_{pdf_path.stem}.md"
        report_path.write_text(report, encoding="utf-8")
        row = {
            "certificate": pdf_path.stem,
            "pdf": str(pdf_path),
            "md": state.md_path,
            "json": state.json_path,
            "report": str(report_path),
            "report_written": bool(report),
            "should_stop": state.should_stop,
            "errors": state.errors,
            "warnings": state.warnings,
            "parameter": _parameter_summary(report),
        }
        existing_index = next(
            (
                item_index
                for item_index, item in enumerate(summary["certificates"])
                if item.get("certificate") == row["certificate"]
            ),
            None,
        )
        if existing_index is None:
            summary["certificates"].append(row)
        else:
            summary["certificates"][existing_index] = row
        _write_summary(summary_path, summary)
        counts = row["parameter"]
        status = "ERROR" if state.errors or not report else "OK"
        print(
            f"[{index}/{len(pdfs)}] {status} {pdf_path.stem}: "
            f"PASS {counts['pass']} / FAIL {counts['fail']} / REVIEW {counts['review']}",
            flush=True,
        )

    summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    summary["totals"] = {
        "certificates": len(summary["certificates"]),
        "with_errors": sum(bool(row["errors"]) for row in summary["certificates"]),
        "pass": sum(row["parameter"]["pass"] for row in summary["certificates"]),
        "fail": sum(row["parameter"]["fail"] for row in summary["certificates"]),
        "review": sum(row["parameter"]["review"] for row in summary["certificates"]),
    }
    _write_summary(summary_path, summary)
    print(json.dumps(summary["totals"], ensure_ascii=False), flush=True)
    print(f"Artifacts: {artifact_root}", flush=True)
    return 1 if summary["totals"]["with_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
