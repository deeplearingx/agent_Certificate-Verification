# 新仪器类别参数核验开发规范

本文规定新增仪器类别、仪器 profile 或参数语义规则时的开发步骤、代码边界、返回契约和验收标准。当前实现以 `profile -> family rule_set -> 可选 semantic range handler -> 通用判定器` 为主链。现有 handler 扩展点只覆盖范围判定；误差和不确定度仍直接走公共 validator。

配套文档：

- `DOC_TYPE_TAXONOMY.md`：已有仪器类别与覆盖状态。
- `DEVELOPMENT_ASSIGNMENT.md`：按仪器类别划分 owner。
- `PROFILE_ARCHITECTURE.md`：参数模块分层与公共层边界。

## 1. 先判断是哪一种新增

不要看到一个新仪器名称就立即创建新 family。

| 场景 | 示例 | 需要修改 |
| --- | --- | --- |
| 已有仪器的新名称 | “数字存储示波器”仍属于示波器 | 给现有 profile 增加 `instrument_aliases`，补匹配测试 |
| 已有 family 下的新仪器种类 | 在 `scope_function` 下增加脉冲发生器 | 新增 profile，复用已有 family builder，按需增加专属规则 |
| 全新仪器 family | 后续新增温度、压力或几何仪器 | 新 profile 文件、新 family builder、按需新增 handler、条件注册和 fixtures |
| 已有仪器的新参数语义 | 示波器增加频带宽度、上升时间 | 增加 semantic target、识别规则、纯判定函数、handler 和测试 |

判断原则：

- 比较轴、单位族和主要判定模型相同，优先复用已有 family。
- 只有通用字段探针和比较模型无法表达时，才新增专属 handler。
- 只有多个 profile 共享一套新的准入目标和策略时，才新增 family。

## 2. 代码所有权边界

仪器类别 owner 默认可以修改：

```text
profiles/<family>.py
rule_sets/<family>.py
rule_sets/<family>_rules.py
rule_sets/semantic_rules/<semantic>.py
tests/fixtures/parameter/<family>/param_rows.json
tests/test_<family>_rules.py
DOC_TYPE_TAXONOMY.md
```

以下是公共层，修改前需要核心评审：

```text
foundation/
parsing/
knowledge/rules.py
knowledge/semantic.py
knowledge/selector.py
judgment/
reporting/
llm_assist/
parameter.py
profiles/registry.py
rule_sets/router.py
rule_sets/semantic_rules/registry.py
```

禁止事项：

- 不在 `parameter.py` 中直接添加某个仪器名称的 `if/elif`。
- 不复制通用 `validator.py` 到仪器目录。
- 不让下层模块反向 import `parameter.py`。
- 不使用 LLM 代替可确定计算的数值规则。
- 不因字段缺失、KB 缺项或解析失败直接返回业务 FAIL。

## 3. 开发前必须准备的数据

至少准备以下材料：

1. 一份真实证书 PDF，以及对应 MD、JSON。
2. 至少一条同规程 KB 记录。
3. 仪器名称、校准依据、PDF 分类名称。
4. 参数表原始行及 `__normalized_fields`、`__parameter_contract`。
5. 该参数的人工判定规则和预期结果。
6. PASS、FAIL、REVIEW 各至少一个样例。

开发记录建议先写成：

```json
{
  "instrument_name": "数字示波器",
  "criterion": "GJB 7691-2012",
  "family": "scope_function",
  "profile_id": "scope_function.oscilloscope",
  "semantic_target": "frequency_bandwidth",
  "certificate_value": "150 MHz",
  "kb_requirement": "≥100 MHz",
  "expected_status": "PASS",
  "rule": "指示值不得低于频带宽度下限"
}
```

## 4. 标准开发流程

### 步骤 1：确认 profile 路由

在 `profiles/<family>.py` 声明匹配依据：

```python
InstrumentProfile(
    profile_id="scope_function.oscilloscope",
    display_name="示波器",
    family="scope_function",
    instrument_aliases=("示波器", "数字存储示波器", "oscilloscope"),
    pdf_category_aliases=("示波器",),
    semantic_targets=("frequency_accuracy", "frequency_bandwidth", "rise_time"),
    priority=60,
)
```

要求：

- `profile_id` 全局唯一且稳定。
- alias 必须来自真实证书，不写过宽的通用词。
- 仪器类别以 `instrument_aliases` 为主；`criterion_aliases` 只能作为辅助识别条件。
- 只有某依据能唯一指向该 profile，且已有真实证书和测试证明时，才允许配置 `criterion_aliases`。
- 同一依据可能覆盖多个仪器种类时，禁止用该依据编号单独路由。当前 matcher 对多 profile 命中会按 `priority` 取第一个，并不会自动进入 REVIEW；在冲突仲裁实现前，必须避免这种 alias，并用测试锁定唯一结果。
- `priority` 越小优先级越高；可能多 profile 命中时必须补测试。
- `semantic_targets` 只列该仪器允许执行的目标。

