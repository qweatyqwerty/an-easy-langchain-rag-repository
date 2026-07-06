"""
test_phase45.py - Phase 4 & 5 综合测试

测试内容：
    Phase 4:
        4.1 Gradio Web 界面完善
        4.2 Markdown 渲染与引用展示
        4.3 代码重构与异常处理
        4.4 文档与使用说明
    Phase 5:
        5.1 混合检索（BM25 + 向量）
        5.2 查询重写
        5.3 重排序
        5.4 LangSmith 追踪
"""

import os
import sys

os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.document_loader import load_documents_from_directory
from src.text_splitter import split_documents
from src.vector_store import add_documents_to_vector_store, clear_vector_store
from src.chain import get_rag_chain, get_chat_chain, rewrite_user_query
from src.utils import (
    setup_logging, format_sources, format_sources_markdown,
    get_vector_db_stats, list_raw_documents, logger
)


def setup():
    print("[SETUP] 准备测试数据...")
    docs = load_documents_from_directory("./data/raw")
    chunks = split_documents(docs)
    clear_vector_store("./data/vector_db")
    add_documents_to_vector_store(chunks, "./data/vector_db")
    print(f"[SETUP] 共索引 {len(chunks)} 个文本块\n")
    return chunks


def test_41_web_ui():
    """4.1: Web 界面组件检查"""
    print("=" * 50)
    print("[Phase 4.1] Web 界面组件")
    print("=" * 50)

    try:
        import gradio as gr
        # 检查关键组件是否能创建
        _ = gr.File(file_count="multiple")
        _ = gr.Chatbot(height=500)
        _ = gr.Textbox(label="test")
        _ = gr.Button("test")
        _ = gr.ClearButton([])
        _ = gr.State(value="test")
        print("[OK] Gradio 组件创建正常")

        # 检查 main.py 中的函数
        from main import _get_doc_list, _get_db_status_text, _handle_new_session
        docs = _get_doc_list()
        print(f"[OK] _get_doc_list: {docs[:50]}...")

        status = _get_db_status_text()
        print(f"[OK] _get_db_status_text: {status}")

        sid = _handle_new_session()
        print(f"[OK] _handle_new_session: {sid[:8]}...")

        return True
    except Exception as e:
        print(f"[X] {e}")
        return False


def test_42_markdown_sources():
    """4.2: Markdown 来源格式化"""
    print("\n" + "=" * 50)
    print("[Phase 4.2] Markdown 来源格式化")
    print("=" * 50)

    from langchain_core.documents import Document

    docs = [
        Document(page_content="A", metadata={"source": "./data/raw/doc1.txt", "page": 1}),
        Document(page_content="B", metadata={"source": "./data/raw/doc1.txt", "page": 2}),
        Document(page_content="C", metadata={"source": "./data/raw/doc2.txt"}),
    ]

    md = format_sources_markdown(docs)
    print(f"格式化结果:\n{md}")

    passed = "doc1.txt" in md and "doc2.txt" in md and "引用来源" in md
    if passed:
        print("[OK] Markdown 来源格式化正常")
    else:
        print("[X] 格式化结果不符合预期")
    return passed


def test_43_logging():
    """4.3: 日志与异常处理"""
    print("\n" + "=" * 50)
    print("[Phase 4.3] 日志与异常处理")
    print("=" * 50)

    # 检查日志配置
    log = setup_logging()
    log.info("测试日志信息")
    log.warning("测试日志警告")
    print("[OK] 日志配置正常")

    # 检查 utils 函数
    docs = list_raw_documents()
    print(f"[OK] list_raw_documents: {docs}")

    stats = get_vector_db_stats()
    print(f"[OK] get_vector_db_stats: {stats}")

    # 检查异常处理：调用空检索
    try:
        fs = format_sources([])
        passed = fs == ""
        print(f"[OK] format_sources(空列表) = '{fs}'")
    except Exception as e:
        print(f"[X] format_sources 异常: {e}")
        passed = False

    return passed


def test_51_hybrid_retrieval():
    """5.1: 混合检索"""
    print("\n" + "=" * 50)
    print("[Phase 5.1] 混合检索（BM25 + 向量）")
    print("=" * 50)

    try:
        from src.hybrid_retriever import get_hybrid_retriever
        hr = get_hybrid_retriever()

        # 测试混合检索
        results = hr.hybrid_search("RAG 的基本流程", top_k=3)
        print(f"[OK] 混合检索召回 {len(results)} 个结果")
        for i, doc in enumerate(results):
            print(f"  [{i}] {doc.page_content[:60]}...")

        # 测试 BM25 单独检索
        bm25_results = hr.bm25_search("RAG 流程", top_k=3)
        print(f"[OK] BM25 检索召回 {len(bm25_results)} 个结果")

        passed = len(results) > 0 and len(bm25_results) > 0
        if passed:
            print("[OK] 混合检索功能正常")
        else:
            print("[X] 检索结果为空")
        return passed
    except Exception as e:
        print(f"[X] 混合检索测试失败: {e}")
        return False


