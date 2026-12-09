# Copyright (c) Opendatalab. All rights reserved.
import copy
import json
import os
from pathlib import Path

from loguru import logger

from langchain_app.utils.runtime_cache import (
    apply_default_windows_ai_cache_env,
    resolve_mineru_backend,
)

apply_default_windows_ai_cache_env()

try:
    from mineru.cli.common import convert_pdf_bytes_to_bytes_by_pypdfium2, prepare_env, read_fn
except ImportError:
    from mineru.cli.common import prepare_env, read_fn

    convert_pdf_bytes_to_bytes_by_pypdfium2 = None
from mineru.data.data_reader_writer import FileBasedDataWriter
from mineru.utils.engine_utils import get_vlm_engine
from mineru.utils.enum_class import MakeMode
from mineru.backend.vlm.vlm_analyze import doc_analyze as vlm_doc_analyze
from mineru.backend.vlm.vlm_middle_json_mkcontent import union_make as vlm_union_make
from mineru.backend.hybrid.hybrid_analyze import doc_analyze as hybrid_doc_analyze
from mineru.utils.guess_suffix_or_lang import guess_suffix_by_path

from langchain_app.services.mineru_caption_repair import (
    merge_rebuilt_table_captions,
    repair_hybrid_table_caption_bboxes,
)
from langchain_app.services.mineru_table_cell_repair import (
    FLATNESS_SOURCE_UNCONFIRMED,
    FREQUENCY_SOURCE_UNCONFIRMED,
    IMPEDANCE_SOURCE_UNCONFIRMED,
    PULSE_SOURCE_UNCONFIRMED,
    _attach_table_source_attributes,
    _iter_table_spans,
    repair_mineru_table_cells_from_pdf_text,
)
from langchain_app.services.cnas_scope_mark_repair import (
    repair_cnas_scope_marks_from_pdf_text,
)


_KEEP_DEBUG_ARTIFACTS_ENV = "MINERU_KEEP_DEBUG_ARTIFACTS"


