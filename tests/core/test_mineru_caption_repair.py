from __future__ import annotations

from langchain_app.services.mineru_caption_repair import (
    merge_rebuilt_table_captions,
    repair_hybrid_table_caption_bboxes,
)
from md_parser_no_llm import parse_table_to_rows


def _sample_model():
    return [
        [
            {
                "type": "table_caption",
                "bbox": [0.093, 0.106, 0.559, 0.121],
            },
            {
                "type": "table",
                "bbox": [0.1, 0.124, 0.905, 0.543],
                "content": "<table>unchanged</table>",
            },
            {
                "type": "ocr_text",
                "bbox": [0.09, 0.105, 0.56, 0.122],
                "text": "",
            },
        ]
    ]


def _middle_caption(text: str):
    return {
        "pdf_info": [
            {
                "para_blocks": [
                    {
                        "type": "table",
                        "index": 1,
                        "blocks": [
                            {
                                "type": "table_caption",
                                "index": 0,
                                "lines": [
                                    {
                                        "spans": [
                                            {
                                                "type": "text",
                                                "content": text,
                                            }
                                        ]
                                    }
                                ],
                            },
                            {
                                "type": "table_body",
                                "index": 1,
                                "lines": [
                                    {
                                        "spans": [
                                            {
                                                "type": "table",
                                                "html": "<table>unchanged</table>",
                                            }
                                        ]
                                    }
                                ],
                            },
                        ],
                    }
                ],
                "discarded_blocks": [],
            }
        ]
    }


def test_repair_expands_caption_and_matching_ocr_to_table_right_edge():
    model_list = _sample_model()

    repairs = repair_hybrid_table_caption_bboxes(model_list)

    assert len(repairs) == 1
    assert model_list[0][0]["bbox"] == [
        0.093,
        0.106,
        0.905,
        0.121,
    ]
    assert model_list[0][2]["bbox"] == [
        0.09,
        0.105,
        0.905,
        0.122,
    ]
    assert repairs[0]["caption_model_index"] == 0
    assert repairs[0]["table_model_index"] == 1
    assert repairs[0]["ocr_model_index"] == 2


def test_repair_is_idempotent():
    model_list = _sample_model()

    first = repair_hybrid_table_caption_bboxes(model_list)
    second = repair_hybrid_table_caption_bboxes(model_list)

    assert len(first) == 1
    assert second == []


def test_repair_requires_exactly_one_matching_ocr_box():
    model_list = _sample_model()
    model_list[0].append(
        {
            "type": "ocr_text",
            "bbox": [0.091, 0.105, 0.561, 0.122],
            "text": "",
        }
    )
    original = [list(item["bbox"]) for item in model_list[0]]

    repairs = repair_hybrid_table_caption_bboxes(model_list)

    assert repairs == []
    assert [item["bbox"] for item in model_list[0]] == original


def test_repair_rejects_non_adjacent_table():
    model_list = _sample_model()
    model_list[0][1]["bbox"] = [0.1, 0.2, 0.905, 0.543]

    repairs = repair_hybrid_table_caption_bboxes(model_list)

    assert repairs == []


def test_merge_replaces_only_caption_when_pdf_text_adds_suffix():
    model_list = _sample_model()
    repairs = repair_hybrid_table_caption_bboxes(model_list)
    middle_json = _middle_caption("3 本底噪声(...)")
    rebuilt_page = _middle_caption("3 本底噪声(...) ▽")["pdf_info"][0]
    original_table_body = (
        middle_json["pdf_info"][0]["para_blocks"][0]["blocks"][1]
    )

    applied = merge_rebuilt_table_captions(
        middle_json,
        {0: rebuilt_page},
        repairs,
    )

    caption = middle_json["pdf_info"][0]["para_blocks"][0]["blocks"][0]
    assert applied == 1
    assert caption["lines"][0]["spans"][0]["content"].endswith(" ▽")
    assert (
        middle_json["pdf_info"][0]["para_blocks"][0]["blocks"][1]
        is original_table_body
    )
    assert repairs[0]["middle_status"] == "applied"
    assert repairs[0]["appended_text"] == " ▽"


def test_merge_rejects_changed_prefix():
    model_list = _sample_model()
    repairs = repair_hybrid_table_caption_bboxes(model_list)
    middle_json = _middle_caption("3 本底噪声(...)")
    rebuilt_page = _middle_caption("无关文本 ▽")["pdf_info"][0]

    applied = merge_rebuilt_table_captions(
        middle_json,
        {0: rebuilt_page},
        repairs,
    )

    assert applied == 0
    assert repairs[0]["middle_status"] == "unsafe_text_change_rejected"
    assert (
        middle_json["pdf_info"][0]["para_blocks"][0]["blocks"][0]
        ["lines"][0]["spans"][0]["content"]
        == "3 本底噪声(...)"
    )


def test_repaired_marker_is_preserved_by_md_to_json_row_builder():
    title = (
        "3 本底噪声(Baseline Noise)"
        "(50Ω,偏置0,位置0,最高实时采样率) ▽"
    )

    rows = parse_table_to_rows(
        [
            [
                "通道 (Channel)",
                "偏转因数 (Deflection)",
                "指示值 (Indicated)",
                "U (k=2)",
            ],
            ["CH1", "1 mV/div", "0.080 mV", "0.11 mV"],
        ],
        title,
    )

    assert len(rows) == 1
    assert rows[0]["项目名称"] == title
    assert rows[0]["测量值"] == title
