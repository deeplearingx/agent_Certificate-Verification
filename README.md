# AI 智能文档核验系统

本项目用于对校准证书 PDF 执行自动化核验，当前主线是 `langchain_app/` 下的 LangGraph/LangChain 版本。系统会把 PDF 解析为 Markdown 和 JSON，再依次进行完整性、环境条件、校准地点、校准周期、参数与不确定度核验，最后生成 Markdown 核验报告。

## 项目主链

```text
PDF
-> Markdown
-> JSON 结构化数据
-> 完整性核验
-> 环境条件核验
-> 校准地点核验
-> 校准周期核验
-> 参数与不确定度核验
-> 最终 Markdown 报告
```

LangGraph 节点顺序：

```text
parse_pdf
-> parse_json
-> integrity_check
-> environment_check
-> location_check
-> cycle_check
-> parameter_check
-> assemble_report
```

核心入口：

- `langchain_app/core/pipeline.py`：主流程入口，连接配置、LLM、Embedding 和 Graph。
- `langchain_app/graph/verification_graph.py`：LangGraph 主图。
- `langchain_app/graph/state.py`：全流程共享状态。
- `langchain_app/graph/nodes/`：各流程节点。

## 项目架构

```text
document-verification-master/
├── api/                           # FastAPI 服务层
├── main_pipeline.py               # CLI 单文件核验入口
├── pdf_md.py                      # PDF -> Markdown 兼容解析入口
├── md_parser_no_llm.py            # Markdown -> JSON 兼容解析入口
├── langchain_app/                 # 当前主线代码
│   ├── app.py                     # Streamlit UI（前后端一体）
│   ├── core/                      # Pipeline、LLM、Embedding、向量库、报告生成
│   ├── graph/                     # LangGraph 状态、节点、路由、主图
│   ├── services/                  # PDF/MD/JSON 解析服务
│   ├── retrieval/                 # RAG 检索服务
│   ├── checks/                    # 完整性、环境、地点、周期、参数核验
│   └── utils/                     # 配置、运行缓存、环境工具
├── tests/                         # 当前主线测试（按模块分组）
├── vector_db/                     # Chroma 向量数据库
├── models/                        # 本地嵌入模型或模型缓存
├── local_pdf/                     # 输入 PDF 或上传缓存
├── local_md/                      # Markdown 中间产物
├── local_json/                    # JSON 中间产物
├── final_reports/                 # 最终报告
├── reports/                       # 中间报告或历史报告
└── docs/                          # 项目文档
```

三类业务模块：

- 解析组：`langchain_app/services/`、`pdf_md.py`、`md_parser_no_llm.py`，负责 `PDF -> MD -> JSON`。
- RAG 组：`langchain_app/retrieval/`、`langchain_app/core/vector_db.py`、`langchain_app/core/embedding_loader.py`，负责知识库检索。
- 核验组：`langchain_app/checks/`、`langchain_app/graph/`、`langchain_app/core/pipeline.py`，负责核验规则、Graph 集成和最终报告口径。

更详细的分工和接口契约见：

- `docs/README.md`
- `docs/模块需求归纳.md`
- `docs/基础核验模块需求说明.md`
- `docs/参数核验模块需求说明.md`
- `docs/开发指南/模块代码地图.md` — PDF 解析、RAG、核验、Graph、报告等模块的代码地图与核心入口
- `docs/开发指南/主目录文件归类说明.md`
- `docs/开发指南/参数核验分层架构说明.md` — 参数核验分层架构与扩展契约
- `docs/开发指南/参数核验文档种类分类表.md` — 待核验文档（仪器）种类分类表
- `docs/开发指南/参数核验分工与开发指南.md`（含 `.docx`）— 按仪器类别分工与开发指南
- `docs/开发指南/新仪器规则开发规范.md` — 新仪器规则开发的完整步骤与示例

## 环境准备

推荐使用 GPU 运行环境 `docverify-gpu`（`D:\\conda_envs\\docverify-gpu`）。它已针对 Windows + RTX 40 系列完成 MinerU/lmdeploy 解析验收；旧的 `langchain` 环境保留用于兼容旧任务。

### 方式一：使用 GPU 环境（推荐）

```powershell
conda activate D:\conda_envs\docverify-gpu
D:\conda_envs\docverify-gpu\python.exe -m pytest -q --tb=short
```

Windows 首次安装环境：