def _keep_debug_artifacts_enabled() -> bool:
    return str(os.getenv(_KEEP_DEBUG_ARTIFACTS_ENV, "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _debug_json_default(value):
    """Best-effort JSON conversion for MinerU/numpy scalar containers."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return {
            "__type__": "bytes",
            "length": len(value),
        }
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return tolist()
    item = getattr(value, "item", None)
    if callable(item):
        return item()
    return repr(value)


def _write_debug_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            default=_debug_json_default,
        ),
        encoding="utf-8",
    )
    tmp_path.replace(path)


def _write_mineru_debug_artifacts(
    *,
    pdf_file_name: str,
    middle_json,
    model_list,
    md_writer: FileBasedDataWriter,
    debug_output_dir=None,
) -> None:
    if not _keep_debug_artifacts_enabled():
        return

    if debug_output_dir:
        artifact_dir = Path(debug_output_dir) / pdf_file_name
        middle_path = artifact_dir / "middle.json"
        model_path = artifact_dir / "model.json"
        _write_debug_json(middle_path, middle_json)
        _write_debug_json(model_path, model_list)
        output_label = str(artifact_dir)
    else:
        md_writer.write_string(
            f"{pdf_file_name}_middle.json",
            json.dumps(
                middle_json,
                ensure_ascii=False,
                indent=2,
                default=_debug_json_default,
            ),
        )
        md_writer.write_string(
            f"{pdf_file_name}_model.json",
            json.dumps(
                model_list,
                ensure_ascii=False,
                indent=2,
                default=_debug_json_default,
            ),
        )
        output_label = str(
            md_writer.base_dir
            if hasattr(md_writer, "base_dir")
            else "MinerU output directory"
        )

    logger.info(
        f"[DEBUG-ARTIFACTS] middle.json and model.json saved to {output_label}"
    )


def _close_loaded_images(images_list) -> None:
    for image_dict in images_list:
        image = image_dict.get("img_pil")
        if image is not None:
            try:
                image.close()
            except Exception:
                pass


def _repair_hybrid_table_captions(
    *,
    pdf_bytes: bytes,
    middle_json: dict,
    model_list: list,
    image_writer: FileBasedDataWriter,
) -> list[dict]:
    """Repair truncated hybrid table captions without rebuilding table bodies."""

    repairs = repair_hybrid_table_caption_bboxes(model_list)
    if not repairs:
        return []

    import pypdfium2 as pdfium
    from mineru.backend.hybrid.hybrid_model_output_to_middle_json import (
        blocks_to_page_info,
    )
    from mineru.utils.enum_class import ImageType
    from mineru.utils.pdf_image_tools import load_images_from_pdf_doc
    from mineru.utils.pdfium_guard import (
        close_pdfium_document,
        open_pdfium_document,
        pdfium_guard,
    )

    page_indices = sorted({repair["page_index"] for repair in repairs})
    rebuilt_pages = {}
    pdf_doc = open_pdfium_document(pdfium.PdfDocument, pdf_bytes)
    try:
        for page_index in page_indices:
            images_list = load_images_from_pdf_doc(
                pdf_doc,
                start_page_id=page_index,
                end_page_id=page_index,
                image_type=ImageType.PIL,
                pdf_bytes=pdf_bytes,
            )
            try:
                if not images_list:
                    continue
                with pdfium_guard():
                    page = pdf_doc[page_index]
                rebuilt_pages[page_index] = blocks_to_page_info(
                    model_list[page_index],
                    images_list[0],
                    page,
                    image_writer,
                    page_index,
                    bool(middle_json.get("_ocr_enable")),
                    bool(middle_json.get("_vlm_ocr_enable")),
                )
            finally:
                _close_loaded_images(images_list)
    finally:
        close_pdfium_document(pdf_doc)

    applied_count = merge_rebuilt_table_captions(
        middle_json,
        rebuilt_pages,
        repairs,
    )
    middle_json["_layout_repairs"] = repairs
    logger.info(
        "[TABLE-CAPTION-REPAIR] "
        f"bbox_candidates={len(repairs)}, text_repairs={applied_count}"
    )
    return repairs


def _repair_mineru_table_cells(
    *,
    pdf_bytes: bytes,
    middle_json: dict,
) -> tuple[list[dict], list[dict]]:
    """Validate MinerU table HTML against the PDF text layer before Markdown output."""
    repairs, warnings = repair_mineru_table_cells_from_pdf_text(
        pdf_bytes,
        middle_json,
    )
    logger.info(
        "[TABLE-CELL-REPAIR] "
        f"repairs={len(repairs)}, warnings={len(warnings)}"
    )
    if warnings:
        warning_counts = {}
        for warning in warnings:
            code = str(warning.get("warning_code") or "TABLE_CELL_WARNING")
            warning_counts[code] = warning_counts.get(code, 0) + 1
            if code == FREQUENCY_SOURCE_UNCONFIRMED:
                logger.warning(
                    f"第 {warning['page']} 页频率测量误差表无法与 PDF 原页唯一对应，"
                    "请人工核对指示值和允许误差"
                )
            elif code == IMPEDANCE_SOURCE_UNCONFIRMED:
                points = "、".join(warning.get("points", [])) or "测量行"
                logger.warning(f"第 {warning['page']} 页输入阻抗表的 {points} 无法唯一核对，请人工复核")
            elif code == PULSE_SOURCE_UNCONFIRMED:
                logger.warning(
                    f"第 {warning['page']} 页「{warning['section']}」无法与 PDF 原页唯一核对，"
                    "请复核单位行和标准值"
                )
            elif code == FLATNESS_SOURCE_UNCONFIRMED:
                logger.warning(
                    f"第 {warning['page']} 页「{warning['section']}」无法与 PDF 原页唯一核对，"
                    "请复核参考点和 U"
                )
        logger.warning(
            "[TABLE-CELL-WARNING] "
            + ", ".join(
                f"{code}={count}"
                for code, count in sorted(warning_counts.items())
            )
        )
    return repairs, warnings


def _repair_cnas_scope_marks(
    *,
    pdf_bytes: bytes,
    middle_json: dict,
) -> tuple[list[dict], list[dict]]:
    repairs, warnings = repair_cnas_scope_marks_from_pdf_text(pdf_bytes, middle_json)
    logger.info(
        "[SCOPE-MARK-REPAIR] "
        f"repairs={len(repairs)}, warnings={len(warnings)}"
    )
    if warnings:
        pages = sorted({warning["page"] for warning in warnings if "page" in warning})
        if pages:
            logger.warning(
                f"第 {', '.join(map(str, pages))} 页存在无法唯一定位的 CNAS 范围标记，请核对 PDF 原页"
            )
    return repairs, warnings


def _apply_default_lmdeploy_kwargs(backend: str, kwargs: dict) -> dict:
    """Keep hybrid/vlm parsing on lmdeploy pytorch backend unless explicitly overridden.

    `hybrid-auto-engine` remains the parsing strategy; we only avoid the
    turbomind VLM loading path that currently drops `offload_folder` before it
    reaches `accelerate.load_checkpoint_and_dispatch(...)`.
    """
    normalized_backend = str(backend or "").strip().lower()
    if not (
        normalized_backend.startswith("hybrid-")
        or normalized_backend.startswith("vlm-")
    ):
        return kwargs

    normalized_kwargs = dict(kwargs or {})
    env_backend = str(os.getenv("MINERU_LMDEPLOY_BACKEND", "") or "").strip()
    normalized_lmdeploy_backend = str(
        normalized_kwargs.setdefault("lmdeploy_backend", env_backend or "pytorch")
    ).strip().lower()
    if normalized_lmdeploy_backend == "pytorch":
        normalized_kwargs.pop("offload_folder", None)
    return normalized_kwargs


def _apply_default_mineru_runtime_env(backend: str) -> None:
    """Stabilize MinerU model loading and hybrid parsing unless caller overrides it.

    Use ModelScope for first-run automatic model downloads because Hugging Face
    is unreliable in the target runtime environment.
    The recent failure mode on 8GB VRAM is Hybrid auto-selecting batch_ratio=2
    and then lmdeploy returning INTERNAL_ENGINE_ERROR during two-step extract.
    Keep user-provided environment overrides intact; otherwise choose the more
    conservative defaults here.
    """
    if not str(os.getenv("MINERU_MODEL_SOURCE", "") or "").strip():
        os.environ["MINERU_MODEL_SOURCE"] = "modelscope"

    normalized_backend = str(backend or "").strip().lower()
    if not normalized_backend.startswith("hybrid-"):
        return

    if not str(os.getenv("MINERU_HYBRID_BATCH_RATIO", "") or "").strip():
        os.environ["MINERU_HYBRID_BATCH_RATIO"] = "1"
    if not str(os.getenv("MINERU_PROCESSING_WINDOW_SIZE", "") or "").strip():
        os.environ["MINERU_PROCESSING_WINDOW_SIZE"] = "16"


def _slice_pdf_bytes(pdf_bytes: bytes, start_page_id: int = 0, end_page_id=None) -> bytes:
    """
    尽量按页截取 PDF。

    优先使用 MinerU 自带的 page slice helper；如果当前 mineru 版本不再提供该函数，
    则降级到 pymupdf 实现。两者都不可用时，直接返回原始 PDF，避免整条链路中断。
    """
    if pdf_bytes is None:
        return pdf_bytes

    if convert_pdf_bytes_to_bytes_by_pypdfium2 is not None:
        try:
            return convert_pdf_bytes_to_bytes_by_pypdfium2(pdf_bytes, start_page_id, end_page_id)
        except Exception as exc:
            logger.warning(f"MinerU page slice helper failed, fallback to pymupdf/raw PDF: {exc}")

    try:
        import fitz  # pymupdf

        src = fitz.open(stream=pdf_bytes, filetype="pdf")
        total_pages = src.page_count
        if total_pages <= 0:
            return pdf_bytes

        start = max(int(start_page_id or 0), 0)
        if end_page_id is None:
            end = total_pages - 1
        else:
            end = min(int(end_page_id), total_pages - 1)

        if start > end:
            return pdf_bytes

        if start == 0 and end == total_pages - 1:
            return pdf_bytes

        dst = fitz.open()
        dst.insert_pdf(src, from_page=start, to_page=end)
        return dst.tobytes()
    except Exception as exc:
        logger.warning(f"pymupdf page slice failed, using raw PDF bytes: {exc}")
        return pdf_bytes


def do_parse_md_only(
    output_dir,                  # Output directory for storing parsing results
    pdf_file_names: list[str],    # List of PDF file names to be parsed
    pdf_bytes_list: list[bytes],  # List of PDF bytes to be parsed
    p_lang_list: list[str],       # List of languages for each PDF
    backend="hybrid-auto-engine", # 'pipeline' / 'vlm-*' / 'hybrid-*'
    parse_method="ocr",          # 'auto' / 'txt' / 'ocr' (for pipeline/hybrid)
    formula_enable=True,
    table_enable=True,
    server_url=None,
    f_make_md_mode=MakeMode.MM_MD,
    start_page_id=0,
    end_page_id=None,
    debug_output_dir=None,
    **kwargs
):
    """
    默认只输出最终 md（以及 md 引用所必需的 images/）。

    当 MINERU_KEEP_DEBUG_ARTIFACTS=1 时额外输出 middle.json 和
    model.json；content list、原始 PDF 和 bbox 可视化文件仍不输出。
    """
    backend = resolve_mineru_backend(backend)
    kwargs = _apply_default_lmdeploy_kwargs(backend, kwargs)
    _apply_default_mineru_runtime_env(backend)

    if backend == "pipeline":
        try:
            from mineru.backend.pipeline.pipeline_analyze import doc_analyze as pipeline_doc_analyze
            from mineru.backend.pipeline.pipeline_middle_json_mkcontent import union_make as pipeline_union_make
            from mineru.backend.pipeline.model_json_to_middle_json import (
                result_to_middle_json as pipeline_result_to_middle_json,
            )
        except ImportError as exc:
            raise RuntimeError(
                "当前 MinerU 版本缺少 pipeline 后端导入，无法执行 pipeline 模式。"
                "如果只是做 PDF -> MD，建议使用 hybrid-auto-engine。"
            ) from exc

        # pipeline：需要先按页截取
        for idx, pdf_bytes in enumerate(pdf_bytes_list):
            pdf_bytes_list[idx] = _slice_pdf_bytes(pdf_bytes, start_page_id, end_page_id)

        infer_results, all_image_lists, all_pdf_docs, lang_list, ocr_enabled_list = pipeline_doc_analyze(
            pdf_bytes_list,
            p_lang_list,
            parse_method=parse_method,
            formula_enable=formula_enable,
            table_enable=table_enable,
            **kwargs
        )

        for idx, model_list in enumerate(infer_results):
            pdf_file_name = pdf_file_names[idx]
            local_image_dir, local_md_dir = prepare_env(output_dir, pdf_file_name, parse_method)

            image_writer = FileBasedDataWriter(local_image_dir)
            md_writer = FileBasedDataWriter(local_md_dir)

            images_list = all_image_lists[idx]
            pdf_doc = all_pdf_docs[idx]
            _lang = lang_list[idx]
            _ocr_enable = ocr_enabled_list[idx]

            # pipeline 模型输出 -> middle_json
            middle_json = pipeline_result_to_middle_json(
                model_list, images_list, pdf_doc, image_writer, _lang, _ocr_enable, formula_enable
            )
            _repair_mineru_table_cells(
                pdf_bytes=pdf_bytes_list[idx],
                middle_json=middle_json,
            )
            _repair_cnas_scope_marks(
                pdf_bytes=pdf_bytes_list[idx],
                middle_json=middle_json,
            )
            pdf_info = middle_json["pdf_info"]

            _write_md_only(
                pdf_info=pdf_info,
                pdf_file_name=pdf_file_name,
                local_image_dir=local_image_dir,
                md_writer=md_writer,
                f_make_md_mode=f_make_md_mode,
                is_pipeline=True,
                table_warnings=middle_json.get("_table_cell_warnings"),
                table_resolutions=middle_json.get("_table_cell_warning_resolutions"),
            )
            _write_mineru_debug_artifacts(
                pdf_file_name=pdf_file_name,
                middle_json=middle_json,
                model_list=model_list,
                md_writer=md_writer,
                debug_output_dir=debug_output_dir,
            )

    else:
        # vlm/hybrid：span bbox 本来就禁用；我们也不输出 bbox/origin/json 等
        if backend.startswith("vlm-"):
            backend = backend[4:]
            if backend == "auto-engine":
                backend = get_vlm_engine(inference_engine="auto", is_async=False)

            parse_method = "vlm"
            for idx, pdf_bytes in enumerate(pdf_bytes_list):
                pdf_file_name = pdf_file_names[idx]
                pdf_bytes = _slice_pdf_bytes(pdf_bytes, start_page_id, end_page_id)

                local_image_dir, local_md_dir = prepare_env(output_dir, pdf_file_name, parse_method)
                image_writer = FileBasedDataWriter(local_image_dir)
                md_writer = FileBasedDataWriter(local_md_dir)

                middle_json, _infer_result = vlm_doc_analyze(
                    pdf_bytes, image_writer=image_writer, backend=backend, server_url=server_url, **kwargs
                )
                _repair_mineru_table_cells(
                    pdf_bytes=pdf_bytes,
                    middle_json=middle_json,
                )
                _repair_cnas_scope_marks(
                    pdf_bytes=pdf_bytes,
                    middle_json=middle_json,
                )
                pdf_info = middle_json["pdf_info"]

                _write_md_only(
                    pdf_info=pdf_info,
                    pdf_file_name=pdf_file_name,
                    local_image_dir=local_image_dir,
                    md_writer=md_writer,
                    f_make_md_mode=f_make_md_mode,
                    is_pipeline=False,
                    table_warnings=middle_json.get("_table_cell_warnings"),
                    table_resolutions=middle_json.get("_table_cell_warning_resolutions"),
                )
                _write_mineru_debug_artifacts(
                    pdf_file_name=pdf_file_name,
                    middle_json=middle_json,
                    model_list=_infer_result,
                    md_writer=md_writer,
                    debug_output_dir=debug_output_dir,
                )

        elif backend.startswith("hybrid-"):
            backend = backend[7:]
            if backend == "auto-engine":
                backend = get_vlm_engine(inference_engine="auto", is_async=False)

            parse_method = f"hybrid_{parse_method}"
            for idx, pdf_bytes in enumerate(pdf_bytes_list):
                pdf_file_name = pdf_file_names[idx]
                pdf_bytes = _slice_pdf_bytes(pdf_bytes, start_page_id, end_page_id)

                local_image_dir, local_md_dir = prepare_env(output_dir, pdf_file_name, parse_method)
                image_writer = FileBasedDataWriter(local_image_dir)
                md_writer = FileBasedDataWriter(local_md_dir)

                analyze_res = hybrid_doc_analyze(
                    pdf_bytes,
                    image_writer=image_writer,
                    backend=backend,
                    parse_method=parse_method,
                    language=p_lang_list[idx],
                    inline_formula_enable=formula_enable,
                    server_url=server_url,
                    **kwargs
                )
                middle_json = analyze_res[0]
                model_list = analyze_res[1]
                _repair_hybrid_table_captions(
                    pdf_bytes=pdf_bytes,
                    middle_json=middle_json,
                    model_list=model_list,
                    image_writer=image_writer,
                )
                _repair_mineru_table_cells(
                    pdf_bytes=pdf_bytes,
                    middle_json=middle_json,
                )
                _repair_cnas_scope_marks(
                    pdf_bytes=pdf_bytes,
                    middle_json=middle_json,
                )
                pdf_info = middle_json["pdf_info"]

                _write_md_only(
                    pdf_info=pdf_info,
                    pdf_file_name=pdf_file_name,
                    local_image_dir=local_image_dir,
                    md_writer=md_writer,
                    f_make_md_mode=f_make_md_mode,
                    is_pipeline=False,
                    table_warnings=middle_json.get("_table_cell_warnings"),
                    table_resolutions=middle_json.get("_table_cell_warning_resolutions"),
                )
                _write_mineru_debug_artifacts(
                    pdf_file_name=pdf_file_name,
                    middle_json=middle_json,
                    model_list=model_list,
                    md_writer=md_writer,
                    debug_output_dir=debug_output_dir,
                )


def _write_md_only(
    pdf_info,
    pdf_file_name: str,
    local_image_dir: str,
    md_writer: FileBasedDataWriter,
    f_make_md_mode: MakeMode,
    is_pipeline: bool,
    table_warnings=None,
    table_resolutions=None,
):
    """只写 md（保留 images/ 目录用于 md 引用）"""
    _attach_pdf_table_source_coordinates(pdf_info)
    image_dir = str(os.path.basename(local_image_dir))
    make_func = pipeline_union_make if is_pipeline else vlm_union_make

    md_content_str = make_func(pdf_info, f_make_md_mode, image_dir)
    if table_resolutions:
        import base64
        import json

        payload = json.dumps(table_resolutions, ensure_ascii=False).encode("utf-8")
        encoded = base64.b64encode(payload).decode("ascii")
        md_content_str = f"<!-- TABLE_CELL_WARNING_RESOLUTIONS_BASE64:{encoded} -->\n\n" + md_content_str
    if table_warnings:
        import base64
        import json

        payload = json.dumps(table_warnings, ensure_ascii=False).encode("utf-8")
        encoded = base64.b64encode(payload).decode("ascii")
        md_content_str = f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->\n\n" + md_content_str
    md_writer.write_string(f"{pdf_file_name}.md", md_content_str)

    logger.info(f"[MD-ONLY] local output dir is {md_writer.base_dir if hasattr(md_writer, 'base_dir') else 'N/A'}")


def _attach_pdf_table_source_coordinates(pdf_info) -> None:
    """Preserve source page/table coordinates in Markdown table HTML."""
    for page_position, page_info in enumerate(pdf_info or []):
        raw_page_index = page_info.get("page_idx")
        try:
            page_number = int(raw_page_index if raw_page_index is not None else page_position) + 1
        except (TypeError, ValueError):
            page_number = page_position + 1
        for table_index, (span, bbox_value) in enumerate(
            table_span
            for block in page_info.get("para_blocks", []) or []
            for table_span in _iter_table_spans(block)
        ):
            attributes = (
                f' data-docverify-source-page="{page_number}"'
                f' data-docverify-source-table="{table_index}"'
            )
            try:
                bbox = tuple(float(value) for value in bbox_value)
            except (TypeError, ValueError):
                bbox = ()
            if len(bbox) == 4:
                attributes += ' data-docverify-source-bbox="' + ",".join(f"{value:g}" for value in bbox) + '"'
            span["html"] = _attach_table_source_attributes(str(span.get("html") or ""), attributes)


def parse_doc_md_only(
    path_list: list[Path],
    output_dir,
    lang="ch",
    backend="hybrid-auto-engine",
    method="auto",
    server_url=None,
    start_page_id=0,
    end_page_id=None,
    debug_output_dir=None,
    **kwargs
):
    try:
        backend = resolve_mineru_backend(backend)
        kwargs = _apply_default_lmdeploy_kwargs(backend, kwargs)
        _apply_default_mineru_runtime_env(backend)
        file_name_list = []
        pdf_bytes_list = []
        lang_list = []

        for path in path_list:
            file_name = str(Path(path).stem)
            pdf_bytes = read_fn(path)
            file_name_list.append(file_name)
            pdf_bytes_list.append(pdf_bytes)
            lang_list.append(lang)

        do_parse_md_only(
            output_dir=output_dir,
            pdf_file_names=file_name_list,
            pdf_bytes_list=pdf_bytes_list,
            p_lang_list=lang_list,
            backend=backend,
            parse_method=method,
            server_url=server_url,
            start_page_id=start_page_id,
            end_page_id=end_page_id,
            debug_output_dir=debug_output_dir,
            **kwargs
        )
    except Exception as e:
        logger.exception(e)
        raise


if __name__ == "__main__":
    __dir__ = os.path.dirname(os.path.abspath(__file__))
    pdf_files_dir = os.path.join(__dir__, "pdfs")
    output_dir = os.path.join(__dir__, "output")

    pdf_suffixes = ["pdf"]
    image_suffixes = ["png", "jpeg", "jp2", "webp", "gif", "bmp", "jpg"]

    doc_path_list = []
    for doc_path in Path(pdf_files_dir).glob("*"):
        if guess_suffix_by_path(doc_path) in pdf_suffixes + image_suffixes:
            doc_path_list.append(doc_path)

    # 如果网络问题无法下载模型，可用 modelscope 源
    # os.environ["MINERU_MODEL_SOURCE"] = "modelscope"

    # ✅ 只输出 md（以及 images/）
    parse_doc_md_only(doc_path_list, output_dir, backend="hybrid-auto-engine")
    # 其他可选：
    # parse_doc_md_only(doc_path_list, output_dir, backend="pipeline")
    # parse_doc_md_only(doc_path_list, output_dir, backend="vlm-auto-engine")
    # parse_doc_md_only(doc_path_list, output_dir, backend="hybrid-http-client", server_url="http://127.0.0.1:30000")
