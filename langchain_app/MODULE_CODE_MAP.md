# LangChain 主线模块代码地图

本文说明当前 `langchain_app/` LangGraph 主线中，各部分代码在哪里、核心入口是什么、上下游如何连接。它面向新成员查代码和小组分工，不替代具体业务需求文档。

**怎么用这份文档**：不要从头到尾通读。先看第 1 节的整体调用图建立框架，再看第 2 节的术语表（遇到看不懂的词回来查），然后按第 3 节找到你要做的事对应哪几节，直接跳过去看。

适用范围：

- 生产主线：`langchain_app/`、根目录运行入口、`api/`
- 离线知识库构建：`scripts_by_part/03_vector_db_builders/`
- 不作为新开发入口：`scripts_by_part/*_legacy/`、`tests/legacy/`、`无关/`

**路径记号约定**：本文所有路径都是相对**仓库根目录**写的。例如表格里的 `langchain_app/services/parsing.py` 就是 `document-verification-master/langchain_app/services/parsing.py`；没有 `langchain_app/` 前缀的路径（如 `app.py`、`pdf_md.py`、`main_pipeline.py`）表示它们直接在仓库根目录下，**不在** `langchain_app/` 里面。第 8 节的调用链图为了不重复写前缀，统一省略了 `langchain_app/checks/parameter/`，该节开头已注明。

## 1. 一张图看完整调用链

```text
Streamlit / FastAPI / CLI                    ← 三种启动方式，见第 4 节
        |
        v
langchain_app/core/pipeline.py :: run_verification()
        |                                     （创建 AppConfig / LLM / embedding，跑一次核验）
        v
langchain_app/graph/verification_graph.py :: build_verification_graph()
        |                                     （把下面 7 个步骤接成一条 LangGraph 状态机）
        v
parse_pdf → parse_json → integrity_check → environment_check
         → location_check → cycle_check → parameter_check
         → assemble_report
        |
        +-- PDF 解析：  langchain_app/services/parsing.py + pdf_md.py（根目录）
        +-- JSON 结构化：langchain_app/services/md_parser_pipeline.py
        +-- RAG 读取：  langchain_app/core/vector_db.py + langchain_app/retrieval/*.py
        +-- 基础核验：  langchain_app/checks/{integrity,environment,location,cycle}.py
        +-- 参数核验：  langchain_app/checks/parameter/
        +-- 报告输出：  langchain_app/core/report_generator.py + langchain_app/graph/nodes/assemble_report.py
```

**用大白话讲一遍**：用户从网页/命令行丢一个 PDF 路径进来 → `run_verification()` 起一次核验 → LangGraph 按顺序跑 7 个节点，每个节点各管一段业务，把结果写进共享的 `VerificationState` → 最后 `assemble_report` 节点把每个模块产出的 Markdown 片段拼成一份完整报告，原样返回给上层。

中间产物默认写入 `local_md/`（PDF 转出的 Markdown）、`local_json/`（结构化后的 JSON）和 `final_reports/`（最终报告）。

## 2. 术语速查

下面这些词在全文和代码里反复出现，遇到看不懂的先回来查，而不用去翻源码猜。

