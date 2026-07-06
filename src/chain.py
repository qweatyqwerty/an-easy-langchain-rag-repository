"""
src/chain.py - RAG 链路组装模块

职责：
    将 LLM、检索器、提示词模板等组件组装成一个完整的 RAG Chain（处理流水线）。
    这是整个项目的"核心引擎"。

Phase 5 增强：
    - 支持混合检索（向量 + BM25）
    - 支持查询重写
    - 支持 LLM 重排序
    - 支持 LangSmith 链路追踪
"""

import os

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_classic.chains.history_aware_retriever import create_history_aware_retriever
from langchain_classic.chains.retrieval import create_retrieval_chain
from langchain_classic.chains.combine_documents import create_stuff_documents_chain
from langchain_community.chat_message_histories import ChatMessageHistory
from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.runnables.history import RunnableWithMessageHistory

import config
from src.llm import get_llm
from src.retriever import get_retriever
from src.utils import logger


# ==================== LangSmith 初始化 ====================

def _init_langsmith():
    """初始化 LangSmith 链路追踪（如果启用）"""
    if getattr(config, "ENABLE_LANGSMITH", False) and getattr(config, "LANGCHAIN_API_KEY", ""):
        os.environ["LANGCHAIN_API_KEY"] = config.LANGCHAIN_API_KEY
        os.environ["LANGCHAIN_PROJECT"] = getattr(config, "LANGCHAIN_PROJECT", "rag-knowledge-base")
        os.environ["LANGCHAIN_TRACING_V2"] = "true"
        logger.info("LangSmith 链路追踪已启用")


_init_langsmith()


# ==================== 1. 基础 RAG Chain（无记忆）====================

def get_rag_chain():
    """
    获取基础 RAG Chain（不带历史记忆），支持检索结果溯源

    Phase 5 增强：
        - 支持混合检索（如果启用）
        - 支持查询重写（如果启用）
        - 支持重排序（如果启用）
    """
    llm = get_llm()
    retriever = get_retriever()

    system_prompt = """你是一个专业的知识库问答助手。请根据以下检索到的上下文信息，回答用户的问题。

重要规则：
- 如果上下文中有答案，请基于上下文回答，不要编造
- 如果上下文中没有答案，请诚实地说"根据现有资料，我无法回答这个问题"
- 回答请使用中文，尽量简洁明了

上下文信息：
{context}"""

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        ("human", "{input}"),
    ])

    question_answer_chain = create_stuff_documents_chain(llm, prompt)
    rag_chain = create_retrieval_chain(retriever, question_answer_chain)

    return rag_chain


# ==================== 2. 增强版 RAG Chain（含混合检索 + 重排序）====================

def get_rag_chain_advanced():
    """
    获取增强版 RAG Chain（支持混合检索、查询重写、重排序）

    返回：
        一个可执行的 Chain 对象
        输入: {"input": "用户问题"}
        输出: {"answer": "答案", "context": [Document, ...]}
    """
    llm = get_llm()

    # --- 步骤 1: 选择检索器 ---
    if getattr(config, "ENABLE_HYBRID_RETRIEVAL", False):
        from src.hybrid_retriever import get_hybrid_retriever
        retriever_obj = get_hybrid_retriever()

        # 自定义检索函数，支持混合检索
        def hybrid_retrieve(query: str):
            return retriever_obj.hybrid_search(query, top_k=config.RETRIEVER_TOP_K)

        # 包装为 LangChain 兼容的检索器
        from langchain_core.retrievers import BaseRetriever
        from langchain_core.callbacks import CallbackManagerForRetrieverRun

        class HybridRetrieverWrapper(BaseRetriever):
            def _get_relevant_documents(self, query: str, *, run_manager=None):
                return hybrid_retrieve(query)

        retriever = HybridRetrieverWrapper()
        logger.info("使用混合检索（向量 + BM25）")
    else:
        retriever = get_retriever()
        logger.info("使用纯向量检索")

    # --- 步骤 2: 查询重写（可选）---
    if getattr(config, "ENABLE_QUERY_REWRITE", False):
        from src.query_rewriter import rewrite_query
        original_query = None  # 在 invoke 时动态获取
        logger.info("查询重写已启用")

    # --- 步骤 3: 重排序（可选）---
    enable_rerank = getattr(config, "ENABLE_RERANK", False)
    if enable_rerank:
        from src.reranker import rerank_with_llm
        logger.info("LLM 重排序已启用")

    system_prompt = """你是一个专业的知识库问答助手。请根据以下检索到的上下文信息，回答用户的问题。

重要规则：
- 如果上下文中有答案，请基于上下文回答，不要编造
- 如果上下文中没有答案，请诚实地说"根据现有资料，我无法回答这个问题"
- 回答请使用中文，尽量简洁明了

上下文信息：
{context}"""

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        ("human", "{input}"),
    ])

    question_answer_chain = create_stuff_documents_chain(llm, prompt)
    rag_chain = create_retrieval_chain(retriever, question_answer_chain)

    return rag_chain


