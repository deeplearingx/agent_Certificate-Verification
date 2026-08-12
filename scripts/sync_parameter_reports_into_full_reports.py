#!/usr/bin/env python3
"""Synchronize current Parameter reports into existing full Report files.

The Streamlit full-flow report contains several independent sections.  When a
parameter rule changes, regenerating the whole graph can be much slower than
the deterministic parameter pass.  This utility replaces only the section
starting at ``# CNAS 智能核验报告`` and keeps the older integrity/environment/
location/cycle sections intact, with an explicit audit note in the prefix.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import re


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORTS = PROJECT_ROOT / "final_reports"
DEFAULT_PDF_ROOT = PROJECT_ROOT / "pdf" / "时间和频率证书2026"
PARAMETER_HEADING = "# CNAS 智能核验报告"
SYNC_NOTE_PREFIX = "<!-- 参数核验分区同步："


def _sync_one(parameter_path: Path, report_path: Path, *, dry_run: bool) -> str:
    parameter_text = parameter_path.read_text(encoding="utf-8", errors="ignore")
    report_text = report_path.read_text(encoding="utf-8", errors="ignore")
    parameter_index = parameter_text.find(PARAMETER_HEADING)
    report_index = report_text.find(PARAMETER_HEADING)
    if parameter_index < 0:
        return "SKIP_PARAMETER_HEADING"
    if report_index < 0:
        return "SKIP_REPORT_HEADING"

    prefix = report_text[:report_index].rstrip()
    # Remove a prior synchronization note so repeated runs stay idempotent.
    prefix = re.sub(
        rf"\n?{re.escape(SYNC_NOTE_PREFIX)}.*?-->\n?",
        "\n",
        prefix,
        flags=re.DOTALL,
    ).rstrip()
    parameter_mtime = datetime.fromtimestamp(parameter_path.stat().st_mtime)
    note = (
        f"{SYNC_NOTE_PREFIX}{parameter_mtime.strftime('%Y-%m-%d %H:%M:%S')}；"
        "仅参数核验分区已更新，其他分区保留上次全流程结果。-->"
    )
    synced = f"{prefix}\n\n{note}\n\n{parameter_text[parameter_index:].lstrip()}\n"
    if synced == report_text:
        return "UNCHANGED"
    if not dry_run:
        report_path.write_text(synced, encoding="utf-8")
    return "UPDATED"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS)
    parser.add_argument("--pdf-root", type=Path, default=DEFAULT_PDF_ROOT)
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    certs = {path.stem for path in args.pdf_root.rglob("*.pdf")}
    if args.only:
        certs &= set(args.only)
    if not certs:
        parser.error("No certificates matched")

    counts: dict[str, int] = {}
    for cert in sorted(certs):
        parameter_path = args.reports_dir / f"Parameter_{cert}.md"
        report_path = args.reports_dir / f"Report_{cert}.md"
        if not parameter_path.is_file() or not report_path.is_file():
            status = "MISSING_INPUT"
        else:
            status = _sync_one(parameter_path, report_path, dry_run=args.dry_run)
        counts[status] = counts.get(status, 0) + 1
        print(f"{cert}: {status}")

    print("Summary:", ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
