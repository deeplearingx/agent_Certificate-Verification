# RAG 与基础核验工作进展报告

> **负责人：** RAG 与基础核验负责人
> **报告日期：** 2026-07-15
> **参考文档：** 文档核验系统任务分工与代码开发规范.docx V1.0

---

## 一、工作概述

依据《文档核验系统任务分工与代码开发规范 V1.0》，本方向负责以下核心职责：

1. **知识库系统建设**：向量数据库封装、知识库增量同步管道、版本切换与缓存管理
2. **统一检索契约**：RetrievalResponse + DiagnosticCode 诊断体系
3. **基础核验模块**：温度核验、周期核验、校准地点核验

当前代码范围为 `core/vector_db.py`、`retrieval/` 目录、`checks/environment.py`、`checks/location.py`、`checks/cycle.py`。

---

## 二、已完成工作

### 2.1 向量数据库封装（core/vector_db.py）

| 功能 | 状态 | 说明 |
|------|------|------|
| Chroma 持久化集合封装 | ✅ 完成 | 支持 persist_directory 持久化和内存两种模式 |
| 向量相似度搜索 | ✅ 完成 | 支持 filter_condition 过滤 |
| 词法降级搜索 | ✅ 完成 | embedding 不可用时自动回退到词法匹配 |
| upsert/delete/count/clear | ✅ 完成 | 支持增量写入、删除、计数和清空 |
| 嵌入模型自适应构建 | ✅ 完成 | HuggingFaceEmbeddings → SentenceTransformer 两级兜底 |
| 缓存失效接口 | ✅ 完成 | invalidate_cache() 清除词法降级缓存 |

### 2.2 统一检索契约（retrieval/types.py）

| 功能 | 状态 | 说明 |
|------|------|------|
| RetrievalResponse 数据结构 | ✅ 完成 | 含 query、hits、diagnostic、db_dir、collection、topk、schema_version |
| RetrievalHit 单条命中结构 | ✅ 完成 | 含 page_content、metadata、distance 属性 |
| DiagnosticCode 诊断码枚举 | ✅ 完成 | OK、DB_MISSING、COLLECTION_MISSING、EMPTY_COLLECTION、EMBEDDING_UNAVAILABLE、LOW_SIMILARITY、NO_SAME_BASIS、METADATA_INCOMPLETE、UNEXPECTED_ERROR |
| Diagnostic 诊断信息 | ✅ 完成 | 含 code、message、fallback_used，含 is_system_error/is_ok 快捷判断 |
| schema_version 版本字段 | ✅ 完成 | CURRENT_SCHEMA_VERSION = "1.0" |
| 旧格式兼容桥接函数 | ✅ 完成 | hit_from_legacy_dict、response_from_legacy_dicts 等 |

### 2.3 检索服务实现（retrieval/）

| 服务 | 文件 | 状态 | 说明 |
|------|------|------|------|
| 温度检索服务 | temperature.py | ✅ 完成 | 基于仪器名称+依据号搜索，使用 RetrievalResponse，含 DB_MISSING/EMPTY_COLLECTION/LOW_SIMILARITY/METADATA_INCOMPLETE 诊断 |
| 周期检索服务 | cycle.py | ✅ 完成 | 通用数据库 + 华为数据库双库检索，含词法降级 fallback，向量异常时自动降级 |
| 地址检索服务 | address.py | ✅ 完成 | 基于地址文本搜索，含 METADATA_INCOMPLETE 诊断 |
| CNAS 检索服务 | cnas.py | ✅ 完成 | 支持 filter_condition，含 NO_SAME_BASIS 诊断（无同一依据条目） |
| 工厂函数 + 业务入口 | 各文件 | ✅ 完成 | 每个服务提供 create_xxx_retrieval_service 和 search_xxx_by_xxx 两层接口 |

### 2.4 知识库增量同步管道（retrieval/sync/）

