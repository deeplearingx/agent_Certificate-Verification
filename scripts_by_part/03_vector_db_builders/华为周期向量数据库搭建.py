import pandas as pd
import os
import time
import chromadb
import torch
from pathlib import Path
from typing import List, Dict, Any
from dotenv import load_dotenv

# 🔧 修改1：加载 .env 文件，确保环境变量（如 DEEPSEEK_API_KEY）可用
load_dotenv()

from llama_index.core import VectorStoreIndex, StorageContext, Settings, get_response_synthesizer
from llama_index.vector_stores.chroma import ChromaVectorStore
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.core.schema import TextNode
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.postprocessor import SentenceTransformerRerank
from llama_index.llms.openai_like import OpenAILike

# ---------------------
# 环境与设备
# ---------------------
device = "cuda" if torch.cuda.is_available() else "cpu"
print("当前设备：", device)

# =============================
#  配置
# =============================

# 🔧 修改2：用 Path(__file__).parent 推导项目根目录，避免依赖脚本启动时的工作目录
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class Config:
    # 🔧 修改2：路径全部基于项目根目录推导，不再使用 ./xxx 相对路径
    HUAWEI_EXCEL = str(_PROJECT_ROOT / "data" / "华为建议校准周期.xlsx")
    DB_DIR = str(_PROJECT_ROOT / "vector_db" / "huawei_cycle")
    EMBED_MODEL_PATH = str(_PROJECT_ROOT / "models")
    # RERANK_MODEL_PATH = r"D:\workspace\ai_learning\pythonProject\models\BAAI\bge-reranker-large"
    API_BASE = "https://api.deepseek.com/v1"
    # 🔧 修改1：load_dotenv() 已在文件顶部调用，这里能正确读到 .env 中的 DEEPSEEK_API_KEY
    API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
    TOP_K = 10
    RERANK_TOP_K = 5
    MIN_RERANK_SCORE = 0.0
    TEMPERATURE = 0.3


# =============================
# 模型初始化
# =============================
def init_models():
    """初始化 embedding / llm

    🔧 修改3：LLM 仅在交互查询时使用，建库不需要。
              将 LLM 初始化包裹 try-except，API Key 缺失时不会阻塞建库流程。
    """
    embed_model = HuggingFaceEmbedding(model_name=Config.EMBED_MODEL_PATH)

    llm = None
    if Config.API_KEY:
        try:
            llm = OpenAILike(
                model="deepseek-chat",
                api_base=Config.API_BASE,
                api_key=Config.API_KEY,
                context_window=128000,
                is_chat_model=True,
                is_function_calling_model=False,
                max_tokens=1024,
                temperature=Config.TEMPERATURE,
                top_p=0.7
            )
        except Exception as e:
            print(f"⚠️ LLM 初始化失败（不影响建库）：{e}")
    else:
        print("⚠️ 未检测到 DEEPSEEK_API_KEY，跳过 LLM 初始化（不影响建库）")

    # reranker = SentenceTransformerRerank(model=Config.RERANK_MODEL_PATH, top_n=Config.RERANK_TOP_K)

    Settings.embed_model = embed_model
    if llm is not None:
        Settings.llm = llm

    try:
        emb = embed_model.get_text_embedding("测试")
        print(f"✅ 嵌入模型加载成功，维度：{len(emb)}")
    except Exception as e:
        print(f"⚠️ 嵌入模型验证失败：{e}")

    return embed_model, llm

# =============================
# Excel 解析函数（增强版）
# =============================
def parse_huawei_cycle_excel(excel_path: str) -> List[Dict[str, Any]]:
    """
    解析“华为-建议校准周期.xlsx”
    优化：重点强调【型号规格】与【依据】字段，增强语义检索能力。
    """
    df = pd.read_excel(excel_path, dtype=str)
    df.fillna("", inplace=True)

    records = []
    for _, row in df.iterrows():
        rec = {col: str(row[col]) for col in df.columns}

        # 🌟 加强语义检索文本（型号 + 依据 + 建议周期）
        key_text = f"型号：{row.get('型号规格', '')}；依据：{row.get('依据', '')}；建议周期：{row.get('建议校准周期', '')}"
        full_text = "；".join([f"{k}：{v}" for k, v in rec.items() if v and k != '__text'])
        rec["__text"] = key_text + "；" + full_text

        records.append(rec)

    print(f"✅ 解析完成，共 {len(records)} 条记录。")
    return records


