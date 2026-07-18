# RAG 实时更新与基础核验 — 代码阅读报告

> **适用角色**: RAG 与基础核验负责人  
> **目的**: 帮助理解当前代码实现，以便后续按规范文档完成改进  
> **参考文档**: 《文档核验系统任务分工与代码开发规范》v1.0 (2026-07-10)  
> **代码版本**: document-verification-master 当前 LangGraph 主线

---

## 目录

- [一、规范文档中的任务定义](#一规范文档中的任务定义)
- [二、整体架构概览](#二整体架构概览)
- [三、向量数据库层 — core/vector_db.py](#三向量数据库层--corevectordbpy)
- [四、检索契约层 — retrieval/types.py](#四检索契约层--retrievaltypespy)
- [五、检索服务层 — retrieval/ 各模块](#五检索服务层--retrieval-各模块)
- [六、基础核验层 — checks/ 各模块](#六基础核验层--checks-各模块)
- [七、Graph 节点层 — graph/nodes/](#七graph-节点层--graphnodes)
- [八、向量库构建脚本 — scripts_by_part/03_vector_db_builders/](#八向量库构建脚本--scripts_bypart03_vector_db_builders)
- [九、配置入口 — utils/config.py](#九配置入口--utilsconfigpy)
- [十、RAG 实时更新 — 当前缺失，待建设](#十rag-实时更新--当前缺失待建设)
- [十一、当前实现与规范文档的差距分析](#十一当前实现与规范文档的差距分析)
- [十二、修改路线图建议](#十二修改路线图建议)

---

## 一、规范文档中的任务定义

### 1.1 RAG 实时更新

文档第 4 节《RAG 实时更新与基础核验任务》要求：

| 要求 | 详细说明 |
|------|---------|
| **增量同步** | 知识源保存后 **60 秒内** 完成增量入库并对新查询生效 |
| **变更识别** | 计算 `source_hash` 和稳定业务主键，识别新增/修改/删除 |
| **选择性索引** | 仅对新增/修改记录重新生成 embedding |
| **原子切换** | 写入暂存版本 → 校验 → 切换 `active_version` |
| **缓存失效** | 清理旧 collection 句柄和词法 fallback 缓存 |
| **可回滚** | 记录同步结果、失败原因和可回滚版本 |

### 1.2 基础核验

| 核验类型 | 文档要求 | 当前问题 |
|---------|---------|---------|
| **温度核验** | 依据号优先精确过滤；确定性比较为主；LLM 只解释复杂自然语言条件 | 仍大量消费 `List[Document]` |
| **周期核验** | 华为专库 → 通用周期库 → 政策默认值（标记 `policy_fallback`） | 默认值可能伪装为知识库命中 |
| **地点核验** | 先标准化/精确匹配，再向量检索；CNAS 标记联动地点策略 | 检索失败原因不透明 |
| **统一检索契约** | 所有检索返回 `RetrievalResponse`，按 `diagnostic.code` 分支 | 当前服务返回 `List[Document]` |

### 1.3 你的代码所有权范围

规范文档明确指出 RAG 与基础核验负责人的代码范围：

```
core/vector_db.py           # 向量数据库封装
retrieval/                   # 检索服务（4个领域服务 + types.py契约）
checks/environment.py        # 温度核验
checks/location.py           # 地点核验
checks/cycle.py              # 周期核验
```

> **相关但不直接拥有的代码：**
> - `graph/nodes/environment_check.py`、`location_check.py`、`cycle_check.py`（Graph 编排，了解即可）
> - `scripts_by_part/03_vector_db_builders/`（一次性建库脚本，需改造为增量同步管道）
> - `utils/config.py`（配置，你的代码会用到）

---

## 二、整体架构概览

### 2.1 基础核验在主线中的位置

```
parse_pdf → parse_json → integrity_check → environment_check → location_check → cycle_check → parameter_check → assemble_report
                                                                    ↑                  ↑                  ↑
                                                                    │                  │                  │
                                                              [温度核验]          [地点核验]          [周期核验]
                                                              checks/             checks/             checks/
                                                              environment.py      location.py         cycle.py
                                                                    │                  │                  │
                                                                    └────────┬─────────┴────────┬────────┘
                                                                             │                  │
                                                                   TemperatureRetrieval   AddressRetrieval
                                                                   Service (retrieval/     Service (retrieval/
                                                                   temperature.py)         address.py)
                                                                             │
                                                                   CycleRetrievalService
                                                                   (retrieval/cycle.py)
                                                                   ├─ general_db
                                                                   └─ huawei_db
```

### 2.2 调用链路（以温度核验为例）

```
verification_graph.py
  ↓ 编译 LangGraph StateGraph，注册节点和边
environment_check_node (graph/nodes/environment_check.py)
  ↓ if not should_stop: 调用
check_environment(json_path, cfg, ...) (checks/environment.py)
  ↓ 实例化
create_temperature_retrieval_service(config) (retrieval/temperature.py)
  ↓ 封装
VectorDatabase(collection_name, persist_directory, embedding_model) (core/vector_db.py)
  ↓ 查询
chromadb.PersistentClient → collection.query(query_embeddings)   → 优先向量搜索
                           → 失败降级 _manual_similarity_search() → 词法回退
  ↓ 返回
List[Document] → _normalize_temperature_entry() → verify_with_llm() → VerificationReport.render() → str
  ↓
state.environment_result = report
state.add_report_section(report)
  ↓
after_environment_check() → 路由到 location_check 或 assemble_report
```

### 2.3 与上下游的交接契约

| 上游 | → | 下游 | 交接内容 |
|------|---|------|---------|
| PDF 组 | → | 基础核验 | 证书基础字段（是否缺失、源页码、解析来源、风险等级） |
| RAG 组 | → | 基础核验 | 温度/地点/周期检索结果（source、score/distance、diagnostic.code、kb_version） |
| RAG 组 | → | 参数核验 | CNAS 同依据候选（依据号、能力项、范围、误差、不确定度） |
| 核验模块 | → | 报告组装 | Markdown 报告片段（判定状态、证据、失败类型、人工复核原因） |

这里的**RAG 组就是你**——你是检索结果的生产者，提供给基础核验和参数核验消费。

### 2.4 公共边界铁律（必须遵守）

```
解析层  不直接访问向量库，不产生 PASS/FAIL
RAG 层  不自行解释证书业务结论，只提供候选、证据和诊断     ← 你的层
核验层  不自行解析 PDF，也不直接修改 Chroma 数据           ← 你的层（checks/）
Graph 节点  只做编排、状态传递和异常收敛，不承载业务判定
```

---

## 三、向量数据库层 — core/vector_db.py

### 3.1 文件概览

```
位置: langchain_app/core/vector_db.py
行数: 380 行
```

这是围绕 **ChromaDB** 的轻量封装。核验检索的基石。

### 3.2 核心类：VectorDatabase

#### 构造模式（第 42-68 行）

```python
def __init__(self, collection_name="default", persist_directory=None,
             embedding_model="BAAI/bge-m3", embedding_function=None):
```

- `persist_directory=None` → **内存模式**（可读写，add_documents 可用）
- `persist_directory=路径` → **持久化模式**（只读，add_documents 抛异常）

#### 搜索策略（第 307-326 行）

```
similarity_search(query, k, filter_condition)
    │
    ├─ _vector_similarity_search()     # 优先：向量相似度搜索
    │     ├─ _open_raw_collection()    # chromadb.PersistentClient.get_collection()
    │     ├─ _get_query_embedding()    # HuggingFaceEmbeddings / SentenceTransformer
    │     └─ collection.query(query_embeddings, n_results=k, where=filter_condition)
    │
    └─ 如果返回 None → _manual_similarity_search()  # 回退：词法匹配
          ├─ _load_records()           # collection.get(limit=1000, offset=N) 批量拉取
          ├─ _lexical_score()          # 精确匹配+10分，分词重叠加分
          └─ 排序取 top-k
```

**关键观察：** 向量搜索失败时（embedding 不可用/异常），**静默降级**为词法匹配，没有任何 `Diagnostic` 提示降级发生。这是后续需要加诊断码的地方。

#### 写入控制（第 192-214、328-331 行）

```python
def add_documents(self, texts, metadatas=None):
    if self._vector_store is None:
        raise RuntimeError("Vector store is read-only in persisted collection mode")
```

**这是你要改造的重点：** 持久化模式下 `_vector_store` 为 `None`，`add_documents` 直接抛异常。后续要支持增量同步，必须修改这里的写入路径。

### 3.3 你需要知道的摘要

| 项目 | 说明 |
|------|------|
| **封装了 ChromaDB** | 底层是 chromadb.PersistentClient + Chroma 集合 |
| **嵌入模型** | 默认 `BAAI/bge-m3`，通过 `langchain_community.HuggingFaceEmbeddings` 或内置的 `_SentenceTransformerEmbeddings` 加载 |
| **双路径搜索** | 向量搜索优先，失败后词法降级兜底 |
| **词法降级无通知** | 降级发生时调用方完全不知情 → 需加 Diagnostic |
| **持久模式只读** | `add_documents/delete_documents` 在持久模式下抛异常 → 需改造以支持增量更新 |
| **集合惰性打开** | `_open_raw_collection()` 第一次调用时才打开 Chroma 集合 |

---

## 四、检索契约层 — retrieval/types.py

### 4.1 文件概览

```
位置: langchain_app/retrieval/types.py
行数: 217 行
```

这是规范文档要求的**统一检索契约**的定义所在。如果你只理解一个文件，就是这个。

### 4.2 DiagnosticCode（第 20-42 行）

9 个诊断码枚举，区分"正常"、"系统异常"和"业务数据问题"：

```python
class DiagnosticCode(str, Enum):
    OK = "OK"                          # ✅ 正常返回候选
    DB_MISSING = "DB_MISSING"          # ❌ 数据库目录不存在
    COLLECTION_MISSING = "COLLECTION_MISSING"  # ❌ 集合未找到
    EMBEDDING_UNAVAILABLE = "EMBEDDING_UNAVAILABLE"  # ❌ 嵌入模型不可用
    EMPTY_COLLECTION = "EMPTY_COLLECTION"      # ⚠️ 集合存在但无数据
    NO_SAME_BASIS = "NO_SAME_BASIS"            # ⚠️ 没有同一依据条目
    LOW_SIMILARITY = "LOW_SIMILARITY"          # ⚠️ 候选存在但相似度不足
    METADATA_INCOMPLETE = "METADATA_INCOMPLETE"  # ⚠️ 知识条目关键字段缺失
    UNEXPECTED_ERROR = "UNEXPECTED_ERROR"      # ❌ 通用错误

    @property
    def is_system_error(self) -> bool:
        # DB_MISSING | COLLECTION_MISSING | EMBEDDING_UNAVAILABLE | UNEXPECTED_ERROR
```

**核心规则：** `is_system_error` → 核验层应输出 **ERROR**（不能判 FAIL）  
其他非 OK 码 → 核验层应输出 **REVIEW**

### 4.3 Diagnostic（第 45-56 行）

```python
@dataclass
class Diagnostic:
    code: DiagnosticCode = DiagnosticCode.OK
    message: str = ""
    fallback_used: bool = False         # ← 重要：降级标记
```

`fallback_used=True` 表示检索使用了词法降级而非向量搜索——这是规范要求你加上的。

### 4.4 RetrievalResponse（第 86-130 行）— 核心

```python
@dataclass
class RetrievalResponse:
    query: str                          # 原始查询字符串
    hits: List[RetrievalHit]           # 命中列表（可空）
    diagnostic: Diagnostic              # ← 诊断信息，调用方应在此分支
    db_dir: str                         # 数据库路径
    collection: str                     # 集合名称
    topk: int                           # 请求的 top K

    @property
    def ok(self) -> bool:               # diagnostic.code.is_ok
    def __bool__(self) -> bool:         # bool(hits) ← 注意：不检查diagnostic!
    def __iter__(self):                 # 迭代 hits
    def __len__(self):                  # len(hits)
```

**设计原则：** 调用方应**按 `diagnostic.code` 分支**，而不是 `len(hits)`。  
⚠️ 但 `__bool__` 方法仍然只检查 `hits` 是否为空，这点使用时要注意。

### 4.5 桥接函数（第 133-204 行）

| 函数 | 输入 | 输出 |
|------|------|------|
| `hit_from_langchain_document(doc)` | LangChain Document | `RetrievalHit` |
| `hit_from_legacy_dict(item)` | 字典（支持中文键） | `RetrievalHit` |
| `response_from_documents(query, docs, ...)` | Document 列表 | `RetrievalResponse` |
| `response_from_legacy_dicts(query, items, ...)` | 字典列表 | `RetrievalResponse` |

### 4.6 当前使用情况的**严重问题**

**`retrieval/types.py` 定义了完善的响应契约，但各检索服务仍然返回 `List[Document]` 而不是 `RetrievalResponse`！**

类型层和业务层之间存在脱节：
- ✅ 类型层（`types.py`）已定义 `RetrievalResponse`
- ✅ 桥接函数（`response_from_documents`）已存在
- ❌ 各检索服务（`temperature.py`、`address.py`、`cycle.py`、`cnas.py`）仍返回 `List[Document]`
- ❌ 核验层（`checks/environment.py` 等）仍消费 `List[Document]`

这就是你作为 RAG 负责人最优先要改造的问题。

---

## 五、检索服务层 — retrieval/ 各模块

### 5.1 文件结构

```
retrieval/
    __init__.py       # 统一导出（外观层）
    types.py          # 检索契约（适配器层）
    temperature.py    # 温度条件检索服务
    address.py        # 校准地点检索服务
    cycle.py          # 校准周期检索服务（最复杂）
    cnas.py           # CNAS 校准能力检索服务
```

### 5.2 统一的服务模式

每个服务都遵循相同的模板：

```python
class XXXRetrievalService:
    def __init__(self, db_dir, collection_name, embedding_model="BAAI/bge-m3"):
        self.db = VectorDatabase(persist_directory=db_dir, ...)

    def search_xxx(self, ..., k) -> List[Document]:        # ← 返回 List[Document]!
    def search_with_score(self, query, k) -> List[tuple[Document, float]]:
    def get_collection_info(self) -> Dict[str, Any]:

def create_xxx_retrieval_service(config) -> XXXRetrievalService:   # 工厂函数
def search_xxx_by_...(..., config, k) -> List[Document]:           # 便捷函数
```

### 5.3 TemperatureRetrievalService（[temperature.py](langchain_app/retrieval/temperature.py)，123 行）

```python
class TemperatureRetrievalService:
    db: VectorDatabase          # 集合 "temperature_data"
    db_dir: str                 # config.temperature_db_dir

    def search_temperature_requirements(self, instrument_name, criterion, k=5):
        query = f"{instrument_name} {criterion}" if criterion else instrument_name
        return self.db.similarity_search(query, k)  # → List[Document]
```

**当前问题：** 返回 `List[Document]`，无 `diagnostic.code`，无 `kb_version`。

### 5.4 AddressRetrievalService（[address.py](langchain_app/retrieval/address.py)）

```
集合: "calibration_address"
路径: config.address_db_dir
方法: search_addresses(address_text, k) → List[Document]
```

**同样的问题。**

### 5.5 CycleRetrievalService（[cycle.py](langchain_app/retrieval/cycle.py)）— 最复杂的服务

这是唯一管理**两个数据库**的服务：

```
general_db → 集合 "general_cycle_data", DB dir: config.general_cycle_db_dir
huawei_db  → 集合 "huawei_cycle_data", DB dir: config.huawei_cycle_db_dir
```

**关键方法：**

| 方法 | 功能 | 失败处理 |
|------|------|---------|
| `search_general_cycle(instrument_name, k)` | 搜索通用周期 | 异常 → 调用 `_search_with_fallback` |
| `search_huawei_cycle(instrument_name, k)` | 搜索华为周期 | 同上 |
| `search_cycle_requirements(name, is_huawei, k)` | 根据标志位路由 | - |
| `_search_with_fallback(dir, names, query, k)` | **私有降级方法** | 直接操作 Chroma 原始集合做词法匹配 |

**`_search_with_fallback`**（私有降级方法）：
- 向量搜索异常时，直接打开 `chromadb.PersistentClient` 
- 遍历可能的集合名（如 `"general_cycle_data"` 和 `"general_cycle"`）
- 计算简单的词法分数：查询文本在文档中=1.0，否则=0.5
- 按分数降序返回 top-k

**独特之处：**
- ✅ 唯一有显式降级路径的服务
- ❌ 但降级时无任何 `Diagnostic` 通知
- ❌ 词法分数只有 1.0 或 0.5，区分度差

### 5.6 CnasRetrievalService（[cnas.py](langchain_app/retrieval/cnas.py)）

```
集合: "calibration_data"（可配置）
路径: config.cnas_db_dir
方法: search_calibration_data(query, k, filter_condition) → List[Document]
```

在基础核验中，地点核验通过 `search_instruments_by_basis_code` 间接使用它。

---

## 六、基础核验层 — checks/ 各模块

### 6.1 统一的函数签名

所有四个检查函数（完整性、环境、地点、周期）共享：

```python
def check_xxx(
    json_file: str,                    # 证书 JSON 文件路径
    cfg: Optional[AppConfig] = None,   # 配置
    stop_event=None,                   # 停止事件（线程安全）
    embedder_obj=None,                 # 嵌入器对象
    llm_client: Optional[LLMClient] = None,  # LLM 客户端
) -> str:                              # 返回 Markdown 报告
```

### 6.2 integrity.py — 完整性核验（[文件](langchain_app/checks/integrity.py)）

**不依赖检索服务**。纯字段判断：

1. 加载归一化 JSON
2. 检查 CNAS 标志 → "否/No/FALSE" → 生成**跳过报告**，触发 `should_stop`
3. 提取标准字段（仪器名称、型号、温度、湿度、依据等）
4. 可选 LLM 语义合理性检查（`cfg.use_llm_verification` 控制）
5. 返回 Markdown 报告

**关键逻辑：** 如果报告包含 `"[终止]"`、`"[跳过]"`、`"终止"`、`"跳过核验"` 等标记，Graph 的 `integrity_check_node` 会设置 `should_stop = True`，跳过后续所有核验。

### 6.3 environment.py — 环境条件核验（[文件](langchain_app/checks/environment.py)，约 300 行）

这是你需要重点关注的文件。

**完整流程：**
```
check_environment(json_file, cfg, ...)
  │
  ├─ 1. 加载证书 JSON
  │    load_and_normalize_certificate_json(json_file)
  │    → 提取: 仪器名称, 温度, 相对湿度, 校准依据列表
  │
  ├─ 2. 解析温湿度数值
  │    extract_numbers_from_str("20~25℃") → [20.0, 25.0]
  │    支持范围（～/~）、单位和摄氏度符号
  │
  ├─ 3. 对每个校准依据循环:
  │    │
  │    ├─ 3a. 提取规范代码
  │    │    re 提取 "JJG 1234-2020" 等
  │    │
  │    ├─ 3b. 检索温度要求
  │    │    TemperatureRetrievalService.search_temperature_requirements(
  │    │        instrument_name, criterion, k=5
  │    │    ) → List[Document]    ← 这里返回的是原始的 Document 列表
  │    │
  │    ├─ 3c. 归一化元数据
  │    │    _normalize_temperature_entry(metadata) → {
  │    │        "INSTRUMENT_NAME", "FILE_CODE", "温度要求",
  │    │        "相对湿度要求", "最大温度变化范围", "认可组织"
  │    │    }
  │    │
  │    ├─ 3d. 过滤
  │    │    _has_meaningful_temperature_entry()  # 有内容?
  │    │    _is_guangzhou_lab_entry()           # 广州实验室?
  │    │
  │    ├─ 3e. LLM 判定
  │    │    verify_with_llm(llm_client, 标准, 温度, 湿度, DB条目)
  │    │    → Markdown 表格（判定结果）
  │    │
  │    └─ 3f. 无结果时
  │         _render_environment_unavailable_table()
  │         → "未获取到要求，无法自动判断"
  │
  └─ 4. 构建报告
       VerificationReport()
       .set_header(...)
       .add_section(...)
       .render() → str
```

**当前问题：**
- 第 3b 步：消费 `List[Document]`，未使用 `RetrievalResponse`
- 第 3d 步：`_is_guangzhou_lab_entry()` 硬编码"广州实验室"——这不是你造成的，但要注意
- 第 3e 步：LLM 判定时没有任何 `diagnostic.code` 信息
- 无法区分"检索成功但无结果"和"数据库不可用"

### 6.4 location.py — 校准地点核验（[文件](langchain_app/checks/location.py)，约 400 行）

**两阶段流程：**

#### 阶段 1：CNAS 仪器检索 + 星号判定（`search_instruments_by_basis_code`）

```
对每个校准依据:
  → CnasRetrievalService.search_calibration_data(查询, k, filter_condition)
  → 按规范化依据代码过滤
  → has_star_mark(仪器名称)  # 检查是否含 * 或 ＊
  → 按仪器名称去重（保留最小 distance）
如果有任一仪器名称含星号 → has_star = True
```

#### 阶段 2：地点核验（`verify_calibration_location`）

```
AddressRetrievalService.search_addresses(地址文本, k=5) → List[Document]

先做子串匹配:
  - 库地址包含在证书地址中
  - 证书地址包含在库地址中

阈值比较:
  - must_match_threshold=0.45（默认）
  - optional_match_threshold=0.45（默认）

根据 has_star 分流:
  带星号(*) → 宽松检查
    ├─ 地址库命中 → PASS
    ├─ LLM 判定地点具体（llm_is_specific_location）→ PASS
    └─ 正则检测到具体地点（楼栋/楼层/房间/设施）→ PASS

  无星号 → 严格匹配
    └─ 必须与地址库匹配，否则 FAIL
```

**关键辅助函数：**
| 函数 | 功能 |
|------|------|
| `extract_basis_code(s)` / `norm_code(s)` | 正则提取 J JG/JJF/GJB 等规范代码 |
| `has_star_mark(name)` | 检查仪器名称是否含 `*` 或 `＊` |
| `is_specific_location(loc)` | 3 类正则检测：房间号、建筑/楼层、设施/实验室类型 |
| `llm_is_specific_location(loc, llm_client)` | LLM 结构化输出判定（`LocationSpecificityResult`） |

**当前问题：**
- 检索结果 `List[Document]`，手动提取 `metadata` 中的字段
- `has_star` 决定业务路径，但星号**解析证据**不够透明（报告中不展示来源）
- `AddressRetrievalService` 不返回 `diagnostic.code`，无法区分"地址库空"和"地址不匹配"

### 6.5 cycle.py — 校准周期核验（[文件](langchain_app/checks/cycle.py)，约 350 行）

**三块核验逻辑：**

#### 块 1：日期逻辑（`check_date_logic`）
```
验证: 接收日期 <= 校准日期
格式: %Y-%m-%d / %Y/%m/%d / %Y.%m.%d
```
纯规则，不依赖检索。

#### 块 2：环境一致性（`check_env_consistency`）
```
比较封皮温湿度 vs 内页温湿度
  normalize_temperature_value()  # → "23.5℃"
  normalize_humidity_value()     # → "55%RH"
```
纯规则，不依赖检索。

#### 块 3：周期合理性（核心逻辑）

```
对每个校准依据:
  1. 如果委托单位含"华为" → CycleRetrievalService.search_huawei_cycle()
  2. 无结果 → CycleRetrievalService.search_general_cycle()
  3. 仍无结果 → cfg.default_cycle（默认"12个月"）作为兜底
  4. 每一步 → verify_cycle_with_llm() 结构化输出 CycleLLMResult
     { find: true/false, reason: "...", table: "..." }
```

**当前问题：** ⚠️ 最严重的问题
- **默认周期"12个月"没有标记 `policy_fallback`** → 报告中看起来像知识库命中一样
- 规范要求：默认值必须标记 `policy_fallback` + `REVIEW`，不能伪装为知识库命中
- 知识库更新或异常不应改变日期逻辑等纯规则结果——但当前没有机制确保这一点

---

## 七、Graph 节点层 — graph/nodes/

### 7.1 节点通用模板

三个基础核验节点的代码几乎完全一致。以 `environment_check_node` 为例：

```python
def environment_check_node(state: VerificationState) -> VerificationState:
    # 1. 提前停止守卫
    if state.should_stop:
        return state
    if state.stop_event is not None and state.stop_event.is_set():
        state.should_stop = True
        return state

    # 2. 进度报告
    state.emit_status("Processing [3/6]: Environment check")
    state.set_progress(0.7, "环境条件核验")

    # 3. 调用检查函数
    try:
        report = check_environment(            # ← 调用 checks/environment.py
            state.json_path,
            cfg=state.config,
            stop_event=state.stop_event,
            embedder_obj=state.embedder,
            llm_client=state.llm_client,
        )
        state.environment_result = report
        state.add_report_section(report)
        state.set_progress(0.8, "环境条件核验完成")
        return state
    except Exception as exc:
        state.emit_warning(f"Environment check failed: {exc}")
        state.add_report_section(f"## 环境核验异常\n> Error: {exc}\n")
        state.set_progress(0.8, "环境条件核验异常")
        return state       # ← 注意：异常时不抛出，返回状态
```

### 7.2 三个节点的对比

| 节点 | 文件 | 进度标识 | 调用的 check 函数 | 异常处理 |
|------|------|---------|-------------------|---------|
| `environment_check_node` | [graph/nodes/environment_check.py](langchain_app/graph/nodes/environment_check.py) | [3/6] | `check_environment()` | emit_warning + 追加异常section，继续流程 |
| `location_check_node` | [graph/nodes/location_check.py](langchain_app/graph/nodes/location_check.py) | [4/6] | `check_location()` | 同上 + emit_success |
| `cycle_check_node` | [graph/nodes/cycle_check.py](langchain_app/graph/nodes/cycle_check.py) | [5/6] | `check_cycle_reasonableness()` | 同上 |

### 7.3 路由逻辑（[routers.py](langchain_app/graph/routers.py)）

```python
after_environment_check(state):
    if should_stop or environment_result is None → "assemble_report"
    else → "location_check"

after_location_check(state):
    if should_stop or location_result is None → "assemble_report"
    else → "cycle_check"

after_cycle_check(state):
    if should_stop or cycle_result is None → "assemble_report"
    else → "parameter_check"
```

注意：路由条件是 `result is None`（异常时未设置 result，所以是 None → 跳转到 assemble_report）

### 7.4 VerificationState 关键字段（[state.py](langchain_app/graph/state.py)）

```python
class VerificationState(BaseModel):
    # 文件路径
    json_path: Optional[str]           # 输入：证书 JSON 路径

    # 配置与运行时
    config: Optional[AppConfig]        # 配置
    embedder: Optional[Any]           # 嵌入器对象
    llm_client: Optional[Any]         # LLM 客户端
    stop_event: Optional[Any]         # 线程安全停止事件

    # 核验结果
    environment_result: Optional[str]  # 环境核验报告（Markdown）
    location_result: Optional[str]     # 地点核验报告
    cycle_result: Optional[str]        # 周期核验报告

    # 报告
    report_sections: List[str]         # 累积的报告片段

    # 流程控制
    should_stop: bool                  # 停止标志
```

---

## 八、向量库构建脚本 — scripts_by_part/03_vector_db_builders/

### 8.1 脚本清单

| 脚本 | 目标数据库目录 | Chroma 集合 | 数据源 |
|------|--------------|------------|-------|
| `CNSA数据库搭建.py` | `vector_db/cnas_calibration/` | `calibration_data` | CNAS 能力表 TXT（解析复杂） |
| `旧cnsa数据库搭建.py` | `chroma_db/`（旧版） | `calibration_data` | 同上，旧 schema |
| `温度向量数据库搭建.py` | `vector_db/temperature/` | `temperature_data` | 温湿度要求 Excel |
| `通用周期向量数据库搭建.py` | `vector_db/general_cycle/` | `general_cycle_data` | 通用周期 Excel |
| `华为周期向量数据库搭建.py` | `vector_db/huawei_cycle/` | `huawei_cycle_data` | 华为周期 Excel |
| `校准地点向量数据库搭建.py` | `vector_db/address/` | `calibration_address` | 校准地点 Excel |

### 8.2 通用模式

每个脚本都是一次性全量构建的独立脚本：

```
1. 硬编码配置（路径、模型名、集合名）
2. 解析数据源（TXT 正则 / pandas.read_excel）
3. llama_index TextNode + SentenceSplitter(chunk_size=512) 分块
4. HuggingFaceEmbedding + ChromaVectorStore 建库
5. 部分还带交互式查询循环
```

### 8.3 特别值得注意的脚本

**`CNSA数据库搭建.py`**（主脚本）：
- 包含复杂的中文测量范围归一化逻辑（`_normalize_range_order`、`_split_measure_range_segments`、`parse_value_with_unit`）
- 详细的 CNAS 校准文本解析器（`parse_calibration_txt`）
- 如果后续要做增量同步，这个脚本中的解析逻辑可以复用

**`校准地点向量数据库搭建.py`**：
- 使用原生的 `SentenceTransformer` + 直接 Chroma `collection.upsert()` 分批写入（无 LlamaIndex）
- 用 MD5 hash 构建稳定文档 ID——这个模式是增量同步需要的

### 8.4 关键观察：没有增量同步！

**当前全部是一次性全量构建。规范文档要求的增量同步能力完全不存在：**

| 要求 | 现状 | 差距 |
|------|------|------|
| 增量新增 | ❌ | 建库脚本只运行一次 |
| 增量修改 | ❌ | 修改源数据不会触发重索引 |
| 增量删除 | ❌ | 无法安全删除已入库的记录 |
| 版本切换 | ❌ | 无 active_version 概念 |
| 删除传播 | ❌ | 删除数据后旧 embedding 仍存在 |
| 缓存失效 | ❌ | 词法 fallback 缓存 (_fallback_cache) 永不失效 |
| 原子切换 | ❌ | 无暂存-校验-切换流程 |
| 60秒 SLA | ❌ | 无同步管道 |

---

## 九、配置入口 — utils/config.py

### 9.1 与 RAG/基础核验相关的配置字段

| 字段 | 类型 | 默认值 | 用途 | 使用方 |
|------|------|--------|------|--------|
| `cnas_db_dir` | str | - | CNAS 向量库路径 | retrieval/cnas.py |
| `temperature_db_dir` | str | - | 温度向量库路径 | retrieval/temperature.py |
| `general_cycle_db_dir` | str | - | 通用周期向量库路径 | retrieval/cycle.py |
| `huawei_cycle_db_dir` | str | - | 华为周期向量库路径 | retrieval/cycle.py |
| `address_db_dir` | str | - | 地址向量库路径 | retrieval/address.py |
| `cnas_collection` | str | "calibration_data" | CNAS 集合名 | retrieval/cnas.py |
| `address_collection` | str | "calibration_address" | 地址集合名 | retrieval/address.py |
| `embed_model_path` | str | "BAAI/bge-m3" | 嵌入模型名称 | 全部 retrieval 服务 |
| `topk` | int | 3 | 检索默认返回条数 | checks/ |
| `must_match_threshold` | float | 0.45 | 地点必须匹配阈值 | checks/location.py |
| `optional_match_threshold` | float | 0.45 | 地点可选匹配阈值 | checks/location.py |
| `default_cycle` | str | "12个月" | 校准周期兜底值 | checks/cycle.py |
| `use_llm_verification` | bool | True | 启用 LLM 完整性检查 | checks/integrity.py |
| `use_llm_location_check` | bool | True | 启用 LLM 地点检查 | checks/location.py |

---

## 十、RAG 实时更新 — 当前缺失，待建设

### 10.1 现状确认

经过全面搜索，代码库中：

- **没有任何增量向量库同步机制**
- **没有任何**以 `sync`、`incremental`、`update` 命名的文件或函数
- `VectorDatabase.add_documents()` 在持久模式下**直接抛异常**
- `_fallback_cache`（词法降级的缓存）**永不失效**
- 所有建库脚本都是一次性运行后就弃用

### 10.2 建议的增量更新架构

```
知识源更新 (Excel/TXT/API 变更)
    │
    ▼
同步触发器 (API 端点 / 定时任务 / 文件监控)
    │
    ▼
变更检测器
    ├─ 读取当前 source_hash（存储在 Chroma metadata 中）
    ├─ 对新数据计算 source_hash
    ├─ 识别: 新增 / 修改 / 删除
    └─ 生成变更集 (ChangeSet)
    │
    ▼
增量索引器
    ├─ 仅对新增/修改的记录重新生成 embedding
    ├─ 记录  record_id 用于 upsert
    ├─ 删除: 按 record_id 从集合中删除
    └─ 写入暂存 Chroma 集合
    │
    ▼
校验器
    ├─ 条目数校验（新版本 vs 预期）
    ├─ 字段完整性校验（随机抽样）
    └─ 抽样检索校验（关键查询的 top-1 是否符合预期）
    │
    ▼
版本切换器
    ├─ 原子切换 active_version（更新 metadata/kb_version）
    ├─ 清理旧 fallback 缓存（_fallback_cache = None）
    └─ 记录同步日志（时间、变更数、版本号、结果）
    │
    ▼
错误处理 (校验失败时)
    ├─ 记录失败原因
    ├─ 回滚到上一个 active_version
    └─ 发出告警
```

### 10.3 需要新增/修改的文件

| 文件 | 操作 | 说明 |
|------|------|------|
| `retrieval/sync/` | **新建** | 新目录：同步管道 |
| `retrieval/sync/__init__.py` | 新建 | 包入口 |
| `retrieval/sync/change_detector.py` | 新建 | `source_hash` 变更检测（支持 Excel、TXT 源） |
| `retrieval/sync/incremental_indexer.py` | 新建 | 选择性 embedding 生成 + Chroma upsert/delete |
| `retrieval/sync/version_manager.py` | 新建 | 暂存集合 + 校验 + active_version 原子切换 |
| `retrieval/sync/sync_api.py` | 新建 | 对外暴露的同步 API（FastAPI 端点可调用） |
| `core/vector_db.py` | **改造** | 放开持久模式写入限制，添加版本切换接口 |
| `utils/config.py` | 扩展 | 新增同步配置项（sync_enabled、sync_interval、kb_version 等） |

---

## 十一、当前实现与规范文档的差距分析

### 11.1 检索层差距（你最优先解决的问题）

| 规范要求 | 当前实现 | 影响 | 修改量 |
|---------|---------|------|--------|
| 检索返回 `RetrievalResponse` | 返回 `List[Document]` | 调用方无法获取 `diagnostic.code` | 中 |
| 按 `diagnostic.code` 分支 | 按 `len(hits)` 判断 | 系统异常可能误判为 FAIL | 中 |
| `kb_version` 追溯 | 不存在 | 报告无法追溯知识库版本 | 小 |
| `source`、`score/distance` 到报告 | 元数据不完整 | 报告缺乏可追溯性 | 中 |
| 词法降级标记 `fallback_used` | 无通知 | 调用方不知降级发生 | 小 |
| 系统异常 vs 业务数据不足区分 | 未区分 | DB_MISSING 和 LOW_SIMILARITY 混为一谈 | 中 |

### 11.2 核验层差距

| 规范要求 | 当前实现 | 影响 | 修改量 |
|---------|---------|------|--------|
| 系统异常→ERROR | 无诊断码 | 可能判 FAIL | 中 |
| 无匹配/低相似度→REVIEW | 无诊断码 | 无条件判 REVIEW | 中 |
| `policy_fallback` 标记 | cycle.py 默认值无标记 | 默认周期伪装为知识库命中 | **小** |
| 报告含 `kb_version`、`diagnostic.code` | 不包含 | 无法追溯 | 中 |
| DB 异常不得落入业务不合格 | 无保护 | 最大风险 | 中 |

### 11.3 Graph 节点层差距

**基本符合规范要求。** 节点只做编排、状态传递和异常收敛，不承载业务判定。不需要修改。

### 11.4 向量库构建层差距

| 规范要求 | 当前实现 | 影响 | 修改量 |
|---------|---------|------|--------|
| 增量同步 | ❌ 一次性全量构建 | 知识更新需重建整个库 | **大** |
| 版本切换 | ❌ 不存在 | 更新期间查询读到不一致状态 | **大** |
| 删除传播 | ❌ 不存在 | 删除操作不安全 | **大** |
| 缓存失效 | ❌ 不存在 | 降级路径(`_fallback_cache`)返回旧数据 | **中** |

---

## 十二、修改路线图建议

按优先级从高到低排列。**Phase 1-3 是 P0/P1，Phase 4-5 是 P2。**

### Phase 1：检索契约统一（P0，高优先级）

**目标：** 所有检索服务返回 `RetrievalResponse`，下游按 `diagnostic.code` 分支。

```
修改文件:
  [retrieval/temperature.py](langchain_app/retrieval/temperature.py)     search_xxx 改为返回 RetrievalResponse
  [retrieval/address.py](langchain_app/retrieval/address.py)             同上
  [retrieval/cycle.py](langchain_app/retrieval/cycle.py)                同上（需要处理双库+fallback诊断码）
  [retrieval/cnas.py](langchain_app/retrieval/cnas.py)                  同上
  [retrieval/__init__.py](langchain_app/retrieval/__init__.py)          更新导出

  适配调用方:
  [checks/environment.py](langchain_app/checks/environment.py)          适配 RetrievalResponse
  [checks/location.py](langchain_app/checks/location.py)                同上
  [checks/cycle.py](langchain_app/checks/cycle.py)                      同上

核心改动说明:
  - TemperatureRetrievalService.search_temperature_requirements()
    不再返回 List[Document]，而是:
    def search_temperature_requirements(...) -> RetrievalResponse:
        try:
            docs = self.db.similarity_search(query, k)
            code = OK if docs else LOW_SIMILARITY
        except Exception as e:
            docs = []
            code = UNEXPECTED_ERROR
        return response_from_documents(query, docs, db_dir=self.db_dir,
                                       collection=self.collection_name, topk=k,
                                       diagnostic=Diagnostic(code=code, message=...))
```

### Phase 2：诊断码正确分支（P1）

**目标：** 核验模块根据 `diagnostic.code` 正确分支。

```
修改文件:
  [checks/environment.py](langchain_app/checks/environment.py)
  [checks/location.py](langchain_app/checks/location.py)
  [checks/cycle.py](langchain_app/checks/cycle.py)

分支规则:
  response.diagnostic.code:
    ├─ OK             → 正常核验（有候选，按证据判定）
    ├─ NO_SAME_BASIS  → REVIEW / kb_coverage_gap
    ├─ LOW_SIMILARITY → REVIEW / low_similarity
    ├─ EMPTY_COLLECTION → REVIEW / kb_coverage_gap
    ├─ METADATA_INCOMPLETE → REVIEW / kb_coverage_gap
    └─ is_system_error → ERROR（DB_MISSING/COLLECTION_MISSING/EMBEDDING_UNAVAILABLE/UNEXPECTED_ERROR）
```

### Phase 3：周期核验 policy_fallback（P1，改动最小）

**目标：** 默认周期标记 `policy_fallback` + `REVIEW`。

```
修改文件:
  [checks/cycle.py](langchain_app/checks/cycle.py)

改动点:
  - 当使用 cfg.default_cycle 兜底时，在报告中显式标记
    "policy_fallback: true" 或 "[政策兜底]"
  - 判定状态设为 REVIEW 而不是 PASS
```

### Phase 4：建设知识库增量同步（P2）

**目标：** 实现完整的增量同步管道。参见第十章的建议架构。

```
新建:
  [retrieval/sync/](langchain_app/retrieval/sync/)     # 新目录
  ├── __init__.py
  ├── change_detector.py         # source_hash 变更检测
  ├── incremental_indexer.py     # 选择性 embedding 生成
  ├── version_manager.py         # 暂存 + 校验 + 版本切换
  └── sync_api.py               # 同步触发 API

改造:
  [core/vector_db.py](langchain_app/core/vector_db.py)      # 放开持久模式写入
  [utils/config.py](langchain_app/utils/config.py)          # 新增同步配置
```

### Phase 5：报告追溯性增强（P2）

**目标：** 每个基础核验报告包含 `kb_version`、`source`、`score/distance`、`diagnostic.code`。

```
修改文件:
  [checks/environment.py](langchain_app/checks/environment.py)
  [checks/location.py](langchain_app/checks/location.py)
  [checks/cycle.py](langchain_app/checks/cycle.py)
```

---

## 附录：文件快速索引

| 文件路径 | 行数 | 你的角色 | 说明 |
|---------|------|---------|------|
| [langchain_app/retrieval/types.py](langchain_app/retrieval/types.py) | 217 | ✅ 所有 | 检索契约，9种诊断码 |
| [langchain_app/retrieval/temperature.py](langchain_app/retrieval/temperature.py) | 123 | ✅ 所有 | 温度检索服务（需改造契约） |
| [langchain_app/retrieval/address.py](langchain_app/retrieval/address.py) | ~120 | ✅ 所有 | 地址检索服务（需改造契约） |
| [langchain_app/retrieval/cycle.py](langchain_app/retrieval/cycle.py) | ~200 | ✅ 所有 | 周期检索服务（双库+降级） |
| [langchain_app/retrieval/cnas.py](langchain_app/retrieval/cnas.py) | ~150 | ✅ 所有 | CNAS 检索服务 |
| [langchain_app/retrieval/__init__.py](langchain_app/retrieval/__init__.py) | ~50 | ✅ 所有 | 统一导出 |
| [langchain_app/core/vector_db.py](langchain_app/core/vector_db.py) | 380 | ✅ 所有 | Chroma 封装（只读/双路径搜索） |
| [langchain_app/checks/environment.py](langchain_app/checks/environment.py) | ~300 | ✅ 所有 | 温度核验主逻辑 |
| [langchain_app/checks/location.py](langchain_app/checks/location.py) | ~400 | ✅ 所有 | 地点核验主逻辑 |
| [langchain_app/checks/cycle.py](langchain_app/checks/cycle.py) | ~350 | ✅ 所有 | 周期核验主逻辑 |
| [langchain_app/checks/integrity.py](langchain_app/checks/integrity.py) | ~200 | 👀 参考 | 完整性核验（触发 should_stop） |
| [langchain_app/graph/nodes/environment_check.py](langchain_app/graph/nodes/environment_check.py) | 41 | 👀 参考 | 环境核验 Graph 节点 |
| [langchain_app/graph/nodes/location_check.py](langchain_app/graph/nodes/location_check.py) | 41 | 👀 参考 | 地点核验 Graph 节点 |
| [langchain_app/graph/nodes/cycle_check.py](langchain_app/graph/nodes/cycle_check.py) | 41 | 👀 参考 | 周期核验 Graph 节点 |
| [langchain_app/graph/routers.py](langchain_app/graph/routers.py) | 133 | 👀 参考 | 条件路由 |
| [langchain_app/graph/state.py](langchain_app/graph/state.py) | ~150 | 👀 参考 | VerificationState |
| [langchain_app/graph/verification_graph.py](langchain_app/graph/verification_graph.py) | ~150 | 👀 参考 | 图编译与运行 |
| [langchain_app/utils/config.py](langchain_app/utils/config.py) | 343 | ✅ 配置 | 所有配置字段 |
| [langchain_app/core/llm_client.py](langchain_app/core/llm_client.py) | 327 | 👀 参考 | LLM 调用封装 |
| [scripts_by_part/03_vector_db_builders/](scripts_by_part/03_vector_db_builders/) | 6脚本 | ✅ 需改造 | 一次性建库→增量同步 |

> **图例：** ✅ 所有 = 你拥有/直接负责；👀 参考 = 相关但非直接拥有

---

## 核心结论

1. **检索契约层（`types.py`）定义优秀**，但未被检索服务使用——统一返回 `RetrievalResponse` 是最高优先级的改造，改动量中等、影响面大、收益高。

2. **`VectorDatabase` 在持久模式下只读**——要支持增量同步必须改造写入路径。这是 Phase 4 的工作。

3. **建库脚本全是一次性脚本**——需要重新设计为支持增量同步的生产级管道。从中可以复用的有：CNAS 文本解析器、Excel 数据读取逻辑、MD5 稳定 ID 生成方案。

4. **核验层没有按照 `diagnostic.code` 分支**——系统异常可能被误判为业务 FAIL。这是**最高风险**的问题：一个 DB 连接超时可能导致证书被标记为"不合格"。

5. **周期默认值缺少 `policy_fallback` 标记**——默认"12个月"如果出现在报告中，无法区分是知识库真实匹配还是政策兜底。这是**最容易修复**的问题（改动量最小）。

6. **增量同步是完全新建的工作**——从架构设计到代码实现都没有。建议先做 Phase 1-3（在现有架构上修复契约和诊断），再做 Phase 4（建设增量同步管道）。
