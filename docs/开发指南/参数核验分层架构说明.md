# 参数核验 Profile 结构说明

本文说明参数核验后续如何按“通用规则 + 仪器/规程 profile”拆分。当前代码已新增 `langchain_app/checks/parameter/profiles/` 作为声明式 profile 层，第一步不改变现有核验行为，只明确后续扩展边界。

## 1. 为什么需要 Profile 层

当前参数核验核心集中在：

- `parameter.py`：主流程、批处理、报告拼接。
- `rules.py`：语义目标、别名、字段规则。
- `contracts.py`：解析行合同化。
- `semantic.py`：证书行和 KB 条目的语义识别。
- `selector.py`：候选 KB 选择。
- `validator.py`：范围、误差、不确定度判定。

这些模块已经有较完整的通用能力，但特殊仪器规则继续堆在 `rules.py` 或 `parameter.py` 会越来越难维护。Profile 层用于回答：

```text
这份证书属于哪类仪器/规程？
应该启用哪些 semantic target？
有哪些字段探针或判定策略要特殊处理？
哪些逻辑仍走通用 validator？
```

## 2. 第一版分类依据

当前根据 `pdf/` 目录中的证书分类，先建立以下 profile：

| Profile | PDF 类别/仪器 | 主要 semantic target | 特殊点 |
| --- | --- | --- | --- |
| `time_frequency.counter` | 通用计数器、频率计、微波频率计数器 | `frequency_accuracy`、`period_accuracy`、`period_range`、`count_accuracy`、`input_sensitivity`、`reference_oscillator` | 同一证书常混合频率、周期、计数、时基 |
| `time_frequency.time_interval` | 时间间隔测量仪、时间间隔发生器、脉冲计数器、脉冲分配放大器、时间检定仪 | `period_accuracy`、`period_range`、`count_accuracy`、`input_sensitivity` | 脉宽、周期、占空比、输出时间间隔字段探针不同 |
| `time_frequency.stopwatch_timer` | 秒表、时间继电器计时器、JJG 488 瞬时日差测量仪 | `period_accuracy`、`period_range`、`reference_oscillator` | 日差/月差/走时误差按 `limit_error`，输出时间间隔用专属 subtype |
| `time_frequency.frequency_standard` | 铷原子频率标准、石英晶体频率标准、石英晶体振荡器、频标比对器 | `reference_oscillator`、`frequency_accuracy`、`frequency_range` | 开机特性、频率稳定度、日老化率、复现性不能当普通频率误差 |
| `time_frequency.gnss` | GNSS 信号模拟器、信号转发器、采集回放仪 | `frequency_accuracy`、`power_accuracy`、`phase_noise`、`modulation_quality`、`spectral_purity`、`dynamic_range`、`cnr_consistency`、`position_consistency` | 载波频率、EVM、相位误差、IQ 偏置、伪距/位置一致性都是特殊规则 |
| `rf_microwave.signal_source` | 射频/微波信号源、频谱/网络分析相关仪器 | `power_accuracy`、`phase_noise`、`modulation_quality`、`spectral_purity`、`dynamic_range`、`vswr_accuracy`、`impedance_accuracy` | 功率、相位噪声、调制质量不能套普通频率/时间规则 |
| `scope_function.oscilloscope` | 示波器 | `frequency_accuracy`、`period_accuracy`、`dynamic_range`、`frequency_bandwidth`、`rise_time` | bandwidth/rise_time 已专属判定；幅度、垂直偏转、触发等目标尚待补 |
| `scope_function.function_generator` | 函数/任意波形发生器 | 当前先启用 `frequency_accuracy`、`period_accuracy`、`power_accuracy` | 幅度准确度、失真、波形参数后续单独建模 |
| `generic.default` | 未识别仪器 | 全部通用 semantic target | 只走通用规则，不做仪器专属修正 |

## 3. 代码结构