```powershell
conda create -p D:\conda_envs\docverify-gpu python=3.11 -y
D:\conda_envs\docverify-gpu\python.exe -m pip install -r requirements.txt
```

如果某份 PDF 缺少 `local_md/<证书号>.md`，请通过项目的正式 MinerU 入口回填缓存：

```powershell
D:\conda_envs\docverify-gpu\python.exe scripts\backfill_pdf_md.py <PDF路径>
```

参数核验的目录级测试会把仍无法产出 Markdown 或参数表仅为图片的证书返回为 `REVIEW`；
不会将解析缺失错误判为 `FAIL`。

### 方式二：使用旧的兼容环境

```powershell
conda activate langchain
D:\conda_envs\langchain\python.exe -m pytest -q --tb=short
```

## 配置说明

配置入口在 `langchain_app/utils/config.py`，运行时通过 `.env` 或环境变量读取。

先复制示例配置：

```bash
cp .env.example .env
```

Windows PowerShell：

```powershell
Copy-Item .env.example .env
```

常用环境变量：

```text
DEEPSEEK_API_KEY=your-api-key
DEEPSEEK_API_BASE=https://api.deepseek.com/v1
DEEPSEEK_MODEL=deepseek-v4-flash
DEEPSEEK_TEMPERATURE=0.1
DEEPSEEK_MAX_TOKENS=2048

TOPK=50
BATCH_SIZE=5
MAX_WORKERS=5

EMBED_MODEL_PATH=./models
CNAS_DB_DIR=./vector_db/cnas_calibration
CNAS_PARSER_BACKEND=auto              # auto | pdfplumber | mineru
CNAS_ALLOW_MINERU_FALLBACK=1
CNAS_PARSE_CACHE_ENABLED=1
TEMPERATURE_DB_DIR=./vector_db/temperature
GENERAL_CYCLE_DB_DIR=./vector_db/general_cycle
HUAWEI_CYCLE_DB_DIR=./vector_db/huawei_cycle
ADDRESS_DB_DIR=./vector_db/address

LOCAL_PDF_DIR=./local_pdf
LOCAL_MD_DIR=./local_md
LOCAL_JSON_DIR=./local_json
FINAL_REPORTS_DIR=./final_reports
REPORTS_DIR=./reports
```

运行前建议确认以下目录存在或可自动创建：

- `local_pdf/`
- `local_md/`
- `local_json/`
- `final_reports/`
- `reports/`
- `vector_db/`
- `models/`

> 说明：`models/`（嵌入模型权重，约 GB 级）、`vector_db/`（Chroma 知识库）、`pdf/`、`local_*` 等
> 数据/产物目录**不纳入版本库**（见 `.gitignore`），需按下文「知识库构建」自行准备或下载。

## 知识库构建（首次部署必做）

参数/依据/周期/地点等核验依赖本地向量知识库。原始数据位于 `data/` 目录：

```text
data/
├── CNAS校准能力.xlsx              # CNAS 校准能力库
├── 通用建议校准周期.xlsx           # 通用建议校准周期库
├── 华为建议校准周期.xlsx           # 华为周期库
├── 温度要求.xlsx                  # 环境温度要求库
├── 校准地点.xlsx                  # 校准地点库
```

通过前端页面导入：

```bash
streamlit run langchain_app/app.py --server.port 8502
```

进入 **知识库同步管理** 页面，选择知识库类型并上传对应的 Excel 文件即可。
也可通过 API 接口 `/api/v1/knowledge-base/sync` 上传同步。
  └── 校准地点向量数据库搭建.py            # 校准地点库
（已删除，功能由 langchain_app/services/cnas_parser.py 替代）
  ├── md_to_cnas_txt.py
  └── html_table_to_txt_full.py
```

步骤：

1. 准备本地嵌入模型到 `EMBED_MODEL_PATH`（默认 `./models`）。
2. 通过前端页面 **知识库同步管理** 上传 `data/` 目录中的 Excel 文件入库。
   或调用 API `POST /api/v1/knowledge-base/sync` 同步。
3. 确认 `.env` 中各 `*_DB_DIR` 指向生成的向量库目录。

## 运行方式

### 1. 命令行核验单个 PDF

```bash
python main_pipeline.py local_pdf/sample.pdf
```

输出报告默认写入：

```text
final_reports/Report_<pdf_stem>.md
```

### 2. 启动 FastAPI 后端

在项目根目录打开第一个终端，激活已安装项目依赖的 conda 环境。本机可使用 `cer-ver`：

```bash
conda activate cer-ver
python -m uvicorn api.app:APP --host 127.0.0.1 --port 8000
```

保持终端运行，可访问 `http://127.0.0.1:8000/api/v1/health` 检查后端状态。首次启动前，请按 `.env.example` 准备项目根目录的 `.env` 及所需模型、知识库文件。

