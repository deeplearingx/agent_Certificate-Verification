# LangChain 主线模块代码地图

本文说明当前 `langchain_app/` LangGraph 主线中，各部分代码在哪里、核心入口是什么、上下游如何连接。它面向新成员查代码和小组分工，不替代具体业务需求文档。

适用范围：

- 生产主线：`langchain_app/`、根目录运行入口、`api/`
- 离线知识库构建：`scripts_by_part/03_vector_db_builders/`
- 不作为新开发入口：`scripts_by_part/*_legacy/`、`tests/legacy/`、`无关/`

## 1. 一张图看完整调用链

```text
Streamlit / FastAPI / CLI
        |
        v
core/pipeline.py::run_verification
        |
        v
graph/verification_graph.py::build_verification_graph
        |
        v
parse_pdf -> parse_json -> integrity_check -> environment_check
          -> location_check -> cycle_check -> parameter_check
          -> assemble_report
        |
        +-- PDF解析：services/parsing.py + pdf_md.py
        +-- JSON结构化：services/md_parser_pipeline.py
        +-- RAG读取：core/vector_db.py + retrieval/*.py
        +-- 基础核验：checks/{integrity,environment,location,cycle}.py
        +-- 参数核验：checks/parameter/
        +-- 报告输出：core/report_generator.py + graph/nodes/assemble_report.py
```

主流程输入是 PDF 路径，最终输出是 Markdown 报告字符串。中间产物默认写入 `local_md/`、`local_json/` 和 `final_reports/`。

## 2. 启动、接口与总编排

| 层 | 代码 | 核心入口 | 作用 |
| --- | --- | --- | --- |
| Web 前端 | `app.py` | `main()`、`submit_task()` | Streamlit 调用 FastAPI，轮询任务状态和报告 |
| API | `api/app.py` | `_run_verification_task()`、任务相关路由 | 保存上传文件、创建后台任务、调用主流程 |
| 直接 UI | `langchain_app/app.py` | `main()` | 不经过 API 的 Streamlit 运行方式 |
| CLI | `main_pipeline.py` | `main()` | 单 PDF 命令行核验 |
| 启动辅助 | `run_langchain_app.py` | `run_quick_test()`、`run_app()` | 环境检查、快速测试、启动入口 |
| 主桥接层 | `langchain_app/core/pipeline.py` | `run_verification()` | 创建配置、LLM、共享状态并执行 LangGraph |
| Graph 定义 | `langchain_app/graph/verification_graph.py` | `build_verification_graph()`、`run_verification_graph()` | 注册节点、条件路由、编译和执行 Graph |
| Graph 状态 | `langchain_app/graph/state.py` | `VerificationState`、`create_initial_state()` | 保存文件路径、运行资源、各核验结果、日志和报告段落 |
| 路由 | `langchain_app/graph/routers.py` | `after_*()`、`check_should_stop()` | 决定继续下一节点或提前组装报告 |

最核心的阅读顺序：

1. `core/pipeline.py::run_verification()`
2. `graph/verification_graph.py::build_verification_graph()`
3. `graph/state.py::VerificationState`
4. `graph/nodes/*.py`

Graph 节点是薄封装。业务逻辑应写在 `services/`、`retrieval/` 或 `checks/`，不要堆进节点文件。

## 3. PDF 解析模块

### 3.1 模块边界

```text
PDF
 -> services/parsing.py::pdf_to_md_first_step
 -> pdf_md.py::parse_doc_md_only
 -> Markdown
 -> services/parsing.py::parse_md_to_json
 -> services/md_parser_pipeline.py::parse_md_to_json
 -> 结构化 JSON
 -> services/field_normalizer.py
```

### 3.2 代码清单

