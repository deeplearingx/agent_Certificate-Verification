"""Conservative repairs for truncated MinerU table captions.

MinerU hybrid parsing uses an ``ocr_text`` seed box to collect native PDF
characters for a ``table_caption`` block.  Some calibration certificates put a
marker (for example ``▽``) near the right edge of the table while the detected
caption box stops immediately after the title text.  In that case the character
exists in the PDF text layer, but falls outside both boxes and is lost before
``middle.json`` is built.

This module deliberately does not infer or insert any character.  It only
widens a tightly matched caption/OCR box pair to the right edge of the
immediately following table.  MinerU then reads whatever is actually present in
the PDF character layer.
"""

from __future__ import annotations

import copy
from typing import Any, Iterable


_REPAIR_VERSION = 1
_MAX_VERTICAL_GAP = 0.03
_MAX_LEFT_EDGE_DELTA = 0.03
_MAX_OCR_EDGE_DELTA = 0.012
_MIN_RIGHT_EXPANSION = 0.01


def table_caption_boundary_repair_config() -> dict[str, Any]:
    """Return cache-relevant configuration for the repair rule."""

    return {
        "enabled": True,
        "version": _REPAIR_VERSION,
        "max_vertical_gap": _MAX_VERTICAL_GAP,
        "max_left_edge_delta": _MAX_LEFT_EDGE_DELTA,
        "max_ocr_edge_delta": _MAX_OCR_EDGE_DELTA,
        "min_right_expansion": _MIN_RIGHT_EXPANSION,
    }


def _normalized_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        bbox = [float(part) for part in value]
    except (TypeError, ValueError):
        return None
    x0, y0, x1, y1 = bbox
    if not (
        0.0 <= x0 < x1 <= 1.0
        and 0.0 <= y0 < y1 <= 1.0
    ):
        return None
    return bbox


def _find_paired_table(
    page_model: list[dict[str, Any]],
    caption_index: int,
    caption_bbox: list[float],
) -> tuple[int, dict[str, Any], list[float]] | None:
    candidates: list[
        tuple[float, float, int, dict[str, Any], list[float]]
    ] = []
    for table_index in range(caption_index + 1, len(page_model)):
        item = page_model[table_index]
        if item.get("type") != "table":
            continue
        table_bbox = _normalized_bbox(item.get("bbox"))
        if table_bbox is None:
            continue

        vertical_gap = table_bbox[1] - caption_bbox[3]
        if vertical_gap < -0.005 or vertical_gap > _MAX_VERTICAL_GAP:
            continue
        left_edge_delta = abs(table_bbox[0] - caption_bbox[0])
        if left_edge_delta > _MAX_LEFT_EDGE_DELTA:
            continue
        if caption_bbox[2] <= table_bbox[0]:
            continue
        if table_bbox[2] - caption_bbox[2] < _MIN_RIGHT_EXPANSION:
            continue
        candidates.append(
            (
                max(vertical_gap, 0.0),
                left_edge_delta,
                table_index,
                item,
                table_bbox,
            )
        )

    if not candidates:
        return None
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1], candidate[2]))
    _, _, table_index, table, table_bbox = candidates[0]
    return table_index, table, table_bbox


def _matching_ocr_indices(
    page_model: list[dict[str, Any]],
    caption_bbox: list[float],
) -> list[int]:
    matches: list[int] = []
    for index, item in enumerate(page_model):
        if item.get("type") != "ocr_text":
            continue
        ocr_bbox = _normalized_bbox(item.get("bbox"))
        if ocr_bbox is None:
            continue
        if all(
            abs(ocr_bbox[edge] - caption_bbox[edge])
            <= _MAX_OCR_EDGE_DELTA
            for edge in range(4)
        ):
            matches.append(index)
    return matches