| 术语 | 含义 |
| --- | --- |
| CNAS | 中国合格评定国家认可委员会认可标识。证书上有这个标识，核验才会往下走完整流程；非 CNAS 证书在完整性核验阶段就可能提前结束。 |
| 校准依据 / basis_code | 证书标注的检定/校准规程号，例如 `JJG 640-2016`。参数核验全程围绕它：先用它去知识库里找"这台仪器按这个规程应该测哪些项、标称范围是多少"。 |
| KB（知识库候选） | 从 CNAS 向量库/字典里按 basis_code 查出来的一条"标准答案"：某规程下某参数的标称测量范围、误差限、不确定度等。判定就是拿证书上的实测值去跟 KB 候选比。 |
| semantic_target（语义目标） | 把证书里五花八门的参数名（"频率""频率准确度""上升时间(Rise Time)"……）统一映射成的一个内部标准名。后续所有判定规则都是按这个名字分派的，不是按原始中文/英文标题分派。 |
| semantic_subtype（语义子类型） | 同一个 semantic_target 下更细的分支，比如 `frequency` 目标下的 `frequency_stability` 子类型，判定逻辑可能不同。 |
| condition_axis（条件轴） | 同一参数在证书上可能按不同测量条件（不同频段、不同电平点）各出现一行，条件轴决定拿证书的哪一行去对哪一条 KB 数据，不会张冠李戴。 |
| profile / family（仪器族） | 根据仪器名称、PDF 目录、规程号识别出"这是哪一类仪器"（如 `time_frequency`、`scope_function`），决定这台仪器允许启用哪些 semantic_target、套用哪些专属判定规则。 |
| U / 不确定度 | 测量不确定度（Uncertainty）。判定分范围（range）、误差（error）、不确定度（U）三类独立比较，见第 8 节。 |
| PASS / FAIL / REVIEW / ERROR | 核验结论四态：**PASS**=通过；**FAIL**=业务判定不合格；**REVIEW**=证据不足/有歧义，需人工复核（不等于不合格）；**ERROR**=解析/检索/知识库等系统性问题导致流程本身跑不下去（不是仪器的错）。**系统异常永远不能直接判 FAIL**，只能是 REVIEW 或 ERROR。 |
| Graph 节点 | LangGraph 里 `graph/nodes/*.py` 中的一个个函数，只做"读 state → 调用业务模块 → 写 state"的薄封装，本身不含业务规则。 |

## 3. 按你要做的事，选阅读路径

不确定从哪看起，按下面对号入座（每条只列关键路径，细节在对应章节里）：

| 我要做的事 | 先看这些（按顺序） |
| --- | --- |
| 了解整个系统怎么跑起来的 | 第 1 节 → `langchain_app/core/pipeline.py` → `langchain_app/graph/verification_graph.py` → `langchain_app/graph/state.py` |
| 改 / 排查 PDF 转 Markdown、Markdown 转 JSON 的解析逻辑 | 第 5 节 → `langchain_app/graph/nodes/parse_pdf.py` → `langchain_app/services/parsing.py` → `pdf_md.py` → `langchain_app/services/md_parser_pipeline.py` |
| 改 / 排查向量库检索（RAG）逻辑 | 第 6 节 → `scripts_by_part/03_vector_db_builders/README.md` → `langchain_app/core/vector_db.py` → `langchain_app/retrieval/types.py` → 对应业务的 `retrieval/<业务>.py` |
| 改完整性 / 环境 / 地点 / 周期这类基础核验规则 | 第 7 节 → 对应 `langchain_app/graph/nodes/<模块>.py` → `langchain_app/checks/<模块>.py` |
| 新增或修改一类仪器的参数判定规则 | 第 8 节 → `langchain_app/checks/parameter/INSTRUMENT_RULE_DEVELOPMENT_GUIDE.md` → `profiles/` → `rule_sets/` → `tests/fixtures/parameter/` |
| 排查"某个参数为什么判了 PASS/FAIL/REVIEW" | 第 8 节的调用链图，按顺序读 `parameter.py` → `foundation/contracts.py` → `knowledge/semantic.py` → `knowledge/selector.py` → `judgment/validator.py` |
| 改最终报告的格式/措辞 | 第 9 节 → `langchain_app/core/report_generator.py` → `langchain_app/graph/nodes/assemble_report.py` |
| 改模型/环境变量/超时等配置 | 第 10 节 → `langchain_app/utils/config.py` |

## 4. 启动、接口与总编排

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

1. `langchain_app/core/pipeline.py :: run_verification()`
2. `langchain_app/graph/verification_graph.py :: build_verification_graph()`
3. `langchain_app/graph/state.py :: VerificationState`
4. `langchain_app/graph/nodes/*.py`

Graph 节点是薄封装（参见第 2 节术语表）。业务逻辑应写在 `services/`、`retrieval/` 或 `checks/`，不要堆进节点文件。

