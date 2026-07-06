"""
src/utils.py - 通用工具模块

职责：
    提供项目中多处复用的工具函数，如日志配置、格式化、状态查询等。
"""

import os
import logging
from typing import List, Set
from langchain_core.documents import Document


# ==================== 1. 日志配置 ====================

def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """
    配置项目日志

    参数：
        level: 日志级别，默认 INFO

    返回：
        Logger 实例
    """
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger("rag_app")


# 全局 logger
logger = setup_logging()


# ==================== 2. 来源格式化 ====================

def format_sources(context_docs: List[Document]) -> str:
    """
    从检索结果中提取并格式化来源信息

    参数：
        context_docs: 检索到的 Document 列表

    返回：
        格式化的来源字符串，如 "doc1.txt (第2页) | doc2.txt"
    """
    if not context_docs:
        return ""

    sources = []
    for doc in context_docs:
        src = doc.metadata.get("source", "未知来源")
        page = doc.metadata.get("page", None)
        if page is not None:
            sources.append(f"{src} (第{page}页)")
        else:
            sources.append(src)

    # 去重并保持顺序
    seen: Set[str] = set()
    unique_sources = []
    for s in sources:
        if s not in seen:
            seen.add(s)
            unique_sources.append(s)

    return " | ".join(unique_sources)


def format_sources_markdown(context_docs: List[Document]) -> str:
    """
    以 Markdown 列表格式格式化来源（用于 Web 界面展示）

    参数：
        context_docs: 检索到的 Document 列表

    返回：
        Markdown 格式的来源列表字符串
    """
    if not context_docs:
        return ""

    # 去重
    seen: Set[str] = set()
    unique_items = []
    for doc in context_docs:
        src = doc.metadata.get("source", "未知来源")
        page = doc.metadata.get("page", None)
        key = f"{src}#{page}"
        if key not in seen:
            seen.add(key)
            unique_items.append((src, page))

    lines = ["---", "**引用来源**："]
    for i, (src, page) in enumerate(unique_items, 1):
        basename = os.path.basename(src)
        if page is not None:
            lines.append(f"{i}. `{basename}` (第{page}页)")
        else:
            lines.append(f"{i}. `{basename}`")

    return "\n".join(lines)


# ==================== 3. 数据库状态查询 ====================

def get_vector_db_stats(persist_directory: str = "./data/vector_db") -> dict:
    """
    获取向量数据库统计信息

    参数：
        persist_directory: 向量数据库路径

    返回：
        {"document_count": 文档数, "exists": 是否存在}
    """
    if not os.path.exists(persist_directory):
        return {"exists": False, "document_count": 0}

    try:
        from src.vector_store import get_vector_store
        vs = get_vector_store(persist_directory)
        # Chroma 的 collection count
        count = vs._collection.count()
        return {"exists": True, "document_count": count}
    except Exception as e:
        logger.warning(f"获取向量数据库统计信息失败: {e}")
        return {"exists": True, "document_count": -1}


# ==================== 4. 文件工具 ====================

def list_raw_documents(raw_dir: str = "./data/raw") -> List[str]:
    """
    列出 data/raw 目录下的所有支持格式的文档

    参数：
        raw_dir: 原始文档目录

    返回：
        文件名列表
    """
    if not os.path.exists(raw_dir):
        return []

    supported = (".txt", ".pdf", ".md")
    files = []
    for name in sorted(os.listdir(raw_dir)):
        if os.path.isfile(os.path.join(raw_dir, name)):
            ext = os.path.splitext(name)[1].lower()
            if ext in supported:
                files.append(name)
    return files