```text
langchain_app/checks/parameter/
  profiles/
    base.py                  # InstrumentProfile / ProfileMatch
    registry.py              # PROFILE_REGISTRY、match_profiles、best_profile
    general.py               # generic.default
    time_frequency.py        # 时间频率类 profile
    rf_microwave.py          # 射频/微波类 profile
    oscilloscope_function.py # 示波器/函数类 profile
```

Profile 是声明式配置，不直接执行判定。核心字段：

- `profile_id`：稳定 ID，例如 `time_frequency.gnss`。
- `instrument_aliases`：从 JSON `仪器名称` 匹配。
- `criterion_aliases`：从 `校准依据` 匹配。
- `pdf_category_aliases`：从 PDF 目录或批处理相对路径匹配。
- `semantic_targets`：该仪器族允许启用的语义目标。
- `special_policies`：特殊字段探针、比较模式或人工复核策略说明。
- `priority`：多个 profile 命中时的优先级，数字越小越优先。

## 4. 通用部分与特殊仪器差异

通用部分保留在现有模块：

- 数值解析：`parser_core.py`
- 参数合同：`contracts.py`
- 通用语义识别：`semantic.py`
- KB 候选选择：`selector.py`
- 范围/误差/U 判定：`validator.py`
- 报告渲染：`reporter.py`

特殊仪器 profile 只处理差异：

- 哪些 semantic target 可用。
- 某个参数行应该使用哪个 subtype。
- 某个字段应该作为测量值、条件轴、误差值还是 U 探针。
- 知识库缺项时应 REVIEW 还是 ERROR。
- 某类仪器是否需要额外人工复核说明。

不建议把完整 validator 复制到每个仪器目录。特殊 profile 应尽量只提供“路由和策略”，底层判定继续复用通用函数。

## 5. 落地进展与后续步骤

### 5.1 已完成（截至 2026-06-25）

- profile 数据结构（`InstrumentProfile`、`ProfileMatch`、`PROFILE_REGISTRY`）。
- 第一批 profile：time_frequency 五类、rf_microwave、scope_function 两类、generic.default。
- 可执行规则包层 `rule_sets/`（`InstrumentRuleSet`、`ParameterRuleContext`、按仪器类型分别构建）。
- 路由器 `rule_sets/router.py::resolve_parameter_rule_context`。
- 主流程接入：`parameter.py` 已 import router，`selector.py` / `semantic.py` 已接受 `semantic_whitelist` 参数过滤候选 target。
- 防御断言：router 出口拒绝非通用类型的空 `semantic_targets`，避免新仪器类型忘列 targets 时静默放行所有规则。
- **阶段 A 骨架（2026-06-25）**：`InstrumentRuleSet` 已新增四个向后兼容字段
  `field_probes` / `comparison_modes` / `kb_gap_policy`（默认 `"review"`）/ `llm_context_hint`（默认空），
  并提供 `probe_for()` / `comparison_mode_for()` 访问器与 `ParameterRuleContext` 透传属性；
  `to_summary()` 已纳入四字段。默认值等价于通用路径，现有仪器行为不变。
  回归测试见 `tests/test_parameter_rule_sets.py`。

