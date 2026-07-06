"""
src/retriever.py - 检索器模块

职责：
    封装向量检索逻辑，根据用户问题从向量数据库中召回最相关的文本块。

检索流程：
    用户问题 → Embedding 向量化 → 与数据库中所有向量计算相似度 → 返回 Top-K 最相似的文本

相似度计算：
    使用"余弦相似度"（Cosine Similarity）：
    - 两个向量方向越接近，相似度越高（值为 1 表示完全相同）
    - 完全不相关则接近 0 或 -1

检索器 vs 直接搜索：
    - 向量数据库的 similarity_search() 是底层 API
    - Retriever 是 LangChain 的标准抽象接口，可以被任何 Chain 复用
    - 通过 as_retriever() 转换后，统一接口更方便替换检索方式
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import List
from langchain_core.documents import Document
from langchain_chroma import Chroma
from src.vector_store import get_vector_store
import config


def get_retriever(vector_store: Chroma = None, top_k: int = None):
    """
    获取检索器（Retriever）

    参数：
        vector_store: 向量数据库实例
                      - 如果为 None，会自动加载默认路径的数据库
        top_k: 返回的最相似文档数量
               - 如果为 None，使用配置文件中的默认值

    返回：
        BaseRetriever: LangChain 标准的检索器对象
                       可以直接用于 chain 或手动调用 invoke()

    使用示例：
        >>> retriever = get_retriever()
        >>> docs = retriever.invoke("什么是 RAG？")
        >>> print(f"找到 {len(docs)} 个相关文档")
    """
    # 如果没有传入 vector_store，自动加载默认数据库
    if vector_store is None:
        vector_store = get_vector_store()

    # 确定召回数量
    k = top_k or config.RETRIEVER_TOP_K

    # as_retriever() 将向量数据库包装成 LangChain 标准检索器
    # search_type="similarity": 使用余弦相似度搜索
    # search_kwargs={"k": k}: 返回前 k 个最相似的结果
    retriever = vector_store.as_retriever(
        search_type="similarity",
        search_kwargs={"k": k},
    )

    return retriever


def retrieve_documents(query: str, vector_store: Chroma = None, top_k: int = None) -> List[Document]:
    """
    根据查询语句检索相关文档

    参数：
        query: 用户的自然语言问题，如 "什么是 LangChain？"
        vector_store: 向量数据库实例（可选）
        top_k: 返回结果数量（可选）

    返回：
        List[Document]: 召回的文档列表，按相似度从高到低排序

    完整流程：
        1. 将 query 通过 Embedding 模型转为向量
        2. 在向量数据库中找最相似的向量
        3. 返回对应的原始文本 + metadata
    """
    retriever = get_retriever(vector_store, top_k)
    documents = retriever.invoke(query)
    return documents


# ==================== 快速测试 ====================
if __name__ == "__main__":
    # 注意：运行此测试前，需要先执行 vector_store.py 的测试来准备数据
    try:
        docs = retrieve_documents("Python 是什么？", top_k=2)
        print(f"检索到 {len(docs)} 个相关文档:")
        for i, doc in enumerate(docs):
            print(f"[{i}] {doc.page_content}")
    except Exception as e:
        print(f"测试失败（可能需要先运行 vector_store.py 准备测试数据）: {e}")
