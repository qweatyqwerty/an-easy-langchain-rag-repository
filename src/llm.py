"""
src/llm.py - 大语言模型封装模块

职责：
    封装对智谱 AI (ZhipuAI) API 的调用，提供统一接口给 RAG Chain 使用。
    同时封装 Embedding 模型调用，用于文本向量化。

为什么这样设计：
    1. 解耦：上层业务代码不需要关心具体是哪个 LLM 提供商
    2. 可替换：以后要换成 DeepSeek、OpenAI 等，只需修改本文件
    3. 可复用：LLM 和 Embedding 实例只需要初始化一次
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.embeddings import Embeddings
from langchain_community.chat_models import ChatZhipuAI
from langchain_community.embeddings import ZhipuAIEmbeddings
import config


def get_llm() -> BaseChatModel:
    """
    获取 LLM（大语言模型）实例

    返回：
        BaseChatModel: LangChain 标准的聊天模型对象
                       可以直接用于 chain.invoke() 或 chain.stream()

    使用示例：
        >>> llm = get_llm()
        >>> response = llm.invoke("你好，请介绍一下自己")
        >>> print(response.content)
    """
    # ChatZhipuAI 是 LangChain 社区提供的智谱模型封装
    # 它会自动处理：请求构造、重试机制、错误处理等
    llm = ChatZhipuAI(
        zhipuai_api_key=config.ZHIPU_API_KEY,  # 从配置文件读取 API Key
        model=config.LLM_MODEL,                # 模型名称，如 "glm-4-flash"
        temperature=config.LLM_TEMPERATURE,    # 控制输出的随机性
        max_tokens=config.LLM_MAX_TOKENS,      # 最大输出长度
    )
    return llm


def get_embeddings() -> Embeddings:
    """
    获取 Embedding（文本向量化）模型实例

    作用：
        将任意长度的文本转换为固定维度的向量（如 2048 维的浮点数数组）
        向量化的目的是让计算机能"理解"文本的语义，从而进行相似度计算

    返回：
        Embeddings: LangChain 标准的 Embedding 对象

    使用示例：
        >>> embeddings = get_embeddings()
        >>> vector = embeddings.embed_query("这是一句话")
        >>> print(len(vector))  # 输出: 2048
    """
    embeddings = ZhipuAIEmbeddings(
        api_key=config.ZHIPU_API_KEY,
        model=config.EMBEDDING_MODEL,  # 如 "embedding-3"
    )
    return embeddings


# ==================== 快速测试 ====================
if __name__ == "__main__":

    # 直接运行本文件时，测试 LLM 和 Embedding 是否正常工作
    print("=== 测试 LLM 调用 ===")
    llm = get_llm()
    response = llm.invoke("你好，请用一句话介绍自己")
    print(f"模型回答: {response.content}")

    print("\n=== 测试 Embedding 调用 ===")
    embeddings = get_embeddings()
    vector = embeddings.embed_query("测试文本")
    print(f"向量维度: {len(vector)}")
    print(f"向量前5个值: {vector[:5]}")
