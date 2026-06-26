"""仪器族注册一致性测试。

规范化目标：加/改一类仪器只动该族文件，但必须在三处注册一致——
  1) profiles/registry.py::PROFILE_REGISTRY
  2) rule_sets/router.py::_FAMILY_BUILDERS
  3) rule_sets/semantic_rules/registry.py::SEMANTIC_RANGE_HANDLERS
本测试断言三处不漂移：每个 profile 的 family 都有对应 builder（否则会被 router 静默
回落到 generic），每个 family 能构造出非空白名单，semantic handler 名称唯一。
"""

from langchain_app.checks.parameter.profiles.registry import PROFILE_REGISTRY
from langchain_app.checks.parameter.rule_sets.router import (
    _FAMILY_BUILDERS,
    resolve_parameter_rule_context,
)
from langchain_app.checks.parameter.rule_sets.semantic_rules.registry import (
    SEMANTIC_RANGE_HANDLERS,
)


def test_every_profile_family_has_a_builder():
    # 若某 profile 的 family 不在 _FAMILY_BUILDERS，router 会静默回落 generic —— 视为注册漂移。
    missing = sorted({p.family for p in PROFILE_REGISTRY} - set(_FAMILY_BUILDERS))
    assert missing == [], f"这些 family 没有在 router._FAMILY_BUILDERS 注册: {missing}"


def test_each_profile_builds_consistent_rule_set():
    for profile in PROFILE_REGISTRY:
        builder = _FAMILY_BUILDERS[profile.family]
        rule_set = builder(profile)
        assert rule_set.family == profile.family, (
            f"{profile.profile_id}: builder 产出 family={rule_set.family} 与 profile.family={profile.family} 不一致"
        )
        # 非 generic 族必须声明非空白名单（与 router 出口断言一致）
        if profile.family != "generic":
            assert rule_set.semantic_whitelist(), f"{profile.profile_id}: 非 generic 族白名单为空"


def test_profile_ids_are_unique():
    ids = [p.profile_id for p in PROFILE_REGISTRY]
    assert len(ids) == len(set(ids)), "PROFILE_REGISTRY 存在重复 profile_id"


def test_semantic_range_handlers_have_unique_names():
    names = [h.name for h in SEMANTIC_RANGE_HANDLERS]
    assert len(names) == len(set(names)), f"semantic handler 名称重复: {names}"
    # handler 名称应是已知语义目标，且出现在某 family 的白名单里（避免悬空 handler）
    all_targets = set()
    for profile in PROFILE_REGISTRY:
        all_targets |= set(_FAMILY_BUILDERS[profile.family](profile).semantic_whitelist())
    for name in names:
        assert name in all_targets, f"semantic handler '{name}' 不在任何 family 的白名单内（悬空）"


def test_resolve_context_works_for_representative_instruments():
    cases = {
        "GNSS signal simulator": "time_frequency",
        "JJF 1471": "rf_microwave",
        "完全未知的奇怪仪器XYZ": "generic",
    }
    for probe, expected_family in cases.items():
        ctx = resolve_parameter_rule_context(instrument_name=probe, criterion=probe)
        assert ctx.rule_set.family == expected_family, (
            f"{probe!r} 解析到 family={ctx.rule_set.family}，期望 {expected_family}"
        )
