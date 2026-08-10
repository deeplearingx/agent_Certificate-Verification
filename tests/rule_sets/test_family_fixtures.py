"""per-family fixtures 结构与白名单一致性测试（无需 chromadb / 真实数据）。

守护：每个 fixture 的 __expected.semantic_target 落在该 family 的 rule_set 白名单内，
且与 __parameter_contract.semantic_target 一致。族 owner 改白名单或加样例时，
本测试拦截二者漂移。
"""

import json
from pathlib import Path

import pytest

from langchain_app.checks.parameter.profiles.registry import PROFILE_REGISTRY
from langchain_app.checks.parameter.rule_sets.router import _FAMILY_BUILDERS

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "parameter"
VALID_INTENTS = {"pass", "fail", "review"}


def _family_whitelists():
    """family -> 该族所有 profile 合并后的 semantic 白名单。"""
    wl: dict[str, set] = {}
    for profile in PROFILE_REGISTRY:
        rs = _FAMILY_BUILDERS[profile.family](profile)
        wl.setdefault(profile.family, set()).update(rs.semantic_whitelist())
    return wl


def _iter_fixture_files():
    if not FIXTURE_ROOT.exists():
        return
    for family_dir in sorted(FIXTURE_ROOT.iterdir()):
        rows_file = family_dir / "param_rows.json"
        if family_dir.is_dir() and rows_file.exists():
            yield family_dir.name, rows_file


def test_fixture_dirs_exist():
    families = {name for name, _ in _iter_fixture_files()}
    assert families, "未发现任何 per-family fixtures"
    # 至少覆盖四个已建族
    for fam in ("time_frequency", "rf_microwave", "scope_function", "generic"):
        assert fam in families, f"缺少 {fam} 的 fixtures"


def test_fixtures_wellformed_and_targets_in_whitelist():
    whitelists = _family_whitelists()
    for family, rows_file in _iter_fixture_files():
        assert family in whitelists, f"fixture 目录 {family} 不是已注册的 family"
        rows = json.loads(rows_file.read_text(encoding="utf-8"))
        assert isinstance(rows, list) and rows, f"{rows_file} 应为非空数组"
        for i, row in enumerate(rows):
            exp = row.get("__expected")
            assert isinstance(exp, dict), f"{family}[{i}] 缺 __expected"
            assert exp.get("intent") in VALID_INTENTS, f"{family}[{i}] intent 非法: {exp.get('intent')}"
            target = exp.get("semantic_target")
            assert target in whitelists[family], (
                f"{family}[{i}] semantic_target={target!r} 不在该族白名单 {sorted(whitelists[family])}"
            )
            # __expected 与 contract 内的 semantic_target 必须一致
            contract_target = (row.get("__parameter_contract") or {}).get("semantic_target")
            assert contract_target == target, (
                f"{family}[{i}] __expected({target}) 与 contract({contract_target}) 的 semantic_target 不一致"
            )
