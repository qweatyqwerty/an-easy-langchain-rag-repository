"""
src/reranker.py - 重排序模块

职责：
    对初步检索召回的文档进行更精细的相关性排序，提升最终答案质量。

为什么需要重排序？
    1. 向量检索和 BM25 都是"粗排"，只能保证召回的文档大致相关
    2. 粗排可能召回一些边缘相关的文档，干扰 LLM 生成
    3. 重排序器可以深入理解 query 和 doc 的语义关系，做更精细的排序

实现方式：
    使用 LLM 作为重排序器，评估每个文档与用户问题的相关性分数。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import List
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from src.llm import get_llm
from src.utils import logger


def rerank_documents(query: str, documents: List[Document], top_k: int = 5) -> List[Document]:
    """
    使用 LLM 对文档进行重排序

    参数：
        query: 用户问题
        documents: 粗排召回的文档列表
        top_k: 最终返回的文档数量

    返回：
        重排序后的文档列表（按相关性从高到低）

    原理：
        让 LLM 评估每个文档与问题的相关性，给出 0-10 的分数，然后按分数排序
    """
    if not documents:
        return []

    if len(documents) <= top_k:
        return documents

    llm = get_llm()

    prompt = ChatPromptTemplate.from_messages([
        ("system", """你是一个文档相关性评估专家。请评估每个文档与用户问题的相关性，给出 0-10 的分数。

评分标准：
- 10分：文档直接、完整地回答了问题
- 7-9分：文档包含问题的关键信息，非常相关
- 4-6分：文档部分相关，包含一些有用信息
- 1-3分：文档边缘相关，信息价值有限
- 0分：完全不相关

输出格式（严格遵循）：
文档1: <分数>
文档2: <分数>
...

只输出分数，不要解释。"""),
        ("human", "用户问题: {query}\n\n文档列表:\n{docs}"),
    ])

    # 准备文档文本
    docs_text = "\n\n".join([
        f"文档{i+1}:\n{doc.page_content[:500]}"
        for i, doc in enumerate(documents)
    ])

    chain = prompt | llm
    try:
        response = chain.invoke({"query": query, "docs": docs_text})
        scores = _parse_scores(response.content, len(documents))

        # 按分数排序
        scored_docs = list(zip(documents, scores))
        scored_docs.sort(key=lambda x: x[1], reverse=True)

        logger.info(f"重排序完成，Top 文档分数: {[s for _, s in scored_docs[:top_k]]}")
        return [doc for doc, _ in scored_docs[:top_k]]
    except Exception as e:
        logger.warning(f"重排序失败，返回原始排序: {e}")
        return documents[:top_k]


def _parse_scores(response_text: str, expected_count: int) -> List[float]:
    """
    解析 LLM 返回的分数文本

    参数：
        response_text: LLM 输出，如 "文档1: 9\n文档2: 5\n..."
        expected_count: 预期的文档数量

    返回：
        分数列表
    """
    scores = []
    for line in response_text.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        # 尝试提取数字
        parts = line.split(":")
        if len(parts) >= 2:
            try:
                score = float(parts[1].strip().split()[0])
                scores.append(min(max(score, 0), 10))  # 限制在 0-10
            except ValueError:
                scores.append(5.0)  # 默认中等分数
        elif line.replace(".", "").replace("-", "").isdigit():
            try:
                scores.append(min(max(float(line), 0), 10))
            except ValueError:
                scores.append(5.0)
        else:
            scores.append(5.0)

    # 补齐或截断
    while len(scores) < expected_count:
        scores.append(5.0)
    return scores[:expected_count]


# ==================== 便捷函数 ====================

def rerank_with_llm(query: str, documents: List[Document], top_k: int = 5) -> List[Document]:
    """LLM 重排序的便捷入口"""
    return rerank_documents(query, documents, top_k)