| 模块 | 文件 | 状态 | 说明 |
|------|------|------|------|
| 变更检测 | change_detector.py | ✅ 完成 | source_hash (MD5) 计算，新增/修改/删除识别，record_id 生成（source_type \|\| source_file \|\| business_key） |
| 增量索引 | incremental_indexer.py | ✅ 完成 | 批量 upsert/delete，indexed_at/kb_version/schema_version 自动注入 |
| 版本管理 | version_manager.py | ✅ 完成 | _active_pointer.json 指针管理，校验（大量删除保护、抽样检索），同步日志持久化，旧集合清理 |
| 同步编排 | sync_api.py | ✅ 完成 | 蓝绿双集合原子切换编排器 run_sync()，支持 force_rebuild、CLI 入口、Excel 构建 |
| 版本指针解析 | version_manager.py | ✅ 完成 | resolve_active_collection 用于各检索服务，更新后无需重启即可读到新版本 |

### 2.5 温度环境核验（checks/environment.py）

| 功能 | 状态 | 说明 |
|------|------|------|
| 确定性范围比较 | ✅ 完成 | _parse_range 支持 "20±5"、"20～25"、"18℃～26℃" 等多种格式 |
| _check_value_in_range | ✅ 完成 | 确定性比较优先，明确超限 → FAIL，格式无法解析 → 降级 LLM |
| LLM 辅助判断 | ✅ 完成 | 仅确定性比较无法处理时调用 LLM |
| diagnostic.code 分支 | ✅ 完成 | is_system_error → ERROR 跳过，LOW_SIMILARITY → REVIEW |
| 报告追溯信息 | ✅ 完成 | 报告包含诊断码、知识库版本、检索来源、是否降级 |
| 认可组织过滤 | ✅ 完成 | 支持按 cfg.temperature_org 过滤（如"广州实验室"） |
| 三态判定 | ✅ 完成 | 全确定性通过 → PASS / 明确超限 → FAIL / 格式无法解析 → LLM 后 REVIEW |

### 2.6 周期核验（checks/cycle.py）

| 功能 | 状态 | 说明 |
|------|------|------|
| 三阶段检索顺序 | ✅ 完成 | 华为专库 → 通用周期库 → 政策默认值 |
| 政策兜底标记 | ✅ 完成 | policy_fallback=True + 报告中标记 **[政策兜底]** + REVIEW |
| 确定性周期比较 | ✅ 完成 | _extract_period_months 支持 "12个月"、"1年"、"6月"、"24个月" |
| LLM 降级判断 | ✅ 完成 | 确定性无法比较时降级 LLM |
| 日期逻辑核验 | ✅ 完成 | 接收日期与校准日期的先后顺序判断 |
| 内外页温湿度一致性 | ✅ 完成 | 证书外页与内页温湿度归一化后对比 |
| 检索诊断追溯 | ✅ 完成 | 诊断码、降级、来源集合/目录报告 |

### 2.7 校准地点核验（checks/location.py）

| 功能 | 状态 | 说明 |
|------|------|------|
| CNAS 限制标记识别 | ✅ 完成 | *（认可范围内）、△（限制范围）、▽（不在认可范围）、▼（不在认可范围） |
| *号判定与分流 | ✅ 完成 | 带*走宽松匹配（地址具体即可），不带*走严格匹配（必须命中地址库） |
| 地址包含匹配 | ✅ 完成 | 库内地址含于输入 or 输入含于库内地址 |
| 文档缺失处理 | ✅ 完成 | 校准地点为空 → REVIEW/source_field_gap |
| 知识库异常处理 | ✅ 完成 | 库不可用 → ERROR |
| 地址具体性 LLM 判断 | ✅ 完成 | 地址未命中库时调用 LLM 判断是否足够具体 |
| 地址具体性 Regex 判断 | ✅ 完成 | 房间号、楼栋、功能设施等正则匹配 |
| CNAS 仪器明细报告 | ✅ 完成 | 含仪器名称、限制标记、距离、依据号 |

### 2.8 知识库同步管理页面

