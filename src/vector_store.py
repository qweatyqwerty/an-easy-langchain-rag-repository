"""
src/vector_store.py - 向量数据库模块

职责：
    负责将文本块（Chunks）转换为向量（Embedding），并存储到向量数据库中。
    同时提供增删查改等管理功能。

什么是向量数据库？
    传统数据库存储的是文本、数字等原始数据。
    向量数据库存储的是"高维向量"——每个文本被 Embedding 模型编码成一个浮点数数组。
    检索时，通过计算向量之间的"距离"（如余弦相似度），找到语义最相近的文本。

为什么选 ChromaDB？
    - 轻量级：纯 Python 实现，无需额外服务
    - 本地运行：数据存储在本地磁盘，隐私性好
    - 易用：API 简单，与 LangChain 集成度高
    - 开源免费
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import os
from typing import List, Optional
from langchain_core.documents import Document
from langchain_chroma import Chroma
from src.llm import get_embeddings
from src.utils import logger
import config


def get_vector_store(persist_directory: Optional[str] = None) -> Chroma:
    """
    获取向量数据库实例

    参数：
        persist_directory: 持久化存储路径
                          - 如果路径已存在且有数据，会自动加载已有数据库
                          - 如果不存在，会创建新的空数据库

    返回：
        Chroma: 向量数据库对象

    注意：
        首次调用时，如果数据库为空，需要先执行 add_documents() 添加数据
    """
    # 使用默认路径或传入的路径
    db_path = persist_directory or config.VECTOR_DB_PATH

    # 确保目录存在
    os.makedirs(db_path, exist_ok=True)

    # 创建 Chroma 实例
    # embedding_function: 用于将新文本转换为向量的模型
    # persist_directory: 数据存储路径（数据库文件会保存在这里）
    vector_store = Chroma(
        embedding_function=get_embeddings(),
        persist_directory=db_path,
    )

    return vector_store


def add_documents_to_vector_store(
    documents: List[Document],
    persist_directory: Optional[str] = None,
) -> Chroma:
    """
    将文档添加到向量数据库

    参数：
        documents: 要添加的 Document 列表（通常是被切分后的 chunks）
        persist_directory: 存储路径

    返回：
        Chroma: 更新后的向量数据库对象

    执行流程：
        1. 对每个 Document 调用 Embedding 模型，生成向量
        2. 将向量 + 原始文本 + metadata 一起存入数据库
        3. 自动持久化到磁盘
    """
    vector_store = get_vector_store(persist_directory)

    # 清理文本中的非法 Unicode 字符（如 PDF 解析出的 surrogate 字符）
    # 避免 Embedding API 编码失败
    def _clean_text(text: str) -> str:
        # 移除 surrogate 字符，替换为空格
        return text.encode("utf-8", "ignore").decode("utf-8")

    for doc in documents:
        doc.page_content = _clean_text(doc.page_content)

    # 智谱 Embedding API 单次最多接受 64 条文本，因此分批处理
    batch_size = 32
    total = len(documents)
    print(f"正在向量化并存储 {total} 个文本块（每批 {batch_size} 个）...")
    for i in range(0, total, batch_size):
        batch = documents[i : i + batch_size]
        vector_store.add_documents(batch)
        print(f"  [{i + len(batch)}/{total}] 已存储")

    # Chroma 新版本已自动持久化，无需手动调用 persist()
    print(f"[OK] 已成功存入向量数据库")

    return vector_store


def clear_vector_store(persist_directory: Optional[str] = None) -> None:
    """
    清空向量数据库（删除所有数据）

    用途：
        - 重新构建索引时需要清空旧数据
        - 测试时清理环境

    注意：
        Windows 下 Chroma 客户端会占用文件锁，直接删除目录容易报 WinError 32。
        这里改为删除 collection 内所有文档（保留 collection），避免破坏 chain/retriever 的引用。
    """
    import shutil
    import time

    db_path = persist_directory or config.VECTOR_DB_PATH

    if not os.path.exists(db_path):
        print("向量数据库目录不存在，无需清空")
        return

    # 步骤 1：删除 collection 内所有文档（保留 collection 本身，避免引用失效）
    try:
        vs = get_vector_store(db_path)
        try:
            data = vs._collection.get()
            ids = data.get("ids", []) if data else []
            if ids:
                vs.delete(ids=ids)
                print(f"[DEL] 已清空向量数据库，删除 {len(ids)} 条文档: {db_path}")
            else:
                print(f"[DEL] 向量数据库为空，无需清空: {db_path}")
        except Exception as e:
            logger.warning(f"删除文档失败，尝试删除 collection: {e}")
            if hasattr(vs, "delete_collection"):
                vs.delete_collection()
                print(f"[DEL] 已删除向量数据库 collection: {db_path}")
        # 关闭 Chroma 客户端，释放 Windows 文件锁
        if hasattr(vs, "_client") and hasattr(vs._client, "close"):
            vs._client.close()
    except Exception as e:
        logger.warning(f"清空 collection 失败，尝试删除目录: {e}")

    # 步骤 2：尝试删除持久化目录（Windows 下可能因文件锁需要重试）
    max_retries = 5
    for i in range(max_retries):
        try:
            shutil.rmtree(db_path)
            print(f"[DEL] 已清空向量数据库目录: {db_path}")
            return
        except PermissionError as e:
            if i < max_retries - 1:
                logger.warning(f"目录被占用，{0.5 * (i + 1)}s 后重试...")
                time.sleep(0.5 * (i + 1))
            else:
                logger.warning(f"无法删除数据库目录（可能仍被占用），但数据已清空: {e}")
                print(f"[WARN] 向量数据库数据已清空，但目录文件未能完全删除: {e}")
        except Exception as e:
            logger.warning(f"删除数据库目录失败: {e}")
            print(f"[WARN] 向量数据库数据已清空，但目录删除失败: {e}")
            return


# ==================== 快速测试 ====================
if __name__ == "__main__":

    # 测试：创建两个测试文本块，存入向量数据库，再搜索
    test_chunks = [
        Document(page_content="LangChain 是一个用于开发 LLM 应用的框架。", metadata={"source": "test1"}),
        Document(page_content="Python 是一种流行的编程语言。", metadata={"source": "test2"}),
        Document(page_content="RAG 技术可以让大模型回答私有数据的问题。", metadata={"source": "test3"}),
    ]

    # 先清空旧数据
    clear_vector_store("./data/vector_db_test")

    # 添加文档
    vs = add_documents_to_vector_store(test_chunks, "./data/vector_db_test")

    # 搜索测试
    results = vs.similarity_search("什么是 RAG？", k=2)
    print(f"\n搜索 '什么是 RAG？' 的结果:")
    for i, doc in enumerate(results):
        print(f"[{i}] {doc.page_content} (来源: {doc.metadata['source']})")