- **按仪器/语义解耦（2026-06-25，行为等价）**：把 `parameter.py` 内仪器/语义专属逻辑物理下沉，
  并把核心范围评估改为注册表派发。`parameter.py` 6252 → ~5000 行。新增模块：

  ```text
  checks/parameter/
    text_utils.py                共享 coerce_text（最低层，无依赖）
    param_access.py              参数 dict 访问器：contract/detail/normalized/parser_meta + 别名匹配
    param_fields.py              字段提取层：measure/reference/error/point/limit/cert_u/condition + 功率误差推导
    rule_sets/
      input_sensitivity_rules.py 输入灵敏度业务 override / 乱码判定 / 复合范围
      reference_oscillator_rules.py 频标探针歧义、范围 override、频率值探针
      power_rules.py             功率类叶子谓词
      semantic_rules/            语义范围派发层（base/registry + input_sensitivity/reference_oscillator handler）
  ```

  `_evaluate_selected_kb_results` 不再内联点名仪器，改为构造 `RangeEvalContext` 调用
  `semantic_rules.evaluate_range`；`field_probes`/`comparison_modes` 已在 `time_frequency` builder 声明并可经
  `rule_context` 读取（当前行为中性，供诊断与后续按 subtype 分流）。各模块均有合成单测：
  `tests/test_param_fields.py`、`test_reference_oscillator_rules.py`、`test_power_rules.py`、
  `test_input_sensitivity_rules.py`、`test_semantic_rule_dispatch.py`。
  依赖方向严格单向：rule_sets/param_fields → param_access/text_utils/底层 parser，绝不反向 import parameter.py。

  > 注：`param_fields` 等字段提取逻辑被数据驱动测试覆盖，但当前 worktree 缺 `local_md` 样本与 `chromadb`，
  > 这类测试无法在此运行；合并前需在主仓库环境补跑确认。

### 5.2 下一步：每人负责一类仪器的规则开发

参数核验后续按仪器类型分给不同成员。简单 alias/白名单变更主要修改 profile 与 family rule_set；新增专属判定时还需修改该族纯函数、handler 和 fixtures：

| 成员 | 仪器类型 | 负责文件 |
| --- | --- | --- |
| A | `time_frequency` | `profiles/time_frequency.py`、`rule_sets/time_frequency.py` |
| B | `rf_microwave` | `profiles/rf_microwave.py`、`rule_sets/rf_microwave.py` |
| C | `scope_function` | `profiles/oscilloscope_function.py`、`rule_sets/oscilloscope_function.py` |
| D | 集成 + `generic` | `profiles/general.py`、`rule_sets/generic.py`、`registry.py`、`router.py`、家族冲突仲裁 |

#### 阶段 A：公共扩展（D 牵头一次性 PR）✅ 已落地

为支撑"按仪器开发不同核验规则"，给 `InstrumentRuleSet` 加四个向后兼容字段：

- `field_probes: Mapping[str, str]` — subtype → 字段提取策略名（GNSS 的 IQ 偏置探针、秒表的日差探针等）。
- `comparison_modes: Mapping[str, str]` — subtype → 范围/误差比较模式（如频标稳定度用 Allan、普通频率用相对误差）。
- `kb_gap_policy: Literal["review", "error", "fail"]` — 知识库缺项时的判定口径，默认 `"review"`。
- `llm_context_hint: str` — 仪器专属 LLM 提示词增量，默认空。

默认空 = 走通用路径，已有仪器类型无需修改。**字段已加入 `rule_sets/common.py`**；下一步（阶段 B）才是各仪器族在自己的 builder 里填这些字段，并由 `parameter.py` 在对应核验阶段读取 `context.probe_for()` / `context.comparison_mode_for()` / `context.kb_gap_policy` / `context.llm_context_hint` 真正消费它们。

#### 阶段 B：各仪器类型补充内容（A/B/C/D 并行）

每族在自己的 rule_set 里填上述四个字段；profile 里补充别名（仪器名 / 规程号 / PDF 目录）。

#### 阶段 C：测试 fixture 与回归（每人各自）

- 每族在 `tests/fixtures/parameter/<family>/` 放至少 3 份真实证书 JSON（PASS / FAIL / REVIEW 各 1）。
- 至少三个测试：profile 匹配测试、semantic 白名单测试、判定测试。
- 阶段启动前每人先用 `pdf/` 下本族证书跑 graph 生成 JSON，作为后续回归基线。

### 5.3 新增仪器族扩展模板

未来新增电学、温度、几何等仪器类型的固定 5 步：

1. 在 `profiles/<family>.py` 新增或扩展 `InstrumentProfile`。
2. 在 `rule_sets/<family>.py` 新增 `build_<family>_rule_set`，**必须显式列出 `semantic_targets`**，否则 router 防御断言会拒绝。
3. 在 `profiles/registry.py` 的 `PROFILE_REGISTRY` 加入新 profile 列表。
4. 在 `rule_sets/router.py` 的 `_FAMILY_BUILDERS` 注册新 family。
5. 补测试：profile 匹配、白名单收敛、至少一个 PASS 判定。