| 功能 | 状态 | 说明 |
|------|------|------|
| Streamlit 页面 | ✅ 完成 | langchain_app/pages/知识库同步.py 存在 |

### 2.9 已完成的测试

| 测试文件 | 覆盖内容 | 状态 |
|----------|----------|------|
| tests/test_sync_change_detector.py | 变更检测（source_hash、新增/修改/删除识别） | ✅ 完成 |
| tests/test_sync_indexer.py | 增量索引（批量 upsert/delete） | ✅ 完成 |
| tests/test_sync_version_manager.py | 版本管理（校验、切换、同步日志） | ✅ 完成 |
| tests/test_sync_api.py | 同步编排（run_sync 全流程） | ✅ 完成 |
| tests/test_environment_check.py | 环境核验 | ✅ 完成 |

---

## 三、未完成/待处理工作

### 3.1 温度核验：依据号优先精确过滤

**规范要求（§4.4）：**
> "依据号优先精确过滤，仪器名称用于辅助召回"

**当前现状：**
search_temperature_requirements 将仪器名称和依据号简单拼接为一条查询字符串做向量相似度搜索，没有先做依据号的 metadata 精确过滤。

**影响等级：** 中等

**待办：**
- [ ] 在 TemperatureRetrievalService 中增加阶段一：用 Chroma 的 `$contains` 过滤器对 FILE_CODE 做精确匹配
- [ ] 精确匹配有结果时以仪器名做相似度排序
- [ ] 精确匹配无结果时回退到当前的全量向量搜索逻辑

### 3.2 地点核验：匹配顺序与规范不一致

**规范要求（§4.6）：**
> "先做地址标准化、精确和包含匹配，再使用向量检索"

**当前现状：**
先调向量检索（search_addresses），再对结果做子串匹配。规范要求的是先做精确/包含匹配，向量检索仅作为兜底。

**影响等级：** 中等

**待办：**
- [ ] 在 AddressRetrievalService 或 search_address_in_db 中增加精确匹配阶段
- [ ] 先对归一化后的地址做 Chroma `$contains` 过滤或子串匹配
- [ ] 精确匹配无结果时再降级到向量相似度搜索

### 3.3 地点核验：部分场景直接判 FAIL 不符合规范

**规范要求（§4.6 + §5.5）：**
> "FAIL 仅适用于证书明确违反规则且证据充分"
> "系统异常不得判业务 FAIL"

**当前现状：**
无 * 号且地址未命中库时直接返回 FAIL（location.py:478-490），未区分"地址库覆盖不全"和"证书地址确实不在范围内"。

**影响等级：** 中高

**待办：**
- [ ] 无 * 号地址未命中库时应输出 REVIEW 而非 FAIL（标注 kb_coverage_gap）
- [ ] 只有地址与知识库明确冲突时才判 FAIL

### 3.4 地点核验：CNAS 标记来源追溯不完整

**规范要求（§4.6）：**
> "必须保留标记来源页和解析证据"

**当前现状：**
代码从 CNAS 检索结果中提取仪器名称并识别标记，但 CNAS 检索结果来自向量数据库 metadata，这些 metadata 是由 PDF 解析组写入的。当前未验证 metadata 中是否包含 source_page、source_table、source_row 等来源信息。

**影响等级：** 低

**待办：**
- [ ] 与 PDF 解析组确认 CNAS 数据中是否包含 source_page 等来源字段
- [ ] 在报告中补充 CNAS 标记的来源追溯信息

### 3.5 周期核验：删除后词法缓存可能命中旧记录

**规范要求（§4.7）：**
> "旧记录删除后不能继续被词法 fallback 缓存命中"

**当前现状：**
VectorDatabase._fallback_cache 在 upsert/delete 时设置为 None，版本切换时也会 invalidate_cache()。但需要确认：
1. 在 run_sync 全流程中，版本切换成功后旧集合是否已从缓存中清除
2. 旧集合清理（clear_old_collection）后，新查询是否确实不会走到旧集合

**影响等级：** 中低

