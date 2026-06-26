# 参数核验 · 分工与开发指南（DEVELOPMENT ASSIGNMENT）

> 本文回答两件事：**谁负责哪类仪器** + **后续如何按仪器类别开发一条核验规则流程**。
> 配套：种类清单见 [DOC_TYPE_TAXONOMY.md](./DOC_TYPE_TAXONOMY.md)；分层架构见 [PROFILE_ARCHITECTURE.md](./PROFILE_ARCHITECTURE.md) §6。
> **可照抄的样板**：示波器单边限判定（commit `b89ee25`），下文以它作为贯穿实例。

---

## 1. 分工总览（按仪器类别，owner 包整条规则流程）

| owner | 负责大类 (family) | 拥有目录 | 已就绪 | 本期空档（开发目标） |
|---|---|---|---|---|
| **时间频率 owner** | `time_frequency` | `profiles/time_frequency.py` · `rule_sets/time_frequency.py` · `rule_sets/{reference_oscillator,input_sensitivity}_rules.py` · `semantic_rules/{reference_oscillator,input_sensitivity}.py` · `fixtures/time_frequency/` | counter / time_interval / stopwatch_timer / frequency_standard 识别+判定齐全 | **GNSS 专属判定**（信号模拟/转发/采集回放）；period/count fixtures 固化 |
| **示波器/函数 owner** | `scope_function` | `profiles/oscilloscope_function.py` · `rule_sets/oscilloscope_function.py` · `rule_sets/scope_function_rules.py` · `semantic_rules/scope_function.py` · `fixtures/scope_function/` | 识别就绪 + **单边限样板（bandwidth/rise_time）** | 语义识别路由（见 §4 缺口）；幅度准确度/直流偏置/输入阻抗/触发灵敏度 |
| **射频微波 owner** | `rf_microwave` | `profiles/rf_microwave.py` · `rule_sets/rf_microwave.py` · `fixtures/rf_microwave/` | profile 白名单 | 数据到位后建 `semantic_rules/{power,vswr,impedance}.py` + rules + fixtures |
| **核心/集成组** | `generic` + 公共层 | `parameter.py` · `judgment/` · `foundation/` · `reporting/` · `llm_assist/` · `router`/各 `registry` | 通用 range/error/U 引擎、契约、编排 | 维护跨族契约；评审三处注册一致性 |

**边界铁律**：下层只交付数据结构、上层只消费；任何模块不反向 `import parameter.py`；族 owner 不动 `foundation/`、`knowledge/`、`judgment/`、`reporting/`。

---

## 2. 一类仪器的标准开发流程（5 文件 + 3 注册）

新增/扩展一类仪器，**只动这 5 类文件**，并在 **3 处注册**，PR 几乎零冲突：

```
识别 profiles/<family>.py
  → 准入 rule_sets/<family>.py（白名单 + field_probes + comparison_modes + kb_gap_policy + llm_context_hint）
  → 专属判定 rule_sets/<family>_rules.py（纯函数）+ rule_sets/semantic_rules/<sem>.py（handler）
  → 数据 tests/fixtures/parameter/<family>/param_rows.json
注册三处：profiles/registry.py · rule_sets/router.py::_FAMILY_BUILDERS · semantic_rules/registry.py
```

### 开发步骤（RED → GREEN → 验证）
1. **看数据**：从 `pdf/<类别>/` 取真实证书，找出该类特有的判定模式（如示波器的"≥下限/≤上限"单边限）。
2. **写纯判定函数**（`<family>_rules.py`）：只依赖 L0–L2，返回 `{"status","reason","calc_type"}`。先写单测（RED）。
3. **包 handler**（`semantic_rules/<sem>.py`）：`SemanticRangeHandlerBase` 子类，`name=语义目标名`，三个 hook 按需覆盖（`range_strategy`/`range_ambiguity`/`range_override`），不命中返回 `None` 交回通用。
4. **注册** handler 到 `semantic_rules/registry.py`，目标加入 `rule_sets/<family>.py` 白名单与 `profiles/<family>.py` 的 `semantic_targets`。
5. **补 fixtures**：`fixtures/<family>/param_rows.json`，PASS/FAIL/REVIEW 各 ≥1，`__expected.semantic_target` 必须在白名单且与 `__parameter_contract.semantic_target` 一致。
6. **跑验证**（见 §5），全量绿后提交。

