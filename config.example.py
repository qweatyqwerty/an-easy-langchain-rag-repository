"""
config.py - 项目配置文件

⚠️  重要提示：
    本文件包含敏感信息（API Key），已加入 .gitignore，请勿提交到 Git！

使用说明：
    1. 从智谱 AI 开放平台 (https://open.bigmodel.cn) 申请 API Key
    2. 将下面的占位符替换为你的真实 API Key
    3. 其他参数（如模型名称、向量维度等）可根据需要调整
"""

# ==================== 智谱 AI API 配置 ====================

# 你的智谱 AI API Key（必填）
# 申请地址：https://open.bigmodel.cn/usercenter/apikeys
ZHIPU_API_KEY = ""

# 使用的大模型名称
# 可选值（按成本和效果排序）：
#   - "glm-4-flash"      : 免费，速度最快，适合学习和测试
#   - "glm-4-air"        : 性价比最高，适合生产环境
#   - "glm-4"            : 旗舰模型，效果最好但价格较高
#   - "glm-4-plus"       : 最新最强模型
LLM_MODEL = "glm-4-flash"

# 模型参数
LLM_TEMPERATURE = 0.7       # 创造性参数：0~1，越低越保守，越高越随机
LLM_MAX_TOKENS = 1024       # 单次回答最大 token 数

# ==================== Embedding 模型配置 ====================

# 智谱的 Embedding 模型（用于将文本转换为向量）
# "embedding-3" 是智谱最新的 Embedding 模型，效果较好
EMBEDDING_MODEL = "embedding-3"

# 向量维度（embedding-3 默认是 2048 维）
EMBEDDING_DIMENSION = 2048

# ==================== 文本切片配置 ====================

# 每个文本块（chunk）的最大字符数
# 经验值：中文 500~1000 字符，英文 1000~2000 字符
CHUNK_SIZE = 500

# 相邻文本块之间的重叠字符数
# 作用：保证上下文连贯性，避免关键信息被切分在两段
CHUNK_OVERLAP = 100

# ==================== 向量数据库配置 ====================

# ChromaDB 持久化存储路径
VECTOR_DB_PATH = "./data/vector_db"

# 检索时返回的最相似文档数量（Top-K）
RETRIEVER_TOP_K = 5

# ==================== Phase 5: 混合检索配置 ====================

# 是否启用混合检索（向量 + BM25）
ENABLE_HYBRID_RETRIEVAL = True

# 混合检索权重：向量检索 vs BM25
HYBRID_VECTOR_WEIGHT = 0.6
HYBRID_BM25_WEIGHT = 0.4

# 是否启用重排序
ENABLE_RERANK = True

# 是否启用查询重写
ENABLE_QUERY_REWRITE = True

# ==================== LangSmith 链路追踪配置 ====================

# LangSmith API Key（可选，用于链路追踪和调试）
# 申请地址：https://smith.langchain.com
LANGCHAIN_API_KEY = ""

# 是否启用 LangSmith 追踪
ENABLE_LANGSMITH = False

# 项目名称（在 LangSmith 中显示）
LANGCHAIN_PROJECT = "rag-knowledge-base"

# ==================== 应用配置 ====================

# Gradio 界面服务端口
GRADIO_PORT = 7860