## 5. PDF 解析模块

### 5.1 模块边界

```text
PDF
 -> langchain_app/services/parsing.py :: pdf_to_md_first_step
 -> pdf_md.py :: parse_doc_md_only            （根目录文件，MinerU 兼容调用层）
 -> Markdown
 -> langchain_app/services/parsing.py :: parse_md_to_json
 -> langchain_app/services/md_parser_pipeline.py :: parse_md_to_json
 -> 结构化 JSON
 -> langchain_app/services/field_normalizer.py
```

### 5.2 代码清单

| 代码 | 核心函数/类 | 职责 |
| --- | --- | --- |
| `langchain_app/graph/nodes/parse_pdf.py` | `parse_pdf_node()` | Graph 的 PDF 解析节点；处理缓存、停止标记和状态写回 |
| `langchain_app/services/parsing.py` | `pdf_to_md_first_step()` | PDF→MD 主服务；调用 MinerU、处理 OOM/页文件错误、按页重试和缓存 |
| `pdf_md.py`（根目录） | `parse_doc_md_only()`、`do_parse_md_only()` | MinerU 兼容调用层，真正触发 PDF 内容解析 |
| `langchain_app/graph/nodes/parse_json.py` | `parse_json_node()` | Graph 的 MD→JSON 节点；处理缓存和非 CNAS 提前结束 |
| `langchain_app/services/parsing.py` | `json_cache_needs_refresh()`、`parse_md_to_json()` | 判断 JSON 是否过期，并转入结构化解析器 |
| `langchain_app/services/md_parser_pipeline.py` | `parse_md_to_json()` | 当前 MD→JSON 核心；提取证书头、切分参数块、解析表格、生成参数合同 |
| `langchain_app/services/md_parser_pipeline.py` | `_build_normalized_fields()`、表格与字段辅助函数 | 把不同表头映射到标准字段 |
| `langchain_app/services/generic_md_parser_template.py` | `parse_markdown_document()`、各 `RowShapeStrategy` | 通用表格解析模板和策略示例 |
| `langchain_app/services/field_normalizer.py` | `load_and_normalize_certificate_json()` | 给完整性、环境、地点、周期模块提供统一证书字段 |
| `md_parser_no_llm.py`（根目录） | 动态兼容导出 | 旧调用方兼容入口；新逻辑应改 `langchain_app/services/md_parser_pipeline.py` |

### 5.3 PDF 解析输出契约

解析组至少交付：

```text
local_md/<证书名>.md
local_json/<证书名>.json
```

JSON 中需要稳定提供：

- 证书基础字段：证书编号、仪器名称、型号规格、委托单位、校准依据、地点、日期、温湿度、建议周期、CNAS 标识。
- 参数行原始信息：项目名称、数据明细。
- `__normalized_fields`：`measure_value`、`reference_value`、`error_value`、`limit_value`、`cert_u` 等标准字段。
- `__parameter_contract`：`semantic_target`、`semantic_subtype`、`unit_family`、条件轴和比较字段（术语见第 2 节）。
- `__parser_meta`：表头绑定、section rule、解析来源、置信度和修复痕迹。

解析规则的核心验收不是"生成了 JSON"，而是这些合同字段能被参数核验稳定消费。

### 5.4 PDF 解析测试

重点测试文件：

- `tests/test_parsing_mineru_offload.py`
- `tests/test_parsing_parse_md_to_json_errors.py`
- `tests/test_md_parser_*.py`
- `tests/test_pipeline_json_cache.py`
- `tests/test_parse_json_node_llm_fallback.py`

## 6. RAG 与向量知识库模块

RAG 要分成三层看：离线建库、在线检索基础设施、业务消费。三层不能互相反向依赖（离线建库脚本不能被生产代码 import；检索基础设施不判断业务对错，只管返回候选）。

### 6.1 离线建库

当前离线建库代码集中在 `scripts_by_part/03_vector_db_builders/`：

