"""每个 PDF 分类至少有一份真实解析样本，并且参数语义不得越过 profile 白名单。

目录路由正确只解决了“这份证书属于谁”；本测试再验证“该类别真实证书解析出的
参数能否由所属 profile 接住”。发现新语义时，开发者必须明确扩充 profile/rule set
或将其按证据不足处理，禁止静默回退到 generic。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from langchain_app.checks.parameter import parameter as parameter_module
from langchain_app.checks.parameter.profiles import best_profile
from md_parser_no_llm import parse_md_to_json

from tests.test_pdf_category_profile_coverage import (
    CATEGORY_PROFILE_EXPECTATIONS,
    PDF_ROOT,
    REPOSITORY_ROOT,
)


LOCAL_MD_ROOT = REPOSITORY_ROOT / "local_md"

# 该证书的参数表是图片，当前 Markdown 没有可机器读取的测量结果表。这里显式
# 声明它必须走“无参数行→人工复核”路径，而不是伪造数值规则或静默跳过。
IMAGE_TABLE_REVIEW_CATEGORIES = set()

# 已通过项目 MinerU 正式入口尝试、但页级重试仍未产生 Markdown 的 PDF。它们不能
# 被静默略过：批量核验应把“解析不可用”呈现为 REVIEW。解析器/模型恢复后可删除对应项。
PARSER_REVIEW_PDFS = {
    ("示波器", "1GA26000098-0006.pdf"),
    ("时间和频率证书2026/脉冲分配放大器", "2GB25019519-0014.pdf"),
}

# 当前解析器已能从这两份历史上按图片表处理的 Markdown 中提取参数，
# 因此不再把它们列为“无参数→人工复核”豁免样本；它们必须走 profile 准入校验。
IMAGE_TABLE_REVIEW_SAMPLES = set()

# 此目录是历史汇总入口，包含多个其他目录的 PDF 副本；它本身只能验证目录路由，
# 参数准入必须按证书的仪器名称重新分派，不能把任意副本都当作计数器样本。
MIXED_AGGREGATE_CATEGORIES = {"通用计数器"}


def _representative_md(pdf_category: str) -> Path:
    category_dir = PDF_ROOT / Path(pdf_category)
    for pdf_path in sorted(category_dir.glob("*.pdf")):
        md_path = LOCAL_MD_ROOT / f"{pdf_path.stem}.md"
        if md_path.is_file():
            return md_path
    raise AssertionError(f"{pdf_category} 未找到与 PDF 同名的 local_md 样本")


def _all_category_md_samples() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """返回每个非汇总目录中所有可供参数核验的 PDF/Markdown 对。"""
    samples = []
    missing = []
    for pdf_category in CATEGORY_PROFILE_EXPECTATIONS:
        if pdf_category in MIXED_AGGREGATE_CATEGORIES:
            continue
        category_dir = PDF_ROOT / Path(pdf_category)
        for pdf_path in sorted(category_dir.glob("*.pdf")):
            md_path = LOCAL_MD_ROOT / f"{pdf_path.stem}.md"
            if md_path.is_file():
                samples.append((pdf_category, pdf_path.stem))
            else:
                missing.append((pdf_category, pdf_path.name))
    return samples, missing


ALL_CATEGORY_MD_SAMPLES, MISSING_CATEGORY_MD_SAMPLES = _all_category_md_samples()


def test_every_non_aggregate_pdf_has_a_local_md_sample():
    actual_missing = set(MISSING_CATEGORY_MD_SAMPLES)
    assert actual_missing <= PARSER_REVIEW_PDFS, (
        "以下 PDF 缺少 local_md 且未声明为解析 REVIEW 边界："
        f"{sorted(actual_missing - PARSER_REVIEW_PDFS)}"
    )


@pytest.mark.parametrize(
    "pdf_category, expected_profile_id",
    CATEGORY_PROFILE_EXPECTATIONS.items(),
)
def test_representative_pdf_category_params_are_admitted_by_its_profile(
    pdf_category: str,
    expected_profile_id: str,
):
    profile = best_profile(pdf_category=pdf_category)
    assert profile is not None
    assert profile.profile_id == expected_profile_id

    if pdf_category in MIXED_AGGREGATE_CATEGORIES:
        return

    md_path = _representative_md(pdf_category)
    parsed = parse_md_to_json(str(md_path))
    params = parameter_module.collect_certificate_params(parsed)
    if pdf_category in IMAGE_TABLE_REVIEW_CATEGORIES or (pdf_category, md_path.stem) in IMAGE_TABLE_REVIEW_SAMPLES:
        assert not params, f"{md_path.name} 已可解析参数，请移除图片表复核豁免并补参数断言"
        return
    assert params, f"{md_path.name} 未解析出任何参数行"

    admitted_targets = set(profile.semantic_targets)
    unsupported = []
    for param in params:
        contract = param.get("__parameter_contract") or {}
        target = str(contract.get("semantic_target") or "").strip()
        if target and target not in admitted_targets:
            unsupported.append((param.get("param_name", ""), target))

    assert not unsupported, (
        f"{pdf_category} 的样本 {md_path.name} 解析出了 profile 未声明的参数语义: "
        f"{unsupported[:5]}；请补 profile/rule set 或明确复核策略"
    )


@pytest.mark.parametrize("pdf_category, pdf_stem", ALL_CATEGORY_MD_SAMPLES)
def test_every_pdf_sample_is_admitted_or_has_an_explicit_image_table_review_boundary(
    pdf_category: str,
    pdf_stem: str,
):
    """覆盖同一目录下的全部证书，而非仅验证一个代表样本。"""
    profile = best_profile(pdf_category=pdf_category)
    assert profile is not None
    md_path = LOCAL_MD_ROOT / f"{pdf_stem}.md"
    params = parameter_module.collect_certificate_params(parse_md_to_json(str(md_path)))

    if pdf_category in IMAGE_TABLE_REVIEW_CATEGORIES:
        assert not params, f"{md_path.name} 已可解析参数，请取消图片表 REVIEW 边界并执行准入校验"
        return

    sample_key = (pdf_category, pdf_stem)
    if sample_key in IMAGE_TABLE_REVIEW_SAMPLES:
        assert not params, f"{md_path.name} 已可解析参数，请取消图片表 REVIEW 边界并执行准入校验"
        return

    assert params, f"{pdf_category}/{md_path.name} 未解析出参数行，应补解析或明确 REVIEW 边界"
    admitted_targets = set(profile.semantic_targets)
    unsupported = sorted(
        {
            (str(param.get("param_name") or ""), str((param.get("__parameter_contract") or {}).get("semantic_target") or ""))
            for param in params
            if str((param.get("__parameter_contract") or {}).get("semantic_target") or "").strip()
            not in admitted_targets
        }
    )
    assert not unsupported, (
        f"{pdf_category}/{md_path.name} 存在 profile 未准入语义: {unsupported[:8]}；"
        "请补 profile/rule set 或明确 REVIEW 边界"
    )
