# 校准证书智能核验系统 — 跨机迁移安装与使用指南

本文档用于将本系统部署到其他 **Windows** 或 **Linux / WSL** 电脑上，并完成环境检查与 Web 界面配置。

---

## 一、复制到新 PC 的目录清单

### 必须保留的目录与文件
1. **源代码与启动/安装脚本**：
   - 目录：`api/`、`langchain_app/`、`frontend/`、`scripts/`
   - 根目录核心文件：`pdf_md.py`、`md_parser_no_llm.py`、`.env.example`、`requirements.txt`、`install.ps1`、`install.bat`、`start.ps1`、`start.bat`、`install.sh`、`start.sh`
2. **本地 Embedding 模型**：`models/`（如果仅拷贝了 `bge-m3.rar`，`install.bat` 会尝试调用 `7z`/`unrar` 自动解压；若本机未装解压命令行，请手动解压到 `models/`，确保存在 `models/config.json` 与模型权重）
3. **5 类向量知识库**：`vector_db/`（包含 `cnas_calibration/`、`temperature/`、`general_cycle/`、`huawei_cycle/`、`address/`）
4. **原始业务标准表**：`data/`（含 `温度要求.xlsx`、`校准地点.xlsx`、`通用建议校准周期.xlsx`、`华为建议校准周期.xlsx` 等）

### 强烈建议一起复制（可免装 Node.js）
- `frontend/dist/`：安装脚本检测到 `frontend/dist/index.html` 已存在时，会直接复用预构建静态包，**目标机器无需安装 Node.js** 即可单端口启动完整页面。

### 可忽略不拷的目录（节省体积）
- `frontend/node_modules/`（仅在目标机器需要 `-RebuildFrontend` 重新编译前端时才需要）
- `.pytest_*`、`tmp/`、`backups/`、`local_pdf/`、`local_md/`、`local_json/`、`final_reports/`、`reports/`（除非需要迁移历史记录）
- `.env` 与 `.runtime/`（新机器将自动生成全新 `.env` 与加密密钥 `MODEL_SETTINGS_ENCRYPTION_KEY`）

---

## 二、Windows 一键安装与启动（支持完全零环境新 PC）

### 零环境自动引导说明
如果目标 Windows 电脑**完全没有安装 Conda 或 Python 3.11**：
- 在联网状态下，双击 **[install.bat](file:///./install.bat)** 时脚本会自动通过 `winget` 安装 **Python 3.11**（若无 `winget`，会自动下载官方 `python-3.11.9-amd64.exe` 静默安装到当前用户目录并加入 PATH），再创建项目独立 `.venv` 虚拟环境。
- 若未复制 `frontend/dist/` 且未安装 Node.js，脚本也会尝试通过 `winget` 自动安装 **Node.js LTS**；如果已复制 `frontend/dist/`，则完全不需要 Node.js。

### 方式 1：双击运行（推荐）
1. 将项目目录完整复制到目标 PC（例如 `C:\doc_verification\` 或 `D:\doc_verification\`，路径支持中文或非 D 盘机器，Windows 缓存默认使用 `D:\ai_cache` 或在无 D 盘时自动回退到项目 `.runtime\ai_cache`）。
2. 双击根目录下的 **[install.bat](file:///./install.bat)**，脚本会自动完成：
   - 探测现有 Conda / Python 3.11，缺失时自动引导安装 Python 3.11 并建 `.venv`
   - 自动探测 NVIDIA GPU（有 GPU 时安装 CUDA 12.6 版依赖，无 GPU 时自动切换纯 CPU 依赖）
   - 调用 `scripts/init_env.py` 初始化 `.env`（含 `EMBED_MODEL_PATH=./models`、`MINERU_MODEL_SOURCE=modelscope` 与独立 Fernet 加密密钥 `MODEL_SETTINGS_ENCRYPTION_KEY`）
   - 复用或构建前端生产包 `frontend/dist/`
   - 运行 `scripts/check_env.py` 输出环境诊断报告
3. 安装完成后，双击 **[start.bat](file:///./start.bat)** 即可单端口启动服务并自动打开浏览器 `http://127.0.0.1:8000/overview`。

### 方式 2：PowerShell 自定义参数安装
```powershell
# 预检当前机器环境（不改动任何文件或依赖）
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -CheckOnly

# 使用清华镜像加速安装纯 CPU 环境（venv）
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -EnvType venv -Mode cpu -PipIndex https://pypi.tuna.tsinghua.edu.cn/simple

# 若修改了 frontend 源码并需要重新构建前端
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -RebuildFrontend

# 若 8000 端口被占用，改用其他端口启动
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1 -Port 8010

# 启动开发双端口模式（后端 8000 + Vite 热更新 5190）
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1 -Dev
```

---

## 三、Linux / WSL 一键安装与启动

```bash
# 预检（需提前有 Conda 或 Python 3.10/3.11）
bash install.sh --check-only

# 自动检测 GPU/CPU 并安装（可使用 --pip-index 指定国内镜像）
bash install.sh --pip-index https://pypi.tuna.tsinghua.edu.cn/simple

# 单端口生产模式启动（默认 8000 端口同时提供前端与 API）
bash start.sh

# 或开发模式启动
bash start.sh --dev
```

---

## 四、首次打开后的 Web 配置向导

打开浏览器访问 `http://127.0.0.1:8000/workbench/settings`（开发模式为 `http://127.0.0.1:5190/workbench/settings`）：
1. **模型与 API 配置**：
   - 在「服务端默认 LLM 与推理参数」填写或更换默认 `DEEPSEEK_API_BASE`、`DEEPSEEK_MODEL` 与 `DEEPSEEK_API_KEY`，点击 **测试服务端连通性** 验证可用后保存（密钥只写不回显）。
   - 如需切换阿里云百炼、智谱 GLM 或硅基流动，可在左侧「多模型提供商切换」保存加密密钥并测试。
2. **核验规则与默认兜底**：
   - 按实际业务需要调整 `CNAS_EFFECTIVE_DATE_POLICY`（默认 `warn_only`）、`DEFAULT_FALLBACK_POLICY`（默认 `pass`）以及默认温湿度/周期阈值，保存后立即生效，无需重启后端。
3. **本地路径与存储目录**：
   - 核对 Embedding 模型路径、5 个向量库路径与缓存目录是否均显示 `已就绪`。
4. **本机部署诊断**：
   - 一键检查 Python、PyTorch/CUDA、MinerU、核心依赖包、5 个向量库文档数与前端产物状态。

---

## 五、联网要求与离线/内网迁移补充说明

1. **标准联网安装（推荐）**：
   - 需要访问 PyPI / 清华源（及 GPU 模式下的 `download.pytorch.org/whl/cu126`）安装 Python 依赖；
   - 首次解析 PDF 且本机无 MinerU 模型缓存时，MinerU 会自动从 `modelscope` 下载模型权重（可通过环境变量 `AI_CACHE_ROOT` 指定缓存目录，或在联网机下载完 `ai_cache\modelscope` 后整目录拷到目标机）；
   - 运行 LLM 核验需在网页「系统设置」配置可连通的 API Key（内网也可填写兼容 OpenAI 协议的本地 vLLM/Ollama 地址）。
2. **完全断网 / 严格内网环境**：
   - 提前在源机准备好：预构建 `frontend/dist/`、解压好的 `models/`、`vector_db/`、`ai_cache/modelscope/`（MinerU 模型），并提前安装好 Python 3.11 + `pip download` 离线 wheelhouse 包后再运行安装。