| 建库脚本 | 目标目录 | Collection | 主要消费者 |
| --- | --- | --- | --- |
| `CNSA数据库搭建.py` | `vector_db/cnas_calibration` | `calibration_data` | 参数核验、地点星号/依据核验 |
| `旧cnsa数据库搭建.py` | 旧 CNAS 库 | `calibration_data` | 兼容和迁移参考，不建议继续扩展 |
| `温度向量数据库搭建.py` | `vector_db/temperature` | `temperature_data` | 环境条件核验 |
| `通用周期向量数据库搭建.py` | `vector_db/general_cycle` | `general_cycle_data` | 通用周期核验 |
| `华为周期向量数据库搭建.py` | `vector_db/huawei_cycle` | `huawei_cycle_data` | 华为周期核验 |
| `校准地点向量数据库搭建.py` | `vector_db/address` | `calibration_address` | 地点核验 |

建库脚本一般遵循同一套流程：

```text
读取 TXT/Excel
 -> 清洗和标准化记录
 -> 生成 TextNode/文档与 metadata
 -> 计算 embedding
 -> Chroma PersistentClient
 -> get_or_create_collection/upsert
```

其中 CNAS 建库最核心的函数是 `parse_calibration_txt()`、`create_nodes()`、`init_vector_store()`；其他脚本也采用"解析记录→创建节点→持久化索引"的结构。

当前状态：这些脚本可用于重建本地库，但仍属于独立离线脚本，生产主线不会 import 它们。后续若产品化建库，应迁入 `langchain_app/services/` 并增加配置契约、幂等更新和测试。

### 6.2 在线检索基础设施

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

### 6.3 当前在线返回契约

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

重要现状（还没完全统一，改动前先确认你碰的是哪条路径）：

- 环境、周期、地点仍直接消费 `List[Document]`。
- 环境、周期、地点等通用检索通过 `VectorDatabase` 优先执行向量查询，失败时回退词法匹配。
- 参数主流程 `parameter.py::check_parameters()` 仍调用字典形态的 `search_calibration_data()`；这条专用路径当前读取 Chroma 原始记录，再按规程号和词法分数收敛候选，并不是直接调用 `VectorDatabase.similarity_search()`。
- `RetrievalResponse` 与 `search_calibration_response()` 已存在，但尚未覆盖全部生产调用点。

因此 RAG 后续最重要的整理任务，是逐步让业务模块统一读取 `RetrievalResponse`，并根据 `diagnostic.code` 区分"库不存在""collection 不存在""无同依据""低相似度"，不能只根据空列表判断。

### 6.4 RAG 业务消费点

| 业务 | 消费代码 | 检索内容 |
| --- | --- | --- |
| 环境 | `langchain_app/checks/environment.py::check_environment()` | 按校准依据检索广州实验室温湿度要求 |
| 地点 | `langchain_app/checks/location.py::search_instruments_by_basis_code()` | 从 CNAS 库确认依据对应仪器及星号规则 |
| 地点 | `langchain_app/checks/location.py::search_address_in_db()` | 地址相似度、包含关系和距离阈值 |
| 周期 | `langchain_app/checks/cycle.py::check_cycle_reasonableness()` | 华为库优先，再查通用库，最后默认周期兜底 |
| 参数 | `langchain_app/checks/parameter/parameter.py::check_parameters()` | 按依据取能力项，再做语义选择和数值核验 |

### 6.5 RAG 测试

- `tests/test_vector_db_search_strategy.py`
- `tests/test_parameter_retrieval.py`
- `tests/test_kb_adapter.py`
- `tests/test_environment_check.py`
- `tests/test_cycle_utils.py`
- `tests/test_parameter_selector_stability.py`

## 7. 基础核验模块

基础核验模块统一接收 JSON 路径、`AppConfig`、停止事件、共享 embedding/LLM，返回 Markdown 报告字符串。