主要接口：

- `GET /api/v1/health`：健康检查。
- `POST /api/v1/tasks/verify`：提交 PDF 核验任务。
- `GET /api/v1/tasks/{task_id}`：查询任务状态。
- `POST /api/v1/tasks/{task_id}/cancel`：取消任务。
- `GET /api/v1/tasks/{task_id}/report`：获取报告。

### 3. 运行 React 工作台（推荐）

后端运行后，在项目根目录打开第二个终端：

```bash
cd frontend
npm ci
npm run dev
```

`npm ci` 只需在首次安装或依赖锁文件更新后执行；平时只运行 `npm run dev`。打开 `http://localhost:5190`。前端固定使用 5190，端口被占用时会报错，不会自动切换到其他端口。开发服务器将 `/api` 请求转发到 `http://127.0.0.1:8000`。生产环境可使用 `docker compose -f docker-compose.prod.yml up --build`，由 Nginx 提供 React 页面并转发 API。

任务上传页的“核验设置”可选择服务端默认配置，或填写 DeepSeek、阿里云百炼、智谱 GLM、硅基流动的 API Key 与模型名称。百炼使用业务空间专用接口时可填写对应地址。温度、检索 Top K 和最大输出 Token 继续使用服务端默认值。提供商配置保存在 `.runtime/model_settings.json`，API Key 加密存储，浏览器只会收到是否已保存的状态；本机生成的加密密钥位于 `.runtime/model_settings.key`。这两个文件需一起保留，重启后端或刷新页面后才能继续使用已保存的密钥。生产环境可设置 `MODEL_SETTINGS_ENCRYPTION_KEY` 代替本机密钥文件，并应限制 `.runtime` 目录的本机访问权限。任务记录不保存 API Key。当前服务没有登录鉴权，能访问任务接口的人可以使用已保存的提供商密钥发起核验。部署本次代码后需重启后端服务。

工作台包含数据总览、上传与任务、证书记录、证书详情和知识库同步。任务、五项核验原始结果与报告元数据保存在 `local_pdf/tasks.sqlite3`，上传的 PDF 与报告仍保存在原有数据目录。总览在一个页面显示核验结论、需关注证书画像、每日趋势、仪器类别与核验项、参数点数与处理耗时，以及依据库状态；画像中的每份证书只归入一个主要问题类别。当前五项结果仍由 Markdown 中的明确状态标记保守归类；无法可靠归类的记录单列为“待归类”，不会把“任务完成”直接显示为“证书通过”。历史文件若未经过新版任务接口，不会自动进入分析库。证书原文的逐项 PDF 坐标定位尚未提供。

新增接口：`GET /api/v1/tasks`、`GET /api/v1/analytics?start=YYYY-MM-DD&end=YYYY-MM-DD&instrument=...`、`GET /api/v1/overview`、`GET /api/v1/tasks/{task_id}/pdf`、`GET /api/v1/tasks/{task_id}/checks`、`POST /api/v1/tasks/{task_id}/review`、`GET /api/v1/tasks/{task_id}/reviews`、`GET /api/v1/knowledge-base/status`。人工处理记录包含填写的处理人、理由和时间；当前没有登录鉴权，处理人字段不能替代可信身份审计。

知识库页面提供四类 Excel 增量同步，以及 CNAS PDF 的两步入库：先调用 `POST /api/v1/knowledge-base/cnas/parse` 上传并预览结构化结果，再调用 `POST /api/v1/knowledge-base/cnas/sync` 确认同步。解析中间文件保存在配置的 CNAS 中间文件目录，提交同步时会验证格式、溯源和解析器版本；同一解析任务不能重复同步。知识库状态与检索诊断分别由 `GET /api/v1/knowledge-base/status` 和 `GET /api/v1/knowledge-base/search` 提供。

### 4. 直接运行旧版 Streamlit UI

```bash
streamlit run langchain_app/app.py --server.port 8502
```

`langchain_app/app.py` 是前后端一体的 Streamlit 应用，直接加载模型和核验流程，
无需额外启动后端。

### 5. Docker 运行

本地 compose：

```bash
docker compose up --build
```

生产风格 compose：

