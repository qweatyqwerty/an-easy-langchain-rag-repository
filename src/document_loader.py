"""
src/document_loader.py - 文档加载模块

职责：
    负责从磁盘读取各种格式的文档，并将其转换为 LangChain 的 Document 对象。

支持的格式：
    - .txt  : 纯文本文件（最基础，万能格式）
    - .pdf  : PDF 文档（论文、报告、说明书等）
    - .md   : Markdown 文件（技术文档、笔记等）
    - .docx : Word 文档（简历、合同等）

LangChain Document 对象结构：
    Document(
        page_content="文档的实际文本内容",
        metadata={"source": "文件路径", "page": 1, ...}  # 附加信息
    )

为什么需要 metadata：
    metadata 记录了文档的来源信息，后续检索时可以告诉用户"答案来自哪个文件的第几页"。
"""

import os
from typing import List
from langchain_core.documents import Document
from langchain_community.document_loaders import (
    TextLoader,           # 加载 .txt / .md 文件
    PyPDFLoader,          # 加载 .pdf 文件
    Docx2txtLoader,       # 加载 .docx 文件
)


def load_document(file_path: str) -> List[Document]:
    """
    加载单个文档

    参数：
        file_path: 文档的完整路径，如 "data/raw/说明书.pdf"

    返回：
        List[Document]: 文档内容列表
        - 对于多页 PDF，每页是一个 Document
        - 对于文本文件，通常只有一个 Document

    异常：
        如果文件格式不支持，会抛出 ValueError
    """
    # 获取文件扩展名（小写，如 .pdf）
    ext = os.path.splitext(file_path)[1].lower()

    # 根据扩展名选择对应的加载器
    if ext == ".txt":
        # TextLoader 默认使用 utf-8 编码
        loader = TextLoader(file_path, encoding="utf-8")
    elif ext == ".pdf":
        # PyPDFLoader 会按页解析 PDF，每页生成一个 Document
        loader = PyPDFLoader(file_path)
    elif ext == ".md":
        # Markdown 本质是纯文本，用 TextLoader 即可
        # 如需解析结构，可安装 unstructured 后改用 UnstructuredMarkdownLoader
        loader = TextLoader(file_path, encoding="utf-8")
    elif ext == ".docx":
        # Word 文档
        loader = Docx2txtLoader(file_path)
    else:
        # 不支持的格式
        raise ValueError(f"不支持的文件格式: {ext}，目前仅支持 .txt, .pdf, .md, .docx")

    # load() 方法执行实际的文件读取和解析
    documents = loader.load()

    # 为每个 Document 补充统一的 metadata
    for doc in documents:
        # 如果 metadata 中没有 source，就设置为当前文件路径
        if "source" not in doc.metadata:
            doc.metadata["source"] = file_path

    return documents


def load_documents_from_directory(dir_path: str) -> List[Document]:
    """
    批量加载目录下的所有支持格式的文档

    参数：
        dir_path: 目录路径，如 "data/raw"

    返回：
        List[Document]: 所有文档的内容合并后的列表

    使用示例：
        >>> docs = load_documents_from_directory("data/raw")
        >>> print(f"共加载 {len(docs)} 个文档片段")
    """
    all_documents = []

    # 遍历目录下的所有文件
    for filename in os.listdir(dir_path):
        file_path = os.path.join(dir_path, filename)

        # 跳过子目录，只处理文件
        if os.path.isfile(file_path):
            # 获取扩展名，只处理支持的格式
            ext = os.path.splitext(filename)[1].lower()
            if ext in (".txt", ".pdf", ".md", ".docx"):
                try:
                    docs = load_document(file_path)
                    all_documents.extend(docs)
                    print(f"[OK] 已加载: {filename} ({len(docs)} 页/段)")
                except Exception as e:
                    print(f"[X] 加载失败: {filename}, 错误: {e}")

    return all_documents


# ==================== 快速测试 ====================
if __name__ == "__main__":
    # 测试：创建一个示例文本文件并加载
    test_dir = "./data/raw"
    os.makedirs(test_dir, exist_ok=True)

    # 写入测试文件
    test_file = os.path.join(test_dir, "test.txt")
    with open(test_file, "w", encoding="utf-8") as f:
        f.write("这是测试文档的第一段内容。\n")
        f.write("这是测试文档的第二段内容。\n")

    # 加载并打印
    docs = load_document(test_file)
    print(f"\n加载了 {len(docs)} 个 Document:")
    for i, doc in enumerate(docs):
        print(f"[{i}] 内容: {doc.page_content[:50]}...")
        print(f"    来源: {doc.metadata}")