| 模块 | Graph 节点 | 业务入口 | 核心逻辑 |
| --- | --- | --- | --- |
| 完整性 | `langchain_app/graph/nodes/integrity_check.py` | `langchain_app/checks/integrity.py::check_certificate_integrity()` | 必填字段、CNAS 状态、基础一致性；非 CNAS 可提前结束 |
| 环境 | `langchain_app/graph/nodes/environment_check.py` | `langchain_app/checks/environment.py::check_environment()` | 读取温湿度、检索要求、过滤广州实验室条目、生成核验结论 |
| 地点 | `langchain_app/graph/nodes/location_check.py` | `langchain_app/checks/location.py::check_location()` | 依据星号、具体地点判断、地址库相似度和 LLM 辅助 |
| 周期 | `langchain_app/graph/nodes/cycle_check.py` | `langchain_app/checks/cycle.py::check_cycle_reasonableness()` | 日期顺序、内外页环境一致性、华为/通用周期库及默认周期 |

`*_wrapper()` 是兼容直接调用的旧接口；Graph 新代码应调用各模块主业务入口。

## 8. 参数与不确定度核验模块

这是全仓库业务逻辑最密集的模块，已拆成独立包，详细规则见 `langchain_app/checks/parameter/PROFILE_ARCHITECTURE.md` 和 `INSTRUMENT_RULE_DEVELOPMENT_GUIDE.md`。

**先看一个具体例子再看抽象流程**：假设证书上有一行"频率准确度：测量值 1.2×10⁻⁹，标称范围 ±5×10⁻⁹"，校准依据是 `JJG 597-2015`。

1. `foundation/contracts.py` 把这行原始文本识别成 `semantic_target = "frequency_accuracy"`。
2. `profiles/` 先按仪器名/规程号判断这是哪一族仪器（比如 `time_frequency.frequency_standard`），确认 `frequency_accuracy`在这一族的白名单里。
3. `knowledge/retrieval.py` 用 `JJG 597-2015` 去 CNAS 库找这台仪器的能力项候选（KB）。
4. `knowledge/semantic.py` + `knowledge/selector.py` 从若干候选里挑出与这一行单位族、条件轴都匹配的那一条 KB。
5. `judgment/validator.py` 拿证书的测量值 `1.2×10⁻⁹` 和 KB 给出的范围 `±5×10⁻⁹` 做比较 → PASS。
6. `judgment/evaluation.py` 把这个结论连同原因、依据码打包成一条记录。
7. `reporting/` 把这条记录渲染进最终的参数核验表格。

下面第 8.1、8.2 节就是把这七步拆开的详细版本。

### 8.1 主执行链

以下路径均相对 `langchain_app/checks/parameter/`：

```text
parameter.py :: check_parameters
 -> parsing/                 读取证书参数和值/单位
 -> foundation/contracts.py  参数合同化：识别 semantic_target / semantic_subtype
 -> profiles/ + rule_sets/   识别仪器族并限制规则白名单
 -> knowledge/retrieval.py   按 basis_code 获取 CNAS 能力项（KB 候选）
 -> knowledge/semantic.py    证书行与 KB 能力语义化匹配
 -> knowledge/selector.py    按单位、条件轴、subtype 从候选中选出最终 KB
 -> judgment/validator.py    范围、误差、不确定度三类比较
 -> judgment/evaluation.py   汇总成 PASS/FAIL/REVIEW/ERROR
 -> reporting/               批次、表格、依据级和总报告
```

### 8.2 代码分层