| 代码 | 核心函数/类 | 职责 |
| --- | --- | --- |
| `langchain_app/graph/nodes/parse_pdf.py` | `parse_pdf_node()` | Graph 的 PDF 解析节点；处理缓存、停止标记和状态写回 |
| `langchain_app/services/parsing.py` | `pdf_to_md_first_step()` | PDF→MD 主服务；调用 MinerU、处理 OOM/页文件错误、按页重试和缓存 |
| `pdf_md.py` | `parse_doc_md_only()`、`do_parse_md_only()` | MinerU 兼容调用层，真正触发 PDF 内容解析 |
| `langchain_app/graph/nodes/parse_json.py` | `parse_json_node()` | Graph 的 MD→JSON 节点；处理缓存和非 CNAS 提前结束 |
| `langchain_app/services/parsing.py` | `json_cache_needs_refresh()`、`parse_md_to_json()` | 判断 JSON 是否过期，并转入结构化解析器 |
| `langchain_app/services/md_parser_pipeline.py` | `parse_md_to_json()` | 当前 MD→JSON 核心；提取证书头、切分参数块、解析表格、生成参数合同 |
| `langchain_app/services/md_parser_pipeline.py` | `_build_normalized_fields()`、表格与字段辅助函数 | 把不同表头映射到标准字段 |
| `langchain_app/services/generic_md_parser_template.py` | `parse_markdown_document()`、各 `RowShapeStrategy` | 通用表格解析模板和策略示例 |
| `langchain_app/services/field_normalizer.py` | `load_and_normalize_certificate_json()` | 给完整性、环境、地点、周期模块提供统一证书字段 |
| `md_parser_no_llm.py` | 动态兼容导出 | 旧调用方兼容入口；新逻辑应改 `services/md_parser_pipeline.py` |

### 3.3 PDF 解析输出契约

解析组至少交付：

```text
local_md/<证书名>.md
local_json/<证书名>.json
```

JSON 中需要稳定提供：

- 证书基础字段：证书编号、仪器名称、型号规格、委托单位、校准依据、地点、日期、温湿度、建议周期、CNAS 标识。
- 参数行原始信息：项目名称、数据明细。
- `__normalized_fields`：`measure_value`、`reference_value`、`error_value`、`limit_value`、`cert_u` 等标准字段。
- `__parameter_contract`：`semantic_target`、`semantic_subtype`、`unit_family`、条件轴和比较字段。
- `__parser_meta`：表头绑定、section rule、解析来源、置信度和修复痕迹。

解析规则的核心验收不是“生成了 JSON”，而是这些合同字段能被参数核验稳定消费。

### 3.4 PDF 解析测试

重点测试文件：

- `tests/test_parsing_mineru_offload.py`
- `tests/test_parsing_parse_md_to_json_errors.py`
- `tests/test_md_parser_*.py`
- `tests/test_pipeline_json_cache.py`
- `tests/test_parse_json_node_llm_fallback.py`

## 4. RAG 与向量知识库模块

RAG 要分成三层看：离线建库、在线检索基础设施、业务消费。三层不能互相反向依赖。

### 4.1 离线建库

当前离线建库代码集中在 `scripts_by_part/03_vector_db_builders/`：

| 建库脚本 | 目标目录 | Collection | 主要消费者 |
| --- | --- | --- | --- |
| `CNSA数据库搭建.py` | `vector_db/cnas_calibration` | `calibration_data` | 参数核验、地点星号/依据核验 |
| `旧cnsa数据库搭建.py` | 旧 CNAS 库 | `calibration_data` | 兼容和迁移参考，不建议继续扩展 |
| `温度向量数据库搭建.py` | `vector_db/temperature` | `temperature_data` | 环境条件核验 |
| `通用周期向量数据库搭建.py` | `vector_db/general_cycle` | `general_cycle_data` | 通用周期核验 |
| `华为周期向量数据库搭建.py` | `vector_db/huawei_cycle` | `huawei_cycle_data` | 华为周期核验 |
| `校准地点向量数据库搭建.py` | `vector_db/address` | `calibration_address` | 地点核验 |

建库脚本一般遵循：

```text
读取 TXT/Excel
 -> 清洗和标准化记录
 -> 生成 TextNode/文档与 metadata
 -> 计算 embedding
 -> Chroma PersistentClient
 -> get_or_create_collection/upsert
```

其中 CNAS 建库最核心的函数是 `parse_calibration_txt()`、`create_nodes()`、`init_vector_store()`；其他脚本也采用“解析记录→创建节点→持久化索引”的结构。

当前状态：这些脚本可用于重建本地库，但仍属于独立离线脚本，生产主线不会 import 它们。后续若产品化建库，应迁入 `langchain_app/services/` 并增加配置契约、幂等更新和测试。

### 4.2 在线检索基础设施