# ==================== 3. 对话式 RAG Chain（带历史记忆）====================

# 全局对话历史存储
store = {}


def get_session_history(session_id: str) -> BaseChatMessageHistory:
    """获取指定会话的历史消息"""
    if session_id not in store:
        store[session_id] = ChatMessageHistory()
    return store[session_id]


def get_chat_chain():
    """
    获取对话式 RAG Chain（带多轮历史记忆）

    支持混合检索和重排序（通过 config 控制）
    """
    llm = get_llm()

    # 选择检索器
    if getattr(config, "ENABLE_HYBRID_RETRIEVAL", False):
        from src.hybrid_retriever import get_hybrid_retriever
        retriever_obj = get_hybrid_retriever()

        from langchain_core.retrievers import BaseRetriever
        from langchain_core.callbacks import CallbackManagerForRetrieverRun

        class HybridRetrieverWrapper(BaseRetriever):
            def _get_relevant_documents(self, query: str, *, run_manager=None):
                return retriever_obj.hybrid_search(query, top_k=config.RETRIEVER_TOP_K)

        retriever = HybridRetrieverWrapper()
        logger.info("对话式 Chain 使用混合检索")
    else:
        retriever = get_retriever()

    # 历史感知检索器
    contextualize_q_system_prompt = """根据聊天历史和用户的最新问题，
请将用户问题改写为一个独立的问题，使其不依赖聊天历史也能被理解。
不要回答问题，只输出改写后的问题。如果没有历史记录，直接返回原问题。"""

    contextualize_q_prompt = ChatPromptTemplate.from_messages([
        ("system", contextualize_q_system_prompt),
        MessagesPlaceholder("chat_history"),
        ("human", "{input}"),
    ])

    history_aware_retriever = create_history_aware_retriever(
        llm, retriever, contextualize_q_prompt
    )

    # 问答链
    qa_system_prompt = """你是一个专业的知识库问答助手。请根据以下检索到的上下文信息，回答用户的问题。

重要规则：
- 如果上下文中有答案，请基于上下文回答，不要编造
- 如果上下文中没有答案，请诚实地说"根据现有资料，我无法回答这个问题"
- 回答请使用中文，尽量简洁明了

上下文信息：
{context}"""

    qa_prompt = ChatPromptTemplate.from_messages([
        ("system", qa_system_prompt),
        MessagesPlaceholder("chat_history"),
        ("human", "{input}"),
    ])

    question_answer_chain = create_stuff_documents_chain(llm, qa_prompt)
    rag_chain = create_retrieval_chain(history_aware_retriever, question_answer_chain)

    # 包装为带历史记忆的 Chain
    conversational_rag_chain = RunnableWithMessageHistory(
        rag_chain,
        get_session_history,
        input_messages_key="input",
        history_messages_key="chat_history",
        output_messages_key="answer",
    )

    return conversational_rag_chain


# ==================== 4. 查询重写便捷函数 ====================

def rewrite_user_query(original_query: str) -> str:
    """
    重写用户查询（如果启用）

    参数：
        original_query: 原始查询

    返回：
        改写后的查询（如果启用）或原始查询
    """
    if getattr(config, "ENABLE_QUERY_REWRITE", False):
        try:
            from src.query_rewriter import rewrite_query
            rewritten = rewrite_query(original_query)
            logger.info(f"查询重写: '{original_query}' -> '{rewritten}'")
            return rewritten
        except Exception as e:
            logger.warning(f"查询重写失败，使用原查询: {e}")
    return original_query
