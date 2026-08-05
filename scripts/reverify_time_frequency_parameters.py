#!/usr/bin/env python3
"""Reverify time-and-frequency certificates with the current parameter rules.

The script deliberately reuses the project JSON cache.  PDF -> Markdown
reparsing is a separate, expensive stage and would obscure a parameter-rule
regression with an unrelated MinerU cache refresh.  Each report is produced by
the same ``check_parameters`` function used by the LangGraph parameter node.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import re
import sys
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_app.checks import check_parameters
from langchain_app.utils import get_app_config
from langchain_app.services.json_cache import (
    build_json_parse_provenance,
    inspect_json_cache,
    publish_json_with_provenance,
)
from langchain_app.services.parsing import parse_md_to_json


DEFAULT_PDF_ROOT = PROJECT_ROOT / "pdf" / "时间和频率证书2026"
SUMMARY_PATTERN = re.compile(r"- \*\*(通过\(PASS\)|失败\(FAIL\)|需人工复核\(REVIEW\))\*\*: (\d+)")
PRIMARY_RESULT_PATTERN = re.compile(
    r"(?ms)^# 【主结果】.*?(?=^## 依据级明细\s*$|\Z)"
)
PRIMARY_SUMMARY_PATTERN = re.compile(
    r"(?ms)^## 📊 最终核验统计\s*$.*?(?=^## |^# |\Z)"
)
def _parameter_config(*, use_llm: bool):
    config = get_app_config()
    if use_llm:
        return config
    return replace(
        config,
        use_llm_verification=False,
        parameter_planner_mode="off",
        parameter_semantic_auditor_mode="off",
        kb_capability_auditor_mode="off",
    )


def _parameter_summary(report: str) -> dict[str, int]:
    text = report or ""
    primary = PRIMARY_RESULT_PATTERN.search(text)
    block = primary.group(0) if primary else ""
    if not block:
        first = PRIMARY_SUMMARY_PATTERN.search(text)
        block = first.group(0) if first else text
    values = {name: int(value) for name, value in SUMMARY_PATTERN.findall(block)}
    return {
        "pass": values.get("通过(PASS)", 0),
        "fail": values.get("失败(FAIL)", 0),
        "review": values.get("需人工复核(REVIEW)", 0),
    }


def _summary(report: str) -> str:
    values = _parameter_summary(report)
    return " / ".join(
        (
            f"PASS {values['pass']}",
            f"FAIL {values['fail']}",
            f"REVIEW {values['review']}",
        )
    )


def _pdfs(pdf_root: Path, only: set[str]) -> list[Path]:
    pdfs = sorted(pdf_root.rglob("*.pdf"), key=lambda path: path.name)
    if only:
        pdfs = [path for path in pdfs if path.stem in only]
    return pdfs


def _has_deterministic_review(report_path: Path) -> bool:
    if not report_path.is_file():
        return False
    report = report_path.read_text(encoding="utf-8", errors="ignore")
    return _parameter_summary(report)["review"] > 0


def _refresh_json_cache_if_stale(
    *,
    pdf_path: Path,
    json_path: Path,
    config,
    llm_client,
) -> str:
    """Ensure batch re-verification uses the same cache contract as LangGraph.

    The original batch script consumed any existing JSON file blindly.  That
    made it possible to regenerate a report from a pre-fix cache that had no
    parser provenance (and therefore no retroactive unit or CNAS-scope fixes),
    while the normal graph would correctly rebuild it.  Validate the cache
    first and publish a fresh parse atomically when it is stale.
    """

    md_path = Path(config.local_md_dir) / f"{pdf_path.stem}.md"
    if not md_path.is_file():
        raise FileNotFoundError(f"missing Markdown cache: {md_path.name}")

    expected = build_json_parse_provenance(
        md_path=md_path,
        pdf_path=pdf_path,
        config=config,
        llm_client=llm_client,
    )
    decision = inspect_json_cache(json_path, expected)
    if decision.fresh:
        return decision.code

    config.local_json_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f".{pdf_path.stem}.json-",
        dir=config.local_json_dir,
    ) as temp_dir:
        result = parse_md_to_json(
            str(md_path),
            Path(temp_dir),
            llm_client=llm_client,
            allow_llm_fallback=bool(
                getattr(config, "use_llm_verification", False) and llm_client is not None
            ),
        )
        if result is None:
            raise RuntimeError("MD parser returned empty result")
        result_path = (
            Path(result)
            if isinstance(result, (str, Path))
            else Path(temp_dir) / json_path.name
        )
        if not result_path.exists():
            raise FileNotFoundError(f"MD parser did not write JSON: {result_path}")
        publish_json_with_provenance(result_path, json_path, expected)
    return f"{decision.code}->REBUILT"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf-root", type=Path, default=DEFAULT_PDF_ROOT)
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="CERT_NO",
        help="Only reverify the specified certificate number; can be repeated.",
    )
    parser.add_argument(
        "--after",
        metavar="CERT_NO",
        help="Resume with the certificate after this sorted certificate number.",
    )
    parser.add_argument(
        "--only-review",
        action="store_true",
        help="Only reverify certificates whose deterministic Parameter_ report has REVIEW rows.",
    )
    parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Enable configured LLM fallback. Default is deterministic-only.",
    )
    args = parser.parse_args()

    pdf_root = args.pdf_root.resolve()
    if not pdf_root.is_dir():
        parser.error(f"PDF root does not exist: {pdf_root}")

    config = _parameter_config(use_llm=args.use_llm)
    # ``check_parameters`` creates a live client when it receives ``None``.
    # Passing a harmless sentinel in deterministic mode avoids that hidden
    # initialization path and keeps batch behavior identical to the graph
    # invocation that already owns a client.
    llm_client = None if args.use_llm else object()
    pdfs = _pdfs(pdf_root, set(args.only))
    if args.only_review:
        pdfs = [
            path
            for path in pdfs
            if _has_deterministic_review(config.final_reports_dir / f"Parameter_{path.stem}.md")
        ]
    if args.after:
        stems = [path.stem for path in pdfs]
        if args.after not in stems:
            parser.error(f"Resume certificate is not in scope: {args.after}")
        pdfs = pdfs[stems.index(args.after) + 1 :]
    if not pdfs:
        parser.error("No PDFs matched the requested scope")

    failures: list[str] = []
    for index, pdf_path in enumerate(pdfs, start=1):
        json_path = config.local_json_dir / f"{pdf_path.stem}.json"
        report_prefix = "Parameter_LLM_" if args.use_llm else "Parameter_"
        report_path = config.final_reports_dir / f"{report_prefix}{pdf_path.stem}.md"
        if not json_path.is_file():
            message = f"missing JSON cache: {json_path.name}"
            print(f"[{index}/{len(pdfs)}] {pdf_path.stem}: ERROR {message}", flush=True)
            failures.append(f"{pdf_path.stem}: {message}")
            continue
        try:
            cache_status = _refresh_json_cache_if_stale(
                pdf_path=pdf_path,
                json_path=json_path,
                config=config,
                llm_client=llm_client,
            )
            report = check_parameters(
                json_path,
                cfg=config,
                embedder_obj=None,
                llm_client=llm_client,
                pdf_category=pdf_path.parent.name,
            )
            report_path.write_text(report, encoding="utf-8")
            print(
                f"[{index}/{len(pdfs)}] {pdf_path.stem}: {_summary(report)} "
                f"(JSON {cache_status})",
                flush=True,
            )
        except Exception as exc:  # Keep the batch moving and report the exact certificate.
            print(f"[{index}/{len(pdfs)}] {pdf_path.stem}: ERROR {exc}", flush=True)
            failures.append(f"{pdf_path.stem}: {exc}")

    print(f"Completed {len(pdfs) - len(failures)}/{len(pdfs)} certificates", flush=True)
    if failures:
        print("Failures:", *failures, sep="\n- ", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