### handler 三个 hook 的职责
| hook | 何时用 | 返回 |
|---|---|---|
| `range_strategy` | 该目标要用**自定义范围判定**（如单边限、复合范围） | 结论 dict；`None`=走通用 |
| `range_ambiguity` | 探针/范围**有歧义**需诊断（如参考振荡器低频探针） | `{"detected":bool,"reason":str}` |
| `range_override` | 已得通用结论需**改写**（如歧义时 PASS→REVIEW） | 改写后的结论 dict |

---

## 3. 可照抄的样板：示波器单边限（逐文件）

示波器证书的频带宽度/上升时间用**单边限**给判据，通用对称 ±limit 引擎无法直接表达——这是典型的"需要专属判定"场景。样板严格按 §2 流程实现：

| 文件 | 样板做了什么 |
|---|---|
| `rule_sets/scope_function_rules.py` | 纯函数 `verify_oscilloscope_one_sided`：识别 ≥/≤、解析双边数值（借指示值单位防量纲错配）、比较出 PASS/FAIL，非单边限→REVIEW |
| `rule_sets/semantic_rules/scope_function.py` | `FrequencyBandwidthRangeHandler`(name=`frequency_bandwidth`) / `RiseTimeRangeHandler`(name=`rise_time`)，各门控自己的目标，共用上面的纯函数；对称限→`None` 回落 |
| `semantic_rules/registry.py` | 把两个 handler 加进 `SEMANTIC_RANGE_HANDLERS` |
| `rule_sets/oscilloscope_function.py` | 白名单加两目标；声明 `comparison_modes={frequency_bandwidth:one_sided_lower, rise_time:one_sided_upper}` |
| `profiles/oscilloscope_function.py` | profile `semantic_targets` 加两目标；更新 `gap` note |
| `tests/fixtures/.../scope_function/param_rows.json` | 频带宽度 150MHz≥100、上升时间 2.33ns≤3.5 两条真实 PASS 样例 |
| `tests/test_scope_function_rules.py` | 纯函数 PASS/FAIL/REVIEW + 派发命中 + 非目标回落 + 对称限回落，共 10 例 |

**零副作用要点**（务必照搬）：handler 用**新语义目标名做门控**。这些目标在现有数据里不会出现，所以接入后对存量用例零影响——全量测试从 444→454（只多了新测试，旧的全过）。

---

## 4. 已知缺口：语义识别层路由（示波器样板的下一步）

判定骨架已就位，但要让真实证书的"频带宽度/上升时间"行**自动归类**到 `frequency_bandwidth`/`rise_time`，还需在**语义识别层**（`knowledge/semantic.py` 的 `infer_param_semantics` / SEMANTIC_CATALOG）建模这两个目标的识别特征（参数名/单位/列头模式）。

- 这一步属**语义/选择组 + 族 owner 协作**（跨 `knowledge/`，不在 5 文件契约内，需核心评审）。
- 在补齐前，handler 可被单测直接驱动（构造 `RangeEvalContext`），但不会在生产流水线自动触发。
- 同理，新族若引入全新语义目标，都要走这一步识别层建模。

---

## 5. 验证铁律（每次改动固定流程）

1. **AST 未定义名检查**（防漏导入）。
2. **合成单测**覆盖每个新函数/分支（不依赖 chromadb，直接构造上下文）。
3. **import 冒烟**：`python -c "import langchain_app.checks.parameter.parameter"`（无循环依赖）。
4. **注册一致性**：`pytest tests/test_family_registration_consistency.py tests/test_family_fixtures.py`。
5. **全量主仓库**（含 local_md + chromadb 的 conda `langchain` 环境）：
   `D:/conda_envs/langchain/python.exe -m pytest tests/ -q` —— 与基线比对，**新增 0 失败**。
6. 提交走 conventional commits；PR 带 test plan。**提交可，push 前先确认。**

---

## 6. 完成定义（Definition of Done，一类仪器交付标准）

- [ ] `profiles/<family>` 列全该类仪器别名（仪器名/规程号/PDF 目录）+ semantic_targets
- [ ] `rule_sets/<family>` builder 给出白名单（+ 需要时 field_probes/comparison_modes/kb_gap_policy/llm_context_hint）
- [ ] 每个声明的 semantic_target 都有判定路径（专属 handler，或显式确认走通用）
- [ ] 若引入新目标：语义识别层已能路由（§4）
- [ ] `fixtures/<family>/` 每个目标 PASS/FAIL/REVIEW 各 ≥1 + 单测
- [ ] 三处注册登记，`test_family_registration_consistency` 通过
- [ ] 主仓库全量测试全绿（新增 0 失败）
- [ ] 在 `DOC_TYPE_TAXONOMY.md` 对应大类更新覆盖状态