### 步骤 2：确认 semantic target 能被识别

如果目标已经存在，只需复用。

如果是全新目标，需要核心评审并补充：

- `knowledge/rules.py::SEMANTIC_CATALOG`：任务意图、单位族、必需字段、参数别名和 KB 别名。
- `foundation/contracts.py`：必要时增加证书行结构识别。
- `knowledge/semantic.py`：必要时增加证书行和 KB 能力项推断。
- 解析 fixture：确认 `__parameter_contract.semantic_target` 正确。

最低定义内容：

```python
"frequency_bandwidth": {
    "task_intent": "range_check",
    "primary_quantity": "frequency",
    "unit_family": "frequency",
    "condition_axis": "frequency_band",
    "allowed_units": {"frequency"},
    "required_fields": ("measure_value",),
    "column_requirements": (("measure_value",),),
    "section_aliases": ("frequency bandwidth", "频带宽度", "带宽"),
    "kb_measured_aliases": ("frequency bandwidth", "频带宽度"),
}
```

只把 target 加入白名单但不补识别规则，单测可以直接构造上下文通过，但真实证书不会自动路由到该规则。

### 步骤 3：配置 family rule_set

在 `rule_sets/<family>.py` 中声明准入目标和策略：

```python
OSCILLOSCOPE_FUNCTION_COMPARISON_MODES = {
    "frequency_bandwidth": "one_sided_lower",
    "rise_time": "one_sided_upper",
}

def build_oscilloscope_function_rule_set(profile):
    return InstrumentRuleSet(
        rule_set_id=f"rule_set.{profile.profile_id}",
        display_name=f"示波/函数仪器核验流程 / {profile.display_name}",
        family="scope_function",
        profile_ids=(profile.profile_id,),
        semantic_targets=unique_ordered(profile.semantic_targets),
        comparison_modes=OSCILLOSCOPE_FUNCTION_COMPARISON_MODES,
        kb_gap_policy="review",
        owner_hint="scope_function",
    )
```

字段含义：

- `semantic_targets`：允许执行的语义白名单。
- `field_probes`：声明不同 subtype 计划使用的证书字段探针。
- `comparison_modes`：声明 subtype 或目标计划使用的比较模型。
- `kb_gap_policy`：声明同依据下无能力项时计划采用 `review/error/fail`。
- `llm_context_hint`：声明仪器专属 LLM 上下文，不得代替确定性规则。

重要：当前四个字段已进入 `ParameterRuleContext` 和报告 trace，但公共流水线尚未自动消费它们。仅在 builder 中填写字段不会改变判定行为；必须由专属 handler 显式读取 `ctx.rule_context`，或由核心层另行接入并补回归测试。

### 步骤 4：编写纯判定函数

纯函数放在 `rule_sets/<family>_rules.py`，不访问文件、数据库、LLM 或 Graph state。

示波器频带宽度示例：

```python
def verify_oscilloscope_one_sided(measure_text: str, spec_text: str) -> dict:
    mode = one_sided_mode(spec_text)
    if not mode:
        return {
            "status": "REVIEW",
            "reason": "非单边限规格，交回通用判定",
            "calc_type": "range",
        }

    measured, _ = parse_value_with_unit(measure_text)
    bound_text = _strip_bound_operator(spec_text)
    bound = _parse_bound_with_measure_unit(bound_text, measure_text)
    if measured is None or bound is None:
        return {
            "status": "REVIEW",
            "reason": "单边限或指示值无法解析，需人工复核",
            "calc_type": "range",
        }

    passed = measured >= bound if mode == "lower" else measured <= bound
    return {
        "status": "PASS" if passed else "FAIL",
        "reason": f"指示值={measure_text}; 要求={spec_text}",
        "calc_type": "range",
    }
```

返回契约固定为：

```json
{
  "status": "PASS/FAIL/REVIEW/ERROR",
  "reason": "必须包含证书值、依据值和比较规则",
  "calc_type": "range/error/uncertainty/result_flag"
}
```

状态规则：

- `PASS`：证书值可解析，依据明确，且满足规则。
- `FAIL`：证书值和依据值都明确，且确定违反规则。
- `REVIEW`：字段缺失、表达歧义、KB 缺项或不能可靠比较。
- `ERROR`：代码、配置、数据库或不可恢复解析异常。

### 步骤 5：编写 semantic handler

handler 负责门控和接入，不重复实现计算：

```python
class FrequencyBandwidthRangeHandler(SemanticRangeHandlerBase):
    name = "frequency_bandwidth"

    def range_strategy(self, ctx: RangeEvalContext):
        target = str(getattr(ctx.selected_kb, "capability_target", "") or "")
        if target != self.name:
            return None

        result = verify_oscilloscope_one_sided(ctx.measure_val, ctx.kb_range)
        if result["status"] == "REVIEW" and "非单边限" in result["reason"]:
            return None
        return result
```

三个 hook 的使用规则：