| 目录/文件（相对 `langchain_app/checks/parameter/`） | 核心代码 | 作用 |
| --- | --- | --- |
| `parameter.py` | `check_parameters()` | 参数总入口、按依据循环、批处理、仪器规则上下文和最终报告 |
| `parsing/param_fields.py` | 参数字段提取 | 从 JSON 参数行读取标准值、示值、误差、U 等 |
| `parsing/parser_core.py` | 值/单位/区间解析 | 通用数值解析底座 |
| `parsing/parser_domain.py` | 领域解析 | 频率、时间、功率等特殊表达处理 |
| `foundation/contracts.py` | `build_parameter_contract()` | 生成 semantic target、subtype、单位族、条件轴和探针字段 |
| `foundation/param_types.py` | 参数类型结构 | 参数行、KB 能力、审计结果的数据结构 |
| `profiles/registry.py` | `match_profiles()` | 按仪器名、PDF 分类、规程号选择 profile（仪器族） |
| `rule_sets/router.py` | `resolve_parameter_rule_context()` | 根据 profile 构造当前仪器规则白名单 |
| `knowledge/rules.py` | `SEMANTIC_CATALOG` | 参数语义、别名、单位族和必需字段目录 |
| `knowledge/semantic.py` | `infer_param_semantics()` 等 | 证书参数与 KB 能力语义化 |
| `knowledge/selector.py` | `select_kb_candidates()` 等 | 候选兼容性、排序和选择审计 |
| `judgment/validator.py` | `verify_range_logic()`、`verify_error_logic()`、`verify_uncertainty_logic()` | 三类通用确定性比较器 |
| `judgment/evaluation.py` | `_evaluate_selected_kb_results()` | 执行并汇总比较结果 |
| `rule_sets/*_rules.py` | 仪器专属纯函数 | 参考振荡器、输入灵敏度、示波器、函数发生器等特殊规则 |
| `rule_sets/semantic_rules/` | handler registry | 把专属范围规则接入公共流水线 |
| `llm_assist/` | planner、auditor、trigger policy | 只处理确定性规则无法解决的语义候选问题，见 `PROFILE_ARCHITECTURE.md` §6.5 |
| `reporting/` | batch、reporter、report_render | 参数批次执行、表格和报告渲染 |

参数模块分工应按仪器族修改 `profiles/`、`rule_sets/`、fixture 和测试；公共合同、selector、validator 属于核心集成边界，不要在扩展某类仪器时顺手改这几处。

## 9. 报告生成模块

| 代码 | 核心入口 | 作用 |
| --- | --- | --- |
| `langchain_app/core/report_generator.py` | `VerificationReport`、`build_verification_report_header()` | 统一报告头、章节和 Markdown 渲染 |
| `langchain_app/graph/nodes/assemble_report.py` | `assemble_report_node()` | 按 Graph state 中的 `report_sections` 拼最终报告 |
| `langchain_app/core/pipeline.py` | `_build_fallback_report()` | 主组装失败时，从各模块结果和 errors 生成保底报告 |
| `langchain_app/checks/parameter/reporting/` | 参数报告函数 | 参数级表格、依据级明细和总览 |

各核验模块应返回自包含 Markdown 章节，不应直接写最终报告文件。文件保存由 API/UI/运行入口统一负责。

## 10. 配置、模型与运行资源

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

## 11. 哪些代码不是当前主线

| 目录 | 定位 | 开发要求 |
| --- | --- | --- |
| `scripts_by_part/02_parsing_legacy/` | 旧 PDF 实验脚本 | 只参考，不修补生产功能 |
| `scripts_by_part/03_rag_kb_legacy/` | 旧检索实验 | 只参考，不作为在线检索入口 |
| `scripts_by_part/04_verification_legacy/` | 旧核验脚本 | 规则需迁入 `langchain_app/checks/` 后再使用 |
| `tests/legacy/` | 旧版兼容测试 | 默认测试集不执行 |
| `无关/`、`backups/` | 归档和备份 | 不纳入主线开发 |

唯一例外是 `scripts_by_part/03_vector_db_builders/`：它不是在线主线，但目前仍承担离线建库职责。

## 12. 模块间禁止事项

- PDF 解析层不直接查询向量库或给出 PASS/FAIL。
- RAG 层不解释业务是否合格，只返回候选、分数和诊断。
- 核验层不自行解析 PDF，也不直接修改 Chroma 数据。
- Graph 节点不复制业务规则，只负责状态和流程。
- 离线建库脚本不被生产主线 import。
- LLM 不能覆盖确定性数值比较，只能用于语义补充或人工复核建议。

保持这些边界，PDF、RAG 和核验三组才能独立开发而不互相踩代码。