def repair_hybrid_table_caption_bboxes(
    model_list: Any,
) -> list[dict[str, Any]]:
    """Widen unambiguous table-caption and OCR seed boxes in place.

    A repair is performed only when all of these conditions hold:

    * coordinates use MinerU's normalized 0..1 coordinate system;
    * an immediately following table is vertically adjacent and left-aligned;
    * the caption does not already reach the table's right edge;
    * exactly one ``ocr_text`` box matches the original caption box.

    The returned records are JSON serializable and can be attached to debug
    artifacts.  Calling the function again is idempotent.
    """

    if not isinstance(model_list, list):
        return []

    repairs: list[dict[str, Any]] = []
    for page_index, page_model in enumerate(model_list):
        if not isinstance(page_model, list):
            continue
        for caption_index, caption in enumerate(page_model):
            if not isinstance(caption, dict):
                continue
            if caption.get("type") != "table_caption":
                continue
            caption_bbox = _normalized_bbox(caption.get("bbox"))
            if caption_bbox is None:
                continue

            paired_table = _find_paired_table(
                page_model,
                caption_index,
                caption_bbox,
            )
            if paired_table is None:
                continue
            table_index, _, table_bbox = paired_table

            ocr_indices = _matching_ocr_indices(page_model, caption_bbox)
            if len(ocr_indices) != 1:
                continue
            ocr_index = ocr_indices[0]
            ocr_item = page_model[ocr_index]
            ocr_bbox = _normalized_bbox(ocr_item.get("bbox"))
            if ocr_bbox is None:
                continue

            new_right = table_bbox[2]
            old_caption_bbox = list(caption_bbox)
            old_ocr_bbox = list(ocr_bbox)
            caption["bbox"] = [
                caption_bbox[0],
                caption_bbox[1],
                new_right,
                caption_bbox[3],
            ]
            ocr_item["bbox"] = [
                ocr_bbox[0],
                ocr_bbox[1],
                new_right,
                ocr_bbox[3],
            ]
            repairs.append(
                {
                    "repair": "table_caption_pdf_text_boundary",
                    "version": _REPAIR_VERSION,
                    "page_index": page_index,
                    "caption_model_index": caption_index,
                    "table_model_index": table_index,
                    "ocr_model_index": ocr_index,
                    "caption_bbox_before": old_caption_bbox,
                    "caption_bbox_after": list(caption["bbox"]),
                    "ocr_bbox_before": old_ocr_bbox,
                    "ocr_bbox_after": list(ocr_item["bbox"]),
                    "middle_status": "pending_rebuild",
                }
            )

    return repairs


def _iter_blocks(blocks: Iterable[dict[str, Any]]):
    for block in blocks:
        if not isinstance(block, dict):
            continue
        yield block
        yield from _iter_blocks(block.get("blocks", []))


def _find_caption_block(
    page_info: dict[str, Any],
    model_index: int,
) -> dict[str, Any] | None:
    blocks = [
        *page_info.get("para_blocks", []),
        *page_info.get("discarded_blocks", []),
    ]
    for block in _iter_blocks(blocks):
        if (
            block.get("type") == "table_caption"
            and block.get("index") == model_index
        ):
            return block
    return None


def _block_text(block: dict[str, Any]) -> str:
    parts: list[str] = []
    for line in block.get("lines", []):
        if not isinstance(line, dict):
            continue
        for span in line.get("spans", []):
            if not isinstance(span, dict):
                continue
            content = span.get("content")
            if content is not None:
                parts.append(str(content))
    return "".join(parts).strip()


def _contains_unresolved_image(value: Any) -> bool:
    if isinstance(value, dict):
        if "np_img" in value:
            return True
        return any(_contains_unresolved_image(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_unresolved_image(item) for item in value)
    return False


def merge_rebuilt_table_captions(
    middle_json: dict[str, Any],
    rebuilt_pages: dict[int, dict[str, Any]],
    repairs: list[dict[str, Any]],
) -> int:
    """Merge only safe caption-text extensions into the original middle JSON.

    Rebuilt table bodies are intentionally ignored.  A caption block is
    replaced only if the rebuilt text starts with the original text and has a
    non-empty suffix, which prevents an expanded box from overwriting a valid
    title with unrelated neighbouring text.
    """

    pdf_info = middle_json.get("pdf_info", [])
    applied_count = 0
    for repair in repairs:
        page_index = repair["page_index"]
        model_index = repair["caption_model_index"]
        if not (0 <= page_index < len(pdf_info)):
            repair["middle_status"] = "page_missing"
            continue
        rebuilt_page = rebuilt_pages.get(page_index)
        if rebuilt_page is None:
            repair["middle_status"] = "page_not_rebuilt"
            continue

        original = _find_caption_block(pdf_info[page_index], model_index)
        rebuilt = _find_caption_block(rebuilt_page, model_index)
        if original is None or rebuilt is None:
            repair["middle_status"] = "caption_block_missing"
            continue
        if _contains_unresolved_image(rebuilt):
            repair["middle_status"] = "unresolved_ocr_crop"
            continue

        original_text = _block_text(original)
        rebuilt_text = _block_text(rebuilt)
        repair["text_before"] = original_text
        repair["text_after_rebuild"] = rebuilt_text
        if rebuilt_text == original_text:
            repair["middle_status"] = "no_text_change"
            continue
        if not original_text or not rebuilt_text.startswith(original_text):
            repair["middle_status"] = "unsafe_text_change_rejected"
            continue

        appended_text = rebuilt_text[len(original_text):]
        if not appended_text.strip():
            repair["middle_status"] = "blank_suffix_rejected"
            continue

        original.clear()
        original.update(copy.deepcopy(rebuilt))
        repair["appended_text"] = appended_text
        repair["middle_status"] = "applied"
        applied_count += 1

    return applied_count