def test_52_query_rewrite():
    """5.2: 查询重写"""
    print("\n" + "=" * 50)
    print("[Phase 5.2] 查询重写")
    print("=" * 50)

    try:
        from src.query_rewriter import rewrite_query, expand_query

        rewritten = rewrite_query("LangChain 是个啥？")
        print(f"[OK] 重写: 'LangChain 是个啥？' -> '{rewritten[:80]}...'")

        expanded = expand_query("RAG 的优点", num_expansions=2)
        print(f"[OK] 扩展查询: {expanded}")

        # 检查 rewrite_user_query 便捷函数
        result = rewrite_user_query("它有什么缺点？")
        print(f"[OK] rewrite_user_query: '{result[:80]}...'")

        passed = len(rewritten) > 0 and len(expanded) >= 1
        if passed:
            print("[OK] 查询重写功能正常")
        else:
            print("[X] 重写结果为空")
        return passed
    except Exception as e:
        print(f"[X] 查询重写测试失败: {e}")
        return False


def test_53_rerank():
    """5.3: 重排序"""
    print("\n" + "=" * 50)
    print("[Phase 5.3] LLM 重排序")
    print("=" * 50)

    try:
        from src.reranker import rerank_with_llm
        from langchain_core.documents import Document

        docs = [
            Document(page_content="Python 是一种编程语言", metadata={"source": "py.txt"}),
            Document(page_content="LangChain 是 LLM 应用框架", metadata={"source": "lc.txt"}),
            Document(page_content="RAG 是检索增强生成技术", metadata={"source": "rag.txt"}),
            Document(page_content="Java 也是一种编程语言", metadata={"source": "java.txt"}),
            Document(page_content="向量数据库用于存储嵌入向量", metadata={"source": "vec.txt"}),
        ]

        # 测试重排序
        reranked = rerank_with_llm("什么是 RAG？", docs, top_k=3)
        print(f"[OK] 重排序后 Top-3:")
        for i, doc in enumerate(reranked):
            print(f"  [{i}] {doc.page_content[:50]}... (来源: {doc.metadata['source']})")

        passed = len(reranked) == 3
        if passed:
            print("[OK] 重排序功能正常")
        else:
            print("[X] 重排序结果数量不对")
        return passed
    except Exception as e:
        print(f"[X] 重排序测试失败: {e}")
        return False


def test_54_langsmith():
    """5.4: LangSmith 配置"""
    print("\n" + "=" * 50)
    print("[Phase 5.4] LangSmith 链路追踪")
    print("=" * 50)

    import config

    # 检查配置项存在
    has_key = hasattr(config, "LANGCHAIN_API_KEY")
    has_project = hasattr(config, "LANGCHAIN_PROJECT")
    has_enable = hasattr(config, "ENABLE_LANGSMITH")

    print(f"[OK] LANGCHAIN_API_KEY 配置: {has_key}")
    print(f"[OK] LANGCHAIN_PROJECT 配置: {has_project}")
    print(f"[OK] ENABLE_LANGSMITH 配置: {has_enable}")

    # 检查 langsmith 包可导入
    try:
        import langsmith
        print(f"[OK] langsmith 包已安装")
        passed = has_key and has_project and has_enable
    except ImportError:
        print("[X] langsmith 包未安装")
        passed = False

    if passed:
        print("[OK] LangSmith 配置正常")
    return passed


def test_44_documentation():
    """4.4: 文档完整性检查"""
    print("\n" + "=" * 50)
    print("[Phase 4.4] 文档完整性")
    print("=" * 50)

    files = ["README.md", "tutorial.md", "config.py"]
    passed = True
    for f in files:
        if os.path.exists(f):
            size = os.path.getsize(f)
            print(f"[OK] {f} 存在 ({size} 字节)")
        else:
            print(f"[X] {f} 不存在")
            passed = False

    # 检查 key 文件
    key_files = [
        "src/llm.py", "src/document_loader.py", "src/text_splitter.py",
        "src/vector_store.py", "src/retriever.py", "src/chain.py",
        "src/utils.py", "src/query_rewriter.py", "src/hybrid_retriever.py",
        "src/reranker.py", "main.py", "test_llm.py",
        "test_rag_pipeline.py", "test_phase3.py", "test_phase45.py",
    ]
    for f in key_files:
        if os.path.exists(f):
            print(f"[OK] {f}")
        else:
            print(f"[X] {f} 缺失")
            passed = False

    return passed


if __name__ == "__main__":
    print("=" * 50)
    print("RAG 项目 Phase 4 & 5 综合测试")
    print("=" * 50)

    setup()

    results = []
    results.append(("4.1 Web 界面组件", test_41_web_ui()))
    results.append(("4.2 Markdown 来源", test_42_markdown_sources()))
    results.append(("4.3 日志与异常", test_43_logging()))
    results.append(("4.4 文档完整性", test_44_documentation()))
    results.append(("5.1 混合检索", test_51_hybrid_retrieval()))
    results.append(("5.2 查询重写", test_52_query_rewrite()))
    results.append(("5.3 重排序", test_53_rerank()))
    results.append(("5.4 LangSmith", test_54_langsmith()))

    print("\n" + "=" * 50)
    print("Phase 4 & 5 测试结果汇总")
    print("=" * 50)
    for name, passed in results:
        status = "[OK] 通过" if passed else "[X] 失败"
        print(f"  {status} - {name}")

    all_passed = all(r[1] for r in results)
    print("\n" + "=" * 50)
    if all_passed:
        print("[OK] Phase 4 & 5 全部通过！项目完整。")
    else:
        print("[!] 部分测试未通过")
    print("=" * 50)

    sys.exit(0 if all_passed else 1)
