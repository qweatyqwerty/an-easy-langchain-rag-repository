"""
test_rag_pipeline.py - RAG 端到端测试脚本

验证内容：
    1. 文档加载（PDF/TXT/MD）
    2. 文本切片
    3. 向量化与存储
    4. 检索召回
    5. RAG 问答链

使用方法：
    D:/conda_envs/torch/python.exe test_rag_pipeline.py
"""

import os
import sys

# 设置 UTF-8 编码
os.environ["PYTHONIOENCODING"] = "utf-8"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.document_loader import load_documents_from_directory
from src.text_splitter import split_documents
from src.vector_store import add_documents_to_vector_store, clear_vector_store
from src.retriever import retrieve_documents
from src.chain import get_rag_chain
from src.llm import get_llm, get_embeddings


def test_phase_21_document_loader():
    print("\n" + "=" * 50)
    print("[Phase 2.1] 测试文档加载器")
    print("=" * 50)
    docs = load_documents_from_directory("./data/raw")
    if not docs:
        print("[X] 未找到文档")
        return False
    print(f"[OK] 共加载 {len(docs)} 个文档片段")
    for i, doc in enumerate(docs[:3]):
        print(f"  [{i}] 来源: {doc.metadata.get('source', 'unknown')}")
        print(f"      内容预览: {doc.page_content[:80]}...")
    return True


def test_phase_22_text_splitter(docs):
    print("\n" + "=" * 50)
    print("[Phase 2.2] 测试文本切片")
    print("=" * 50)
    chunks = split_documents(docs)
    print(f"[OK] 原始 {len(docs)} 个文档片段 → 切分为 {len(chunks)} 个文本块")
    for i, chunk in enumerate(chunks[:3]):
        print(f"  [{i}] 长度: {len(chunk.page_content)} 字符")
        print(f"      内容: {chunk.page_content[:60]}...")
    return chunks


def test_phase_23_vector_store(chunks):
    print("\n" + "=" * 50)
    print("[Phase 2.3] 测试向量化与存储")
    print("=" * 50)
    clear_vector_store("./data/vector_db")
    vs = add_documents_to_vector_store(chunks, "./data/vector_db")
    print(f"[OK] 向量数据库就绪")
    return vs


def test_phase_24_retriever():
    print("\n" + "=" * 50)
    print("[Phase 2.4] 测试检索器（Top-K 召回）")
    print("=" * 50)
    results = retrieve_documents("什么是 RAG？", top_k=3)
    print(f"[OK] 召回 {len(results)} 个相关片段")
    for i, doc in enumerate(results):
        print(f"  [{i}] {doc.page_content[:100]}...")
    return results


def test_phase_25_rag_chain():
    print("\n" + "=" * 50)
    print("[Phase 2.5] 测试 RAG 问答链")
    print("=" * 50)
    chain = get_rag_chain()

    questions = [
        "什么是 RAG？",
        "文本切片为什么重要？",
        "常用的向量数据库有哪些？",
    ]

    all_ok = True
    for q in questions:
        print(f"\n[提问] {q}")
        try:
            result = chain.invoke({"input": q})
            answer = result["answer"]
            sources = list(set(doc.metadata.get("source", "unknown") for doc in result.get("context", [])))
            print(f"[回答] {answer}")
            print(f"[来源] {sources}")
        except Exception as e:
            print(f"[X] 出错: {e}")
            all_ok = False

    return all_ok


def test_phase_26_end_to_end():
    print("\n" + "=" * 50)
    print("[Phase 2.6] 端到端测试：单文档问答")
    print("=" * 50)

    db_path = "./data/vector_db_e2e"

    # 1. 加载
    docs = load_documents_from_directory("./data/raw")
    if not docs:
        print("[X] 文档加载失败")
        return False
    print(f"[1/5] 文档加载: {len(docs)} 个片段")

    # 2. 切片
    chunks = split_documents(docs)
    print(f"[2/5] 文本切片: {len(chunks)} 个块")

    # 3. 存储（用独立路径避免与前面测试冲突）
    clear_vector_store(db_path)
    add_documents_to_vector_store(chunks, db_path)
    print(f"[3/5] 向量存储: 完成")

    # 4. 检索
    from src.vector_store import get_vector_store
    vs = get_vector_store(db_path)
    from src.retriever import retrieve_documents
    results = retrieve_documents("RAG 解决了什么问题？", vector_store=vs, top_k=2)
    print(f"[4/5] 检索召回: {len(results)} 个片段")
    for i, r in enumerate(results):
        print(f"      [{i}] {r.page_content[:60]}...")

    # 5. 生成
    chain = get_rag_chain()
    result = chain.invoke({"input": "RAG 解决了什么问题？"})
    answer = result["answer"]
    sources = list(set(doc.metadata.get("source", "unknown") for doc in result.get("context", [])))
    print(f"[5/5] LLM 生成:")
    print(f"      {answer}")
    print(f"      [来源] {sources}")

    return True


if __name__ == "__main__":
    print("=" * 50)
    print("RAG 项目 Phase 2 端到端测试")
    print("=" * 50)

    results = []

    # 2.1 文档加载
    ok = test_phase_21_document_loader()
    results.append(("2.1 文档加载", ok))
    if not ok:
        print("[X] 文档加载失败，终止测试")
        sys.exit(1)

    docs = load_documents_from_directory("./data/raw")

    # 2.2 文本切片
    chunks = test_phase_22_text_splitter(docs)
    results.append(("2.2 文本切片", len(chunks) > 0))

    # 2.3 向量存储
    vs = test_phase_23_vector_store(chunks)
    results.append(("2.3 向量存储", vs is not None))

    # 2.4 检索器
    ret_results = test_phase_24_retriever()
    results.append(("2.4 检索召回", len(ret_results) > 0))

    # 2.5 RAG 链
    ok = test_phase_25_rag_chain()
    results.append(("2.5 RAG 问答链", ok))

    # 2.6 端到端
    ok = test_phase_26_end_to_end()
    results.append(("2.6 端到端测试", ok))

    # 汇总
    print("\n" + "=" * 50)
    print("Phase 2 测试结果汇总")
    print("=" * 50)
    for name, passed in results:
        status = "[OK] 通过" if passed else "[X] 失败"
        print(f"  {status} - {name}")

    all_passed = all(r[1] for r in results)
    print("\n" + "=" * 50)
    if all_passed:
        print("[OK] Phase 2 全部通过！核心 RAG 链路已跑通。")
    else:
        print("[!] 部分测试未通过")
    print("=" * 50)

    sys.exit(0 if all_passed else 1)