| 代码 | 核心入口 | 职责 |
| --- | --- | --- |
| `langchain_app/core/vector_db.py` | `VectorDatabase` | Chroma 持久库统一访问；优先向量检索，embedding 不可用时词法回退 |
| `langchain_app/core/vector_db.py` | `similarity_search()`、`similarity_search_with_score()` | 返回 LangChain `Document`，在 metadata 中保留 distance |
| `langchain_app/core/embedding_loader.py` | `load_sentence_transformer()` | 本地 embedding 加载、设备选择和 CUDA OOM 回退 |
| `langchain_app/retrieval/types.py` | `RetrievalResponse`、`RetrievalHit`、`DiagnosticCode` | 统一检索返回契约及 DB 缺失、无同依据、低相似度等诊断码 |
| `langchain_app/retrieval/cnas.py` | `CnasRetrievalService` | 通用 CNAS `Document` 检索服务 |
| `langchain_app/retrieval/temperature.py` | `TemperatureRetrievalService` | 温度要求库检索 |
| `langchain_app/retrieval/cycle.py` | `CycleRetrievalService` | 通用/华为周期库检索及 collection 名兼容回退 |
| `langchain_app/retrieval/address.py` | `AddressRetrievalService` | 校准地点库检索 |
| `langchain_app/checks/parameter/knowledge/retrieval.py` | `search_calibration_data()` | 参数核验专用 CNAS 数据加载、同依据收敛和字典字段适配 |
| 同上 | `search_calibration_response()` | 在旧字典检索外包装 `RetrievalResponse` 和诊断码 |

### 4.3 当前在线返回契约

基础检索服务目前主要返回：

```python
Document(
    page_content="可读知识条目",
    metadata={
        "distance": 0.12,
        # 各知识库自己的结构字段
    },
)
```

目标统一契约是：

```python
RetrievalResponse(
    query="...",
    hits=[RetrievalHit(page_content="...", metadata={...})],
    diagnostic=Diagnostic(code=DiagnosticCode.OK, message=""),
    db_dir="...",
    collection="...",
    topk=5,
)
```

重要现状：

- 环境、周期、地点仍直接消费 `List[Document]`。
- 环境、周期、地点等通用检索通过 `VectorDatabase` 优先执行向量查询，失败时回退词法匹配。
- 参数主流程 `parameter.py::check_parameters()` 仍调用字典形态的 `search_calibration_data()`；这条专用路径当前读取 Chroma 原始记录，再按规程号和词法分数收敛候选，并不是直接调用 `VectorDatabase.similarity_search()`。
- `RetrievalResponse` 与 `search_calibration_response()` 已存在，但尚未覆盖全部生产调用点。

因此 RAG 后续最重要的整理任务，是逐步让业务模块统一读取 `RetrievalResponse`，并根据 `diagnostic.code` 区分“库不存在”“collection 不存在”“无同依据”“低相似度”，不能只根据空列表判断。

### 4.4 RAG 业务消费点

| 业务 | 消费代码 | 检索内容 |
| --- | --- | --- |
| 环境 | `checks/environment.py::check_environment()` | 按校准依据检索广州实验室温湿度要求 |
| 地点 | `checks/location.py::search_instruments_by_basis_code()` | 从 CNAS 库确认依据对应仪器及星号规则 |
| 地点 | `checks/location.py::search_address_in_db()` | 地址相似度、包含关系和距离阈值 |
| 周期 | `checks/cycle.py::check_cycle_reasonableness()` | 华为库优先，再查通用库，最后默认周期兜底 |
| 参数 | `checks/parameter/parameter.py::check_parameters()` | 按依据取能力项，再做语义选择和数值核验 |

### 4.5 RAG 测试

- `tests/test_vector_db_search_strategy.py`
- `tests/test_parameter_retrieval.py`
- `tests/test_kb_adapter.py`
- `tests/test_environment_check.py`
- `tests/test_cycle_utils.py`
- `tests/test_parameter_selector_stability.py`

## 5. 基础核验模块

基础核验模块统一接收 JSON 路径、`AppConfig`、停止事件、共享 embedding/LLM，返回 Markdown 报告字符串。