```bash
docker compose -f docker-compose.prod.yml up --build
```

## 测试方式

默认测试已经通过 `pytest.ini` 收口：

- 默认只运行当前主线测试。
- `tests/parameter/legacy/` 默认不收集。
- `integration` 标记测试默认不运行，避免无 API Key 或外部服务不可用时失败。

运行默认测试：

```bash
python -m pytest -q --tb=short
```

在本机 conda `langchain` 环境中运行：

```powershell
D:\conda_envs\langchain\python.exe -m pytest -q --tb=short
```

只跑 Graph 和架构烟测：

```bash
python -m pytest tests/core -q
```

运行需要真实 API Key 的集成测试：

```bash
python -m pytest -m integration
```

当前整理后的默认测试状态：

```text
464 passed, 5 deselected, 2 xfailed, 1 warning, 8 subtests passed
```

其中两个 `xfail` 是保留的待确认规则点：

- 旧 golden fixture 与当前解析 schema 的精确比对不一致。
- 信号质量频率列是否应进入 `condition_axis` 待解析组和核验组确认。

## 输入输出契约

### 解析输出

解析组至少需要产出：

```text
local_md/<pdf_stem>.md
local_json/<pdf_stem>.json
```

JSON 顶层应包含：

```json
{
  "__parameter_contract_schema_version": 2,
  "__md_parser_pipeline_signature": "string",
  "__parse_provenance": {
    "cache_schema_version": 1,
    "source_pdf": {"name": "sample.pdf", "sha256": "string", "size": 0},
    "source_md": {"name": "sample.md", "sha256": "string", "size": 0},
    "parser": {
      "version": "string",
      "pipeline_signature": "string",
      "parameter_contract_schema_version": 2
    },
    "parser_config": {
      "llm_fallback_active": false,
      "llm_model": ""
    },
    "generated_at": "ISO-8601 UTC"
  },
  "properties": {
    "证书列表": {
      "items": {
        "properties": {
          "CNAS": "是/否/未知",
          "证书编号": "string",
          "仪器名称": "string",
          "校准依据": ["JJG/JJF/GJB ..."],
          "依据参数_中间数据": []
        }
      }
    }
  }
}
```

参数核验重点依赖：

- `__normalized_fields`
- `__parameter_contract`
- `__parser_meta`
- `数据明细`

参数核验已经新增 profile 层，用于后续按仪器/规程拆分特殊规则：

- `langchain_app/checks/parameter/profiles/`
- `docs/开发指南/参数核验分层架构说明.md`

### RAG 返回字段

RAG 组返回结果应包含：

```json
{
  "document": "原始或片段文本",
  "metadata": {
    "file_code": "JJF/JJG/GJB ...",
    "standard_name": "规程名称",
    "instrument_name": "仪器名称",
    "measured": "被测量",
    "measure_range_text": "测量范围",
    "uncertainty": "不确定度"
  },
  "distance": 0.0,
  "score": 1.0,
  "collection": "collection_name",
  "source": "vector_db/..."
}
```

检索失败时应返回可诊断原因，例如知识库不存在、集合为空、embedding 加载失败、相似度不足，而不是只返回空列表。

### 核验报告状态

所有核验模块统一使用：

| 状态 | 含义 |
| --- | --- |
| PASS | 证书内容满足规则 |
| FAIL | 证书内容明确不满足规则 |
| REVIEW | 信息不足、知识库缺项或规则无法自动判定，需要人工复核 |
| ERROR | 系统、配置、解析或知识库异常，当前结果不可作为业务结论 |

## 历史代码与归档

当前主线代码只看 `langchain_app/`。

旧版模块和旧实验代码已归档清理，不再随仓库维护。

- `无关/`

旧测试归档在：

- `tests/parameter/legacy/`

原则：

- 默认不从 `无关/` import。
- 默认不运行 `tests/parameter/legacy/`。
- 旧逻辑如需继续使用，先迁移到 `langchain_app/` 对应模块，再补当前主线测试。

## 开发建议

- 解析组改 JSON 字段前，先同步字段契约。
- RAG 组改 metadata 或检索返回字段前，先同步核验组。
- 核验组改 PASS/FAIL/REVIEW/ERROR 规则前，补对应测试或样例。
- 不按人员拆代码目录，继续按 `services/`、`retrieval/`、`checks/`、`graph/` 分层维护。
- 根目录保留启动入口和兼容入口，业务代码优先放入 `langchain_app/`。
