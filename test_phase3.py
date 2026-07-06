"""
test_phase3.py - Phase 3 功能增强测试

测试内容：
    3.1 多轮对话记忆
    3.2 对话式 RAG Chain（带历史上下文）
    3.3 多文档批量加载与索引
    3.4 检索结果溯源（显示答案来源）
"""

import os
import sys

os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.document_loader import load_documents_from_directory
from src.text_splitter import split_documents
from src.vector_store import add_documents_to_vector_store, clear_vector_store
from src.chain import get_chat_chain, get_rag_chain


def setup_test_data():
    """准备测试数据"""
    print("[SETUP] 准备测试数据...")
    docs = load_documents_from_directory("./data/raw")
    chunks = split_documents(docs)
    clear_vector_store("./data/vector_db")
    add_documents_to_vector_store(chunks, "./data/vector_db")
    print(f"[SETUP] 共索引 {len(chunks)} 个文本块\n")


def test_31_chat_memory():
    """3.1 & 3.2：测试多轮对话记忆和指代消解"""
    print("=" * 50)
    print("[Phase 3.1/3.2] 多轮对话记忆 + 对话式 RAG Chain")
    print("=" * 50)

    chain = get_chat_chain()
    session_id = "test_memory_session"

    # Round 1: 基础问题
    print("\n[Round 1] 用户: 什么是 RAG？")
    r1 = chain.invoke(
        {"input": "什么是 RAG？"},
        config={"configurable": {"session_id": session_id}},
    )
    ans1 = r1["answer"]
    print(f"[Round 1] 回答: {ans1[:120]}...")

    # Round 2: 测试指代消解（"它"指代 RAG）
    print("\n[Round 2] 用户: 它有什么优缺点？")
    r2 = chain.invoke(
        {"input": "它有什么优缺点？"},
        config={"configurable": {"session_id": session_id}},
    )
    ans2 = r2["answer"]
    print(f"[Round 2] 回答: {ans2[:120]}...")

    # 验证：回答中应该包含"优点"和"缺点"相关的内容
    has_pro = "优点" in ans2 or "优势" in ans2 or "Pros" in ans2
    has_con = "缺点" in ans2 or "不足" in ans2 or "局限" in ans2 or "Cons" in ans2

    # Round 3: 测试历史连续性（"详细解释第二点"依赖 Round 2）
    print("\n[Round 3] 用户: 详细解释一下第二点")
    r3 = chain.invoke(
        {"input": "详细解释一下第二点"},
        config={"configurable": {"session_id": session_id}},
    )
    ans3 = r3["answer"]
    print(f"[Round 3] 回答: {ans3[:120]}...")

    # 验证历史记录存在
    history_len = len(r3.get("chat_history", []))
    print(f"\n[验证] 历史消息数: {history_len} (预期 >= 4)")

    passed = has_pro and has_con and history_len >= 4
    if passed:
        print("[OK] 多轮对话记忆工作正常，指代消解有效")
    else:
        print(f"[X] 测试未通过: has_pro={has_pro}, has_con={has_con}, history_len={history_len}")
    return passed


def test_33_batch_documents():
    """3.3：测试多文档批量加载"""
    print("\n" + "=" * 50)
    print("[Phase 3.3] 多文档批量加载与索引")
    print("=" * 50)

    docs = load_documents_from_directory("./data/raw")
    print(f"[OK] 批量加载 {len(docs)} 个文档片段")

    # 验证包含多个不同来源
    sources = set()
    for doc in docs:
        sources.add(doc.metadata.get("source", "unknown"))
    print(f"[OK] 文档来源: {sources}")

    passed = len(sources) >= 2
    if passed:
        print("[OK] 多文档批量加载正常")
    else:
        print(f"[X] 预期至少 2 个来源，实际 {len(sources)}")
    return passed


def test_34_source_attribution():
    """3.4：测试检索结果溯源"""
    print("\n" + "=" * 50)
    print("[Phase 3.4] 检索结果溯源")
    print("=" * 50)

    # 测试 1: 基础 RAG Chain 返回 source_documents
    print("\n[测试 1] get_rag_chain() 输出包含 context")
    chain = get_rag_chain()
    result = chain.invoke({"input": "什么是 RAG？"})
    has_answer = "answer" in result
    has_context = "context" in result and len(result["context"]) > 0
    print(f"  有 answer: {has_answer}")
    print(f"  有 context: {has_context}")

    # 测试 2: 检查 context 中的 metadata 包含 source
    print("\n[测试 2] context 中 Document 包含 source metadata")
    sources = []
    for doc in result.get("context", []):
        src = doc.metadata.get("source", None)
        print(f"  来源: {src}")
        if src:
            sources.append(src)
    has_source = len(sources) > 0

    # 测试 3: 对话式 Chain 也返回 context
    print("\n[测试 3] get_chat_chain() 输出包含 context")
    chat_chain = get_chat_chain()
    chat_result = chat_chain.invoke(
        {"input": "RAG 解决了什么问题？"},
        config={"configurable": {"session_id": "test_source_session"}},
    )
    chat_has_context = "context" in chat_result and len(chat_result["context"]) > 0
    print(f"  有 context: {chat_has_context}")

    passed = has_answer and has_context and has_source and chat_has_context
    if passed:
        print("[OK] 检索结果溯源功能正常")
    else:
        print(f"[X] 测试未通过")
    return passed


def test_34_cli_source_display():
    """3.4：测试 CLI 来源格式化函数"""
    print("\n" + "=" * 50)
    print("[Phase 3.4] CLI 来源格式化")
    print("=" * 50)

    from src.utils import format_sources
    from langchain_core.documents import Document

    docs = [
        Document(page_content="A", metadata={"source": "file1.txt", "page": 1}),
        Document(page_content="B", metadata={"source": "file1.txt", "page": 2}),
        Document(page_content="C", metadata={"source": "file2.txt"}),
    ]
    formatted = format_sources(docs)
    print(f"  格式化结果: {formatted}")

    passed = "file1.txt" in formatted and "file2.txt" in formatted and "第1页" in formatted
    if passed:
        print("[OK] 来源格式化正确（去重 + 页码显示）")
    else:
        print("[X] 格式化结果不符合预期")
    return passed


if __name__ == "__main__":
    print("=" * 50)
    print("RAG 项目 Phase 3 功能增强测试")
    print("=" * 50)

    setup_test_data()

    results = []
    results.append(("3.1/3.2 多轮对话记忆", test_31_chat_memory()))
    results.append(("3.3 多文档批量加载", test_33_batch_documents()))
    results.append(("3.4 检索结果溯源", test_34_source_attribution()))
    results.append(("3.4 CLI 来源格式化", test_34_cli_source_display()))

    print("\n" + "=" * 50)
    print("Phase 3 测试结果汇总")
    print("=" * 50)
    for name, passed in results:
        status = "[OK] 通过" if passed else "[X] 失败"
        print(f"  {status} - {name}")

    all_passed = all(r[1] for r in results)
    print("\n" + "=" * 50)
    if all_passed:
        print("[OK] Phase 3 全部通过！功能增强完成。")
    else:
        print("[!] 部分测试未通过")
    print("=" * 50)

    sys.exit(0 if all_passed else 1)
