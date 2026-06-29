# 向量数据库建库脚本

这个目录集中存放旧版一次性建库脚本，用于构建或重建本地持久化的 Chroma 向量数据库。

当前 `langchain_app/` 主线主要通过 `langchain_app/retrieval/` 和 `langchain_app/core/vector_db.py` 读取这些向量库；主线暂时不负责建库。

## 脚本清单

| 脚本 | 目标数据库 | Collection |
| --- | --- | --- |
| `CNSA数据库搭建.py` | `vector_db/cnas_calibration` | `calibration_data` |
| `旧cnsa数据库搭建.py` | 旧版 CNAS / 兼容性建库 | `calibration_data` |
| `温度向量数据库搭建.py` | `vector_db/temperature` | `temperature_data` |
| `通用周期向量数据库搭建.py` | `vector_db/general_cycle` | `general_cycle_data` |
| `华为周期向量数据库搭建.py` | `vector_db/huawei_cycle` | `huawei_cycle_data` |
| `校准地点向量数据库搭建.py` | `vector_db/address` | `calibration_address` |

## 使用说明

- 这些脚本用于本地知识库索引重建和迁移参考。
- 主线代码不要直接 import 这里的脚本。
- 如果后续要把建库流程做成正式产品能力，应迁移到 `langchain_app` 下的服务模块，并补充测试。
- 建库脚本通常依赖本地 embedding 模型、原始知识库文件和 ChromaDB 目录，运行前需要先确认脚本里的路径配置。