| 模块 | Graph 节点 | 业务入口 | 核心逻辑 |
| --- | --- | --- | --- |
| 完整性 | `graph/nodes/integrity_check.py` | `checks/integrity.py::check_certificate_integrity()` | 必填字段、CNAS 状态、基础一致性；非 CNAS 可提前结束 |
| 环境 | `graph/nodes/environment_check.py` | `checks/environment.py::check_environment()` | 读取温湿度、检索要求、过滤广州实验室条目、生成核验结论 |
| 地点 | `graph/nodes/location_check.py` | `checks/location.py::check_location()` | 依据星号、具体地点判断、地址库相似度和 LLM 辅助 |
| 周期 | `graph/nodes/cycle_check.py` | `checks/cycle.py::check_cycle_reasonableness()` | 日期顺序、内外页环境一致性、华为/通用周期库及默认周期 |

`*_wrapper()` 是兼容直接调用的旧接口；Graph 新代码应调用各模块主业务入口。

## 6. 参数与不确定度核验模块

参数核验已经拆成独立包，详细规则见 `checks/parameter/PROFILE_ARCHITECTURE.md` 和 `INSTRUMENT_RULE_DEVELOPMENT_GUIDE.md`。

### 6.1 主执行链

```text
parameter.py::check_parameters
 -> parsing/                 读取证书参数和值/单位
 -> foundation/contracts.py 参数合同化
 -> profiles/ + rule_sets/  识别仪器并限制规则白名单
 -> knowledge/retrieval.py  获取 CNAS 能力项
 -> knowledge/semantic.py   证书行与 KB 能力语义化
 -> knowledge/selector.py   同依据、单位、条件轴、subtype 候选选择
 -> judgment/validator.py   范围、误差、不确定度比较
 -> judgment/evaluation.py  汇总 PASS/FAIL/REVIEW/ERROR
 -> reporting/              批次、表格、依据级和总报告
```

### 6.2 代码分层

| 目录/文件 | 核心代码 | 作用 |
| --- | --- | --- |
| `parameter.py` | `check_parameters()` | 参数总入口、按依据循环、批处理、仪器规则上下文和最终报告 |
| `parsing/param_fields.py` | 参数字段提取 | 从 JSON 参数行读取标准值、示值、误差、U 等 |
| `parsing/parser_core.py` | 值/单位/区间解析 | 通用数值解析底座 |
| `parsing/parser_domain.py` | 领域解析 | 频率、时间、功率等特殊表达处理 |
| `foundation/contracts.py` | `build_parameter_contract()` | 生成 semantic target、subtype、单位族、条件轴和探针字段 |
| `foundation/param_types.py` | 参数类型结构 | 参数行、KB 能力、审计结果的数据结构 |
| `profiles/registry.py` | `match_profiles()` | 按仪器名、PDF 分类、规程号选择 profile |
| `rule_sets/router.py` | `resolve_parameter_rule_context()` | 根据 profile 构造当前仪器规则白名单 |
| `knowledge/rules.py` | `SEMANTIC_CATALOG` | 参数语义、别名、单位族和必需字段目录 |
| `knowledge/semantic.py` | `infer_param_semantics()` 等 | 证书参数与 KB 能力语义化 |
| `knowledge/selector.py` | `select_kb_candidates()` 等 | 候选兼容性、排序和选择审计 |
| `judgment/validator.py` | `verify_range_logic()`、`verify_error_logic()`、`verify_uncertainty_logic()` | 三类通用确定性比较器 |
| `judgment/evaluation.py` | `_evaluate_selected_kb_results()` | 执行并汇总比较结果 |
| `rule_sets/*_rules.py` | 仪器专属纯函数 | 参考振荡器、输入灵敏度、示波器、函数发生器等特殊规则 |
| `rule_sets/semantic_rules/` | handler registry | 把专属范围规则接入公共流水线 |
| `llm_assist/` | planner、auditor、trigger policy | 只处理确定性规则无法解决的语义候选问题 |
| `reporting/` | batch、reporter、report_render | 参数批次执行、表格和报告渲染 |

参数模块分工应按仪器族修改 `profiles/`、`rule_sets/`、fixture 和测试；公共合同、selector、validator 属于核心集成边界。

## 7. 报告生成模块