- `range_strategy()`：完全替换通用范围判定；不命中必须返回 `None`。
- `range_ambiguity()`：发现探针来源不可靠时返回歧义说明。
- `range_override()`：只在通用结果生成后做有限改写，例如 PASS 降级 REVIEW。

### 步骤 6：完成注册

注册是条件式的，不是每次固定修改三处：

| 变更 | 必须修改的注册位置 |
| --- | --- |
| 现有 profile 增加 alias/target | 无额外注册；直接修改该 profile 所在 tuple |
| 现有 family 新增 profile，且仍放在原 family 文件 | 无额外注册；该文件的 profile tuple 已被 registry 展开 |
| 新增 profile 文件或全新 family | `profiles/registry.py` 导入并展开新 profile tuple |
| 全新 family | `rule_sets/router.py::_FAMILY_BUILDERS` 注册 builder |
| 新增专属 range handler | `rule_sets/semantic_rules/registry.py::SEMANTIC_RANGE_HANDLERS` 注册 handler |

没有专属 handler、明确回落通用 validator 的新 family，不应为了“凑三处”向 handler registry 添加空 handler。

### 步骤 7：补 fixture

在 `tests/fixtures/parameter/<family>/param_rows.json` 增加真实结构：

```json
{
  "__expected": {
    "intent": "pass",
    "semantic_target": "frequency_bandwidth"
  },
  "项目名称": "频带宽度(Frequency Bandwidth)",
  "数据明细": {
    "指示值 (Indicated)": "150 MHz",
    "允许范围 (Limit)": "≥100"
  },
  "__normalized_fields": {
    "measure_value": "150 MHz",
    "limit_value": "≥100"
  },
  "__parameter_contract": {
    "semantic_target": "frequency_bandwidth",
    "unit_family": "frequency",
    "measure_value": "150 MHz",
    "limit_value": "≥100"
  }
}
```

每个新增目标至少准备：

- PASS：明确满足。
- FAIL：明确不满足。
- REVIEW：字段缺失、非预期表达或无法比较。

这是合并标准。`scope_function/param_rows.json` 已为 `frequency_bandwidth/rise_time` 分别提供 PASS/FAIL/REVIEW fixture，并由 `tests/test_scope_function_rules.py` 实际执行。

### 步骤 8：补测试

测试分四层：

```text
纯函数测试
-> handler 派发测试
-> profile / family 注册测试
-> 真实 fixture / 主流程回归测试
```

最低测试清单：

```python
def test_bandwidth_lower_bound_pass(): ...
def test_bandwidth_lower_bound_fail(): ...
def test_unparseable_returns_review(): ...
def test_non_target_falls_back_to_generic(): ...
def test_profile_matches_real_instrument_name(): ...
```

## 5. 示例完整链路：数字示波器频带宽度

输入：

```text
仪器名称：数字示波器
依据：GJB 7691-2012
参数：频带宽度
指示值：150 MHz
允许范围：≥100 MHz
```

执行链：

```text
instrument_alias="示波器"
-> profile=scope_function.oscilloscope
-> family=scope_function
-> semantic_target=frequency_bandwidth
-> comparison_mode=one_sided_lower
-> FrequencyBandwidthRangeHandler
-> verify_oscilloscope_one_sided(150 MHz, ≥100 MHz)
-> PASS
```

失败样例：`80 MHz < 100 MHz -> FAIL`。

复核样例：指示值缺失或限值无法解析 `-> REVIEW`。

当前仓库已经具备 profile、rule_set、语义目录、合同推断、纯函数、handler、三态 fixture 和单测，`frequency_bandwidth/rise_time` 已形成可自动路由的完整链路。

## 6. 验证命令

```powershell
conda run -n langchain python -m pytest tests/test_scope_function_rules.py -q
conda run -n langchain python -m pytest tests/test_family_registration_consistency.py tests/test_family_fixtures.py -q
conda run -n langchain python -c "import langchain_app.checks.parameter.parameter"
conda run -n langchain python -m pytest tests -q
```

合并标准：

- 新增测试全部通过。
- 存量测试新增 0 失败。
- import 冒烟无循环依赖。
- 注册一致性测试通过。
- 报告中能看到 profile、family、semantic target 和判定理由。

## 7. 完成定义

- [ ] 真实证书、JSON、KB 条目和人工规则已准备。
- [ ] 仪器名称能稳定匹配 profile。
- [ ] profile 和 rule_set 白名单一致。
- [ ] 新 semantic target 能被真实解析链自动识别。
- [ ] 专属计算在纯函数中，handler 只负责门控和接入。
- [ ] PASS、FAIL、REVIEW fixtures 齐全。
- [ ] 按变更类型完成所有必要注册，没有悬空 profile、builder 或 handler。
- [ ] 通用规则回落路径已测试。
- [ ] 全量测试新增 0 失败。
- [ ] `DOC_TYPE_TAXONOMY.md` 已更新覆盖状态。
