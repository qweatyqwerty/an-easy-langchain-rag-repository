"""
src/query_rewriter.py - 查询重写模块

职责：
    将用户原始的自然语言问题改写成更适合向量检索的精确查询。

为什么需要查询重写？
    1. 用户问题可能模糊、口语化，直接检索效果差
    2. 多轮对话中的指代（"它""这个"）需要消解
    3. 一个问题可能需要拆分成多个子问题分别检索

实现方式：
    使用 LLM 对原始问题进行改写，生成更精确的检索查询。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langchain_core.prompts import ChatPromptTemplate
from src.llm import get_llm


def rewrite_query(original_query: str) -> str:
    """
    将用户原始问题改写成更适合向量检索的查询

    参数：
        original_query: 用户的原始问题，如 "LangChain 是个啥？"

    返回：
        改写后的查询，如 "LangChain 框架的定义和主要功能是什么？"

    示例：
        >>> rewrite_query("LangChain 是个啥？")
        "LangChain 框架的定义、功能以及主要用途是什么？"
        >>> rewrite_query("它有什么缺点？")
        "RAG 技术或 LangChain 框架的缺点和局限性是什么？"
    """
    llm = get_llm()

    prompt = ChatPromptTemplate.from_messages([
        ("system", """你是一个查询优化专家。你的任务是将用户的原始问题改写成更适合向量数据库检索的精确查询。

改写规则：
1. 消除口语化表达，使用更正式、更精确的术语
2. 补充隐含的上下文信息，使问题自包含
3. 如果问题涉及多个方面，可以扩展为更全面的描述
4. 保持原问题的核心意图不变
5. 只输出改写后的查询，不要解释

示例：
用户: "它有什么好处？"
改写: "RAG（检索增强生成）技术的优点和好处是什么？"

用户: "LangChain 是个啥？"
改写: "LangChain 框架的定义、核心功能以及主要应用场景是什么？"""),
        ("human", "用户问题: {query}\n\n改写后的查询:"),
    ])

    chain = prompt | llm
    response = chain.invoke({"query": original_query})
    rewritten = response.content.strip()

    return rewritten


def expand_query(original_query: str, num_expansions: int = 2) -> list:
    """
    查询扩展：生成多个相关查询，分别检索后合并结果

    参数：
        original_query: 原始查询
        num_expansions: 扩展查询数量

    返回：
        查询列表 [原始查询, 扩展1, 扩展2, ...]

    用途：
        对于复杂问题，从不同角度检索可以获得更全面的结果
    """
    llm = get_llm()

    prompt = ChatPromptTemplate.from_messages([
        ("system", f"""你是一个查询扩展专家。给定一个用户问题，请生成 {num_expansions} 个语义相近但表述不同的查询。

这些查询应该：
- 从不同角度覆盖原问题的意图
- 使用不同的关键词和表达方式
- 适合用于向量数据库检索

请直接输出查询列表，每行一个，不要编号和解释。"""),
        ("human", "原始问题: {query}"),
    ])

    chain = prompt | llm
    response = chain.invoke({"query": original_query})

    expansions = [line.strip() for line in response.content.strip().split("\n") if line.strip()]
    # 去重并加入原始查询
    all_queries = [original_query]
    for q in expansions:
        if q not in all_queries:
            all_queries.append(q)

    return all_queries[:num_expansions + 1]