### 5.4 已识别的工程风险

- **多种仪器类型同时命中**：GNSS 同时是时频和射频，目前 `match_profiles` 按 priority 取首位，owner 单一。建议 `InstrumentRuleSet` 加 `co_owners: Tuple[str, ...]`，多类型命中时所有 co_owner 都要 sign-off。
- **selector 空白名单兜底**：`_target_allowed` 当 `semantic_whitelist` 为空时放行所有 target。已通过 router 出口断言保证非通用类型必定有 targets；兜底仅作为通用路径和未经 router 的旧调用方的保底。
- **测试 fixture 准备**：没有真实证书 JSON，规则改动无法回归。阶段 C 启动前每人先准备好基线。

## 6. 规范化解耦后的模块地图与扩展契约（2026-06）

经多轮解耦，`parameter.py` 从 6252 行降至约 1000 行（仅余顶层入口 `check_parameters` /
`parameter_check_wrapper` / `run_llm_mode`、运行时重绑定基础设施与版本戳）；仪器/语义专属逻辑、
字段提取、探针解析、KB 适配、报告渲染、单行评估、LLM 辅助调度、批处理编排均已拆为单向依赖、可单测的模块。

### 6.1 分层（物理子包按层归类，依赖严格自底向上，下层绝不反向 import `parameter.py`）

每一层对应一个**物理子包目录**，import 路径即层次：

```
parameter/
├─ parameter.py                入口层：check_parameters / parameter_check_wrapper / run_llm_mode
│                              + 运行时重绑定基础设施 + 版本戳
├─ foundation/   (L0 基础)     text_utils · param_access · contracts · param_types
├─ parsing/      (L1 解析)     parser_core · parser_domain · parser_io · param_fields
├─ knowledge/    (L2 检索/语义/选择)  retrieval · semantic · rules · selector · kb_adapter
├─ profiles/     (L3 识别)     <family> 别名 + semantic_targets + registry
├─ rule_sets/    (L3-L4 准入/判定)  common · router · <family> · <family>_rules · semantic_rules/
├─ judgment/     (L4-L5 判定/评估)  validator · probe_resolution · evaluation
├─ llm_assist/   (L6 LLM 辅助)  runtime（planner/auditor 调度）· planner（决策客户端）
└─ reporting/    (L7 编排/报告)  batch（run_agentic_batch + 行合并/收集）· report_render · reporter
```

> import 风格：包内统一用相对导入（`from ..knowledge.selector import X`）；包外/测试用绝对路径
> （`from langchain_app.checks.parameter.knowledge.selector import X`）。

> 运行时热重载边界：`parameter._refresh_runtime_dependency_bindings()` 的快路径只刷新
> parameter.py 自身对深层依赖的绑定；已抽出的同级模块（batch / evaluation / llm_assist.runtime
> 等）在各自 import 时绑定深层依赖，长驻进程改其内部逻辑需整进程重启（详见该函数 docstring）。

### 6.2 仪器族扩展契约（加/改一类仪器只动这 5 类文件）

| 文件 | 内容 |
| --- | --- |
| `profiles/<family>.py` | 别名（仪器名 / 规程号 / PDF 目录）+ `semantic_targets` |
| `rule_sets/<family>.py` | builder：白名单 + `field_probes` + `comparison_modes` + `kb_gap_policy` + `llm_context_hint` |
| `rule_sets/<family>_rules.py` | 该族专属判定函数（纯函数，仅依赖底层 L0–L2） |
| `rule_sets/semantic_rules/<semantic>.py` | handler：`range_strategy` / `range_ambiguity` / `range_override` |
| `tests/fixtures/parameter/<family>/` + 测试 | PASS / FAIL / REVIEW 合成参数行各 ≥1 |