**待办：**
- [ ] 编写集成测试验证删除记录后词法降级不会返回已删除条目
- [ ] 确认版本切换原子性：指针更新后旧集合对查询不可见

### 3.6 周期核验：华为库检索异常时状态传递不完整

**规范要求（§4.5 + §5.5）：**
> "DB 异常为 ERROR"

**当前现状：**
华为库检索异常时（cycle.py:444-445），代码记录了 `_huawei_error`，然后继续查通用库。如果通用库也异常，最终结果只是打印诊断信息，没有将状态标记为 ERROR 并在概览中突出显示。

**影响等级：** 低

**待办：**
- [ ] 所有检索路径返回系统异常时，核验报告标题应标记为 [异常]
- [ ] ERROR 状态的核验结论应在报告顶部突出显示

### 3.7 测试覆盖严重不足

**规范要求（§4.7 完成定义）：**
> "自动化测试覆盖知识记录新增、修改和删除"

**当前现状：**
sync 模块和环境核验有测试，但以下核心模块 **完全没有自动化测试**：

| 缺失测试 | 影响 |
|----------|------|
| ❌ tests/test_location_check.py | 地点核验全流程无回归保护 |
| ❌ tests/test_cycle_check.py | 周期核验全流程无回归保护 |
| ❌ tests/test_temperature_retrieval.py | 温度检索服务独立测试 |
| ❌ tests/test_address_retrieval.py | 地址检索服务独立测试 |
| ❌ tests/test_cnas_retrieval.py | CNAS 检索服务独立测试 |

**影响等级：** **高**

**待办：**
- [ ] 编写 tests/test_temperature_retrieval.py（覆盖正常检索、DB_MISSING、EMPTY_COLLECTION、LOW_SIMILARITY）
- [ ] 编写 tests/test_address_retrieval.py（覆盖地址命中、未命中、异常）
- [ ] 编写 tests/test_cnas_retrieval.py（覆盖有依据/无依据/异常）
- [ ] 编写 tests/test_cycle_check.py（覆盖周期通过、不匹配、政策兜底、华为/通用分流）
- [ ] 编写 tests/test_location_check.py（覆盖带*/不带*、地址命中/未命中、CNAS 标记）

### 3.8 规范 P1 阶段里程碑

**规范要求：**
> P1 RAG 同步：迁移一次性建库逻辑；实现增量更新、版本切换和缓存失效。

同步管道的核心逻辑已经完成（change_detector + incremental_indexer + version_manager + run_sync），但：

- [ ] 需要验证与现有一次性建库脚本的迁移衔接
- [ ] 需要端到端集成测试覆盖新增/修改/删除三种场景
- [ ] 需要确认文档中提到的 "60 秒 SLA" 是否可达到

---

## 四、按规范阶段统计

| 阶段 | 内容 | 完成度 | 说明 |
|------|------|--------|------|
| P0 契约冻结 | RetrievalResponse、四态判定格式 | ✅ 约90% | 检索契约和诊断体系完整，待与三方确认 |
| P1 RAG 同步 | 增量更新、版本切换、缓存失效 | ✅ 约85% | 核心管道完成，需补充端到端测试和迁移验证 |
| P2 基础核验 | 温度、周期、地点统一接口和诊断口径 | ⚠️ 约75% | 接口已统一，但检索逻辑顺序和部分判级不符合规范 |

---

## 五、优先修复建议

按重要性排序：

1. **🔴 高优先级：补充测试覆盖（3.7）** — 核验模块无回归测试，改动风险大
2. **🔴 高优先级：地点核验判级修正（3.3）** — 地址未命中库应输出 REVIEW 而非 FAIL，否则可能产生误判
3. **🟡 中优先级：温度依据号精确过滤（3.1）** — 影响检索精确度
4. **🟡 中优先级：地点匹配顺序调整（3.2）** — 影响精确匹配优先于向量搜索的设计
5. **🟢 低优先级：缓存失效验证（3.5）、异常状态传递（3.6）、标记来源追溯（3.4）**
