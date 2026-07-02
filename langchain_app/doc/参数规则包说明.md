# 参数核验规则包说明

本目录用于把参数核验规则按仪器类别拆分，避免所有规则都堆在 `parameter.py` 或 `rules.py` 中。

## 代码分层

- `common.py`: 通用核验阶段与数据结构。所有仪器共用 PDF 参数契约、KB 同依据候选选择、范围核验、误差核验、不确定度核验、Markdown 报告组装。
- `router.py`: 根据证书中的仪器名称、校准依据、PDF 分类选择本次使用的规则包。
- `time_frequency.py`: 时间频率类仪器规则包，例如计数器、时间间隔、秒表、频率标准、GNSS。
- `rf_microwave.py`: 射频/微波类仪器规则包，例如信号源、频谱/网络相关仪器。
- `oscilloscope_function.py`: 示波器、函数/任意波形发生器规则包。
- `generic.py`: 未识别到专属仪器时的通用 fallback。

## 执行方式

主流程在 `parameter.py` 中调用 `resolve_parameter_rule_context()` 得到 `ParameterRuleContext`，再把该上下文传给 batch、selector、planner 和 semantic auditor。

规则包的核心输出是 `semantic_whitelist`。它决定当前仪器允许启用哪些参数语义规则，例如：

- 时间频率计数器: `frequency_accuracy`、`period_accuracy`、`input_sensitivity`、`reference_oscillator`
- 射频微波信号源: `power_accuracy`、`phase_noise`、`modulation_quality`、`spectral_purity`
- GNSS: `frequency_accuracy`、`power_accuracy`、`modulation_quality`、`position_consistency`

如果解析出的参数语义不在当前规则包白名单内，selector 会将其降为 `unknown`，进入人工复核路径，而不会误用其他仪器的核验规则。

## 扩展新仪器

1. 在 `profiles/` 中新增或完善仪器 profile，用别名匹配证书中的仪器名称、依据号或 PDF 分类。
2. 在对应的 `rule_sets/*.py` 中定义该仪器允许的 `semantic_targets` 和特殊策略说明。
3. 如属于全新仪器族，在 `router.py` 中注册新的 family builder。
4. 为新增规则补充测试，至少覆盖 profile 匹配、semantic 白名单、越界规则拒绝。