**按变更类型注册**（集成 owner 评审）：新增 profile 文件才改 `PROFILE_REGISTRY`，新增 family 才改 `_FAMILY_BUILDERS`，新增专属 range handler 才改 `SEMANTIC_RANGE_HANDLERS`。注册一致性由 `tests/test_family_registration_consistency.py` 守护。

匹配证据优先级固定为：**仪器名 > PDF 分类 > 规程号**。规程号仅在前两类证据均未命中时兜底，且只有能与仪器类别稳定一一对应的编号才允许写入 `criterion_aliases`。

### 6.3 分工地图

| 组 | 负责文件 | 契约边界 |
| --- | --- | --- |
| PDF 解析组 | `parser_*` · `param_fields` · `contracts` | 交付 ParameterContractV2 + 字段 |
| RAG 组 | `retrieval` · `kb_adapter` | 交付 KB 候选 dict（字段完整 + source/distance） |
| 仪器族 owner A/B/C/D | `profiles/<family>` · `rule_sets/<family>` · `<family>_rules` · `semantic_rules/<semantic>` · `fixtures/<family>` | 消费 RuleContext + KB 候选；交付判定 handler |
| 核心/集成组 | `param_types` · `evaluation` · `llm_assist/` · `batch` · `parameter` · `report_render` · `reporter` · `router` · `semantic_rules/registry` · `selector` · `semantic` · `rules` · `validator` | 维护核心契约与编排，评审注册 |

### 6.4 验证铁律

每次抽取/改动遵守：① AST 未定义名检查（防遗漏导入）② 合成单测覆盖每个被抽函数 ③ import 冒烟（无循环依赖）④ stash 基线比对全量参数测试（worktree 恒为 9 个预存 chromadb/local_md 失败，新增 0）⑤ 合并前主仓库环境补跑数据驱动测试。

### 6.5 L6 LLM 辅助层：确定性优先 + agent 兜底 + 反哺回路

语义目标路由（`knowledge/semantic.py` 的加权打分）是**确定性主判定**——快、零成本、可复现、可单测、可审计，处理 90%+ 清晰行。LLM agent 只兜长尾，**绝不取代主判定**。计量核验是高合规场景，确定性规则是资产。

```
确定性打分(主判定)
  → 低置信/可疑 → 触发 agent(planner/auditor 兜底)   [llm_assist/runtime.py]
  → agent 决策写入 trace(sidecar JSON)
  → feedback 聚合成确定性规则提案                      [llm_assist/feedback.py]
  → 人工 review 并入 SEMANTIC_CATALOG / _SEMANTIC_RULE_PRIORITY
  → 下次确定性直接命中(不再惊动 agent) ── 覆盖面自扩、对 agent 依赖下降
```

**触发结构化**（`llm_assist/trigger_policy.py`）：semantic-auditor 的可疑信号收口为声明式检测器表 `AUDITOR_SIGNAL_DETECTORS` + 类型化 `TriggerSignal`/`TriggerDecision`。加/调触发信号只动检测器表；`runtime.py` 委托调用，行为等价。

**反哺回路**（`llm_assist/feedback.py`）：把 planner/auditor trace 里 agent 接管/建议的 `(语义目标, 标题)` 聚合成规则提案，**自动过滤**已被现有 `section_aliases` 识别的标题，标注未登记 `_SEMANTIC_RULE_PRIORITY` 的目标（⚠ 易被通用目标抢路由）。离线、不调 LLM：`python -m langchain_app.checks.parameter.llm_assist.feedback <trace_dir>`。

> 路由优先级铁律：单边限/专属目标（别名很具体）在 `_SEMANTIC_RULE_PRIORITY` 中须高于通用 accuracy/range，否则会被 `period_range`/`frequency_range` 抢走（参见 rise_time/overshoot 的 430）。新增专属目标务必同步登记优先级——这也是 feedback 提案 ⚠ 标记要提示的点。
