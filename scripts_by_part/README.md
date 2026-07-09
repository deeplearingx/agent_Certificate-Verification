# scripts_by_part

这个目录用于按项目职责归档旧版脚本。这里的脚本主要用于阅读、对比、一次性重建数据或迁移参考；当前项目主线仍然是 `langchain_app/`。

主线代码不要直接 import 这个目录下的脚本。如果某段逻辑需要进入正式流程，应迁移到对应的 `langchain_app/` 模块，并补充测试。

## 目录说明

| 目录 | 内容 | 当前归属 |
| --- | --- | --- |
| `02_parsing_legacy/` | 早期 PDF 解析、PDF 识别、PDF 到向量库实验脚本 | 解析组 |
| `03_vector_db_builders/` | CNAS、温度、地址、周期等 Chroma/向量数据库建库脚本 | RAG 组 |
| `03_rag_kb_legacy/` | 旧版向量检索、依据检索、仪器名称检索实验脚本 | RAG 组 |
| `04_verification_legacy/` | 早期完整性、依据、环境、地点、周期等核验脚本 | 核验组 |

## 主线替代位置

| 旧版能力 | 主线位置 |
| --- | --- |
| PDF / Markdown / JSON 解析 | `langchain_app/services/` |
| RAG 与向量检索 | `langchain_app/retrieval/`, `langchain_app/core/vector_db.py` |
| 核验规则 | `langchain_app/checks/` |
| LangGraph 编排 | `langchain_app/graph/` |