| 代码 | 核心入口 | 作用 |
| --- | --- | --- |
| `langchain_app/core/report_generator.py` | `VerificationReport`、`build_verification_report_header()` | 统一报告头、章节和 Markdown 渲染 |
| `langchain_app/graph/nodes/assemble_report.py` | `assemble_report_node()` | 按 Graph state 中的 `report_sections` 拼最终报告 |
| `langchain_app/core/pipeline.py` | `_build_fallback_report()` | 主组装失败时，从各模块结果和 errors 生成保底报告 |
| `checks/parameter/reporting/` | 参数报告函数 | 参数级表格、依据级明细和总览 |

各核验模块应返回自包含 Markdown 章节，不应直接写最终报告文件。文件保存由 API/UI/运行入口统一负责。

## 8. 配置、模型与运行资源

| 代码 | 核心入口 | 作用 |
| --- | --- | --- |
| `langchain_app/utils/config.py` | `AppConfig`、`get_app_config()`、`coerce_app_config()` | 环境变量、模型参数、数据库和输出目录 |
| `langchain_app/core/llm_client.py` | `LLMClient`、`create_llm_client()` | DeepSeek/OpenAI 兼容模型、结构化输出和异常诊断 |
| `langchain_app/core/embedding_loader.py` | `load_sentence_transformer()` | embedding 模型加载与设备回退 |
| `langchain_app/utils/runtime_cache.py` | Windows 缓存函数 | 模型、MinerU、临时目录缓存重定位 |

共享 LLM 和 embedding 由 `run_verification()` 放入 `VerificationState`，Graph 节点向业务模块传递，避免每个节点重复初始化。

辅助但非当前 Graph 主链核心：

- `langchain_app/agents/verification_agent.py`：Agent 封装和实验能力。
- `langchain_app/tools/example_tools.py`：LangChain 工具示例。
- 新业务默认接入现有 Graph 节点和 `checks/`，不要因为存在 Agent/Tool 示例就另建一套并行流程。

## 9. 哪些代码不是当前主线

| 目录 | 定位 | 开发要求 |
| --- | --- | --- |
| `scripts_by_part/02_parsing_legacy/` | 旧 PDF 实验脚本 | 只参考，不修补生产功能 |
| `scripts_by_part/03_rag_kb_legacy/` | 旧检索实验 | 只参考，不作为在线检索入口 |
| `scripts_by_part/04_verification_legacy/` | 旧核验脚本 | 规则需迁入 `langchain_app/checks/` 后再使用 |
| `tests/legacy/` | 旧版兼容测试 | 默认测试集不执行 |
| `无关/`、`backups/` | 归档和备份 | 不纳入主线开发 |

唯一例外是 `scripts_by_part/03_vector_db_builders/`：它不是在线主线，但目前仍承担离线建库职责。

## 10. 新成员推荐阅读顺序

### PDF 解析开发

1. `graph/nodes/parse_pdf.py`
2. `services/parsing.py`
3. `pdf_md.py`
4. `graph/nodes/parse_json.py`
5. `services/md_parser_pipeline.py`
6. `services/field_normalizer.py`

### RAG 开发

1. `scripts_by_part/03_vector_db_builders/README.md`
2. 对应建库脚本
3. `core/vector_db.py`
4. `retrieval/types.py`
5. `retrieval/<业务>.py`
6. 对应 `checks/<业务>.py`
7. 参数 RAG 额外阅读 `checks/parameter/knowledge/retrieval.py`

### 核验规则开发

1. 对应 `graph/nodes/<模块>.py`
2. 对应 `checks/<模块>.py`
3. 相关 `retrieval/` 服务
4. 对应测试

### 参数仪器规则开发

1. `checks/parameter/INSTRUMENT_RULE_DEVELOPMENT_GUIDE.md`
2. `checks/parameter/profiles/`
3. `checks/parameter/rule_sets/`
4. `checks/parameter/knowledge/`
5. `checks/parameter/judgment/`
6. `tests/fixtures/parameter/` 和参数测试

## 11. 模块间禁止事项

- PDF 解析层不直接查询向量库或给出 PASS/FAIL。
- RAG 层不解释业务是否合格，只返回候选、分数和诊断。
- 核验层不自行解析 PDF，也不直接修改 Chroma 数据。
- Graph 节点不复制业务规则，只负责状态和流程。
- 离线建库脚本不被生产主线 import。
- LLM 不能覆盖确定性数值比较，只能用于语义补充或人工复核建议。

保持这些边界，PDF、RAG 和核验三组才能独立开发而不互相踩代码。