# =============================
# 构建节点
# =============================
def create_huawei_cycle_nodes(records: List[Dict[str, Any]]) -> List[TextNode]:
    nodes = []
    splitter = SentenceSplitter(chunk_size=512)
    for rec in records:
        text = rec.get("__text", "")
        if not text:
            text = "；".join([f"{k}：{v}" for k, v in rec.items() if v])
        for chunk in splitter.split_text(text):
            nodes.append(TextNode(text=chunk, metadata=rec))
    print(f"✅ 构建 {len(nodes)} 个文本节点。")
    return nodes


# =============================
# 初始化/加载 向量库
# =============================
def init_vector_store(nodes: List[TextNode], embed_model, db_dir: str, collection_name: str) -> VectorStoreIndex:
    Path(db_dir).mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=db_dir)
    collection = client.get_or_create_collection(collection_name)
    vector_store = ChromaVectorStore(chroma_collection=collection)
    storage_context = StorageContext.from_defaults(vector_store=vector_store)

    if collection.count() == 0:
        print(f"📥 数据库为空，正在构建索引...")
        index = VectorStoreIndex(nodes, storage_context=storage_context, embed_model=embed_model)
        index.storage_context.persist(persist_dir=db_dir)
        print(f"✅ 索引已建立完成：{db_dir}")
    else:
        print(f"📂 检测到已有索引（{db_dir}），直接加载。")
        index = VectorStoreIndex.from_vector_store(vector_store, embed_model=embed_model)
    return index


# =============================
# 主函数
# =============================
def main():
    print("🚀 启动【华为-校准周期向量数据库】增强版系统...\n")

    # ---------- 模型加载 ----------
    embed_model, llm = init_models()

    # ---------- Excel 解析 ----------
    if not Path(Config.HUAWEI_EXCEL).exists():
        print(f"❌ 未找到 Excel 文件：{Config.HUAWEI_EXCEL}")
        return

    records = parse_huawei_cycle_excel(Config.HUAWEI_EXCEL)
    nodes = create_huawei_cycle_nodes(records)

    # ---------- 构建/加载向量库 ----------
    index = init_vector_store(nodes, embed_model, Config.DB_DIR, "huawei_cycle_data")

    # ── 后置处理：创建 _active_pointer.json，兼容主线蓝绿切换 ──
    try:
        from _post_build import finalize_db
        finalize_db(db_dir=Config.DB_DIR, logical_name="huawei_cycle_data")
    except ImportError:
        print("⚠️ 未找到 _post_build.py，跳过蓝绿兼容处理")
    except Exception as e:
        print(f"⚠️ 后置处理失败（不影响建库）: {e}")

    retriever = index.as_retriever(similarity_top_k=Config.TOP_K)
    response_synthesizer = get_response_synthesizer(verbose=True)

    print("\n✅ 系统已就绪！输入检索内容（输入 q 退出）")

    while True:
        query = input("\n❓ 请输入检索内容：").strip()
        if not query:
            continue
        if query.lower() in ["q", "quit", "exit"]:
            print("👋 退出系统，再见！")
            break

        start_time = time.time()
        results = retriever.retrieve(query)

        if not results:
            print("⚠️ 未找到匹配内容。")
            continue

        print(f"🔍 检索到 {len(results)} 条候选结果。")

        # 无需重排序，直接使用原结果
        filtered = results

        if not filtered:
            print("⚠️ 没有高相关度结果。")
            continue

        print("\n📚 前 5 条检索结果：")
        for i, node in enumerate(filtered[:5], 1):
            print(f"\n🧩 Top {i} | 相似度：{getattr(node, 'score', 0):.3f}")
            print(node.text[:300] + "...")

        print(f"\n⏱️ 耗时 {time.time() - start_time:.2f}s\n")


if __name__ == "__main__":
    main()

