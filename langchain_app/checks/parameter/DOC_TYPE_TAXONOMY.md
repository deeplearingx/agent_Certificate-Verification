# 待核验文档种类分类表（DOC TYPE TAXONOMY）

> 本表是「按仪器种类分工」的总索引：以 `pdf/` 目录的真实分类为事实依据，
> 把**文档种类 ↔ 识别 profile ↔ 准入 family ↔ 规则判定深度 ↔ owner**串成一张表。
> 数据目前只覆盖一部分种类，后续会增加——**每新增一类，更新本表一行即可**。
>
> 关联文档：分层架构与扩展契约见 [PROFILE_ARCHITECTURE.md](./PROFILE_ARCHITECTURE.md) §6；新仪器开发步骤和示例见 [INSTRUMENT_RULE_DEVELOPMENT_GUIDE.md](./INSTRUMENT_RULE_DEVELOPMENT_GUIDE.md)。

## 0. 三级分类体系

```
待核验文档
├─ 大类 = family（准入规则包，rule_sets/<family>.py）
│   └─ 仪器种类组 = profile（识别，profiles/<family>.py）
│        └─ 具体证书种类 = pdf/ 子目录（数据单元）
```

判定深度三档：
- **专属判定**：有 `rule_sets/semantic_rules/<sem>.py` handler（覆盖该语义目标的范围歧义/策略/override）。
- **通用**：走 `judgment/validator.py` 的通用 range/error/uncertainty 引擎。
- **字段层**：只有参数名/取值识别（如 `power_rules.py`），判定仍回落通用。

---

## 1. 大类一：时间频率（family=`time_frequency`）— 当前数据主体

| profile（仪器种类组） | pdf 子目录（具体证书种类） | 数据量 | 语义目标 | 判定深度 |
|---|---|---|---|---|
| `time_frequency.counter` | 通用计数器 · 微波频率计数器 · 频率计 | ~9 | frequency / period / count / input_sensitivity | frequency 通用；**input_sensitivity 专属 ✅** |
| `time_frequency.time_interval` | 时间间隔测量仪 · 时间间隔发生器 · 脉冲计数器 · 脉冲分配放大器 · 时间检定仪 | ~13 | period / period_range / count / input_sensitivity | period/count 通用；input_sensitivity ✅ |
| `time_frequency.stopwatch_timer` | 秒表 · 时间继电器计时器 · JJG488 瞬时日差测量仪 | ~9 | period / period_range / reference_oscillator | period 通用；**reference_oscillator 专属 ✅** |
| `time_frequency.frequency_standard` | 石英晶体振荡器 · 石英晶体频率标准 · 铷原子频率标准 · 频标比对器 | ~12 | reference_oscillator / frequency / frequency_range | **reference_oscillator 专属 ✅**（时基/频率） |
| `time_frequency.gnss` | GNSS 信号模拟器 · GNSS 信号转发器 · GNSS 导航信号采集回放仪 | ~8 | frequency / power / phase_noise / modulation / spectral / dynamic / cnr / position / reference_oscillator | 白名单隔离 ✅；大部分仍走通用判定，专属规则是主要空档 |

## 2. 大类二：示波器/函数（family=`scope_function`）— 少量数据

| profile | pdf 子目录 | 数据量 | 语义目标 | 判定深度 |
|---|---|---|---|---|
| `scope_function.oscilloscope` | 示波器 | 2 | frequency / period / dynamic_range / frequency_bandwidth / rise_time | bandwidth/rise_time 专属单边限 ✅；其余待扩展 |
| `scope_function.function_generator` | 函数 | 2 | frequency / period / power | 仅启用自身白名单；当前走通用判定 |

## 3. 大类三：射频微波（family=`rf_microwave`）— profile 已建，暂无数据

| profile | pdf 子目录 | 数据量 | 语义目标 | 判定深度 |
|---|---|---|---|---|
| `rf_microwave.signal_source` | （信号源/信号发生器/矢量信号/频谱/网络分析） | **0（待后续）** | frequency / power / vswr / impedance | power 仅字段层；vswr/impedance 全通用 ← 空档 |

## 4. 兜底：generic（family=`generic`）

未匹配上任何 profile 的文档回落 `generic.default`，启用通用语义目标白名单，全部走通用判定；示波器专属 `frequency_bandwidth/rise_time` 不在 generic 白名单中。

---

## 5. 按仪器种类的分工与空档（owner 索引）

| owner | 负责大类 | 已就绪 | 待补空档（本期目标） |
|---|---|---|---|
| **时间频率 owner** | time_frequency | counter / time_interval / stopwatch_timer / frequency_standard 识别+判定齐全 | **GNSS 专属判定**（信号模拟/转发/采集回放的功率/频率/时延等）+ period/count fixtures 固化 |
| **示波器/函数 owner** | scope_function | bandwidth/rise_time 识别、单边限判定、三态 fixtures 已就绪 | 幅度、直流偏置、输入阻抗、触发灵敏度专属规则 |
| **射频微波 owner** | rf_microwave | profile 白名单 | 等数据到位后建 `semantic_rules/{power,vswr,impedance}.py` + fixtures |
| **核心/集成组** | generic + 公共层 | 通用 range/error/U 引擎、param_types、reporting、router/registry | 维护跨族契约，评审条件注册一致性 |

---

## 6. 新增文档种类的标准流程

`pdf/` 下出现一个新目录（= 新证书种类）时：

1. **识别**：在对应 `profiles/<family>.py` 给已有 profile 加 `pdf_category_aliases` / `instrument_aliases`；若是全新仪器组则新建 `InstrumentProfile`（或新建 family）。
2. **准入**：如建新 family，在 `rule_sets/<family>.py` 写 builder（白名单 + field_probes + comparison_modes + kb_gap_policy + llm_context_hint）。
3. **判定**：需要专属逻辑时加 `rule_sets/<family>_rules.py` + `rule_sets/semantic_rules/<sem>.py`；否则显式确认走通用。
4. **测试**：补 `tests/fixtures/parameter/<family>/`，PASS/FAIL/REVIEW 各 ≥1。
5. **条件注册**：新 profile 文件注册到 `PROFILE_REGISTRY`；新 family 注册到 `_FAMILY_BUILDERS`；新增专属 range handler 才注册到 `SEMANTIC_RANGE_HANDLERS`。
6. **守护**：`tests/test_family_registration_consistency.py` 校验 profile-family-builder 和 handler 名称一致性；主仓库全量测试须全绿。
7. **更新本表**：在对应大类加一行（pdf 子目录 / 数据量 / 语义目标 / 判定深度）。

---

## 7. 一句话现状

- **识别层**：`pdf/` 当前出现的所有种类均已被 8 个 profile / 3 大类覆盖。
- **判定层**：`reference_oscillator`、`input_sensitivity`、示波器 `frequency_bandwidth/rise_time` 已有专属判定；GNSS、函数发生器、射频微波的大部分目标仍走通用引擎，是后续按种类分工的主战场。
- **数据层**：时间频率最全（~50 份），示波器/函数少量，射频微波待补。
