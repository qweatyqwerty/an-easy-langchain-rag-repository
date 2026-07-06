"""
src/text_splitter.py - 文本切片模块

职责：
    将长文档切割成多个短小的文本块（Chunk）。

为什么需要切片？
    LLM 有上下文长度限制（如 4K、8K、128K tokens），无法一次性处理整本书。
    同时，向量数据库检索时，块越小，语义越集中，检索精度越高。

切片策略：
    使用 RecursiveCharacterTextSplitter（递归字符文本切片器），它是 LangChain 推荐的标准做法。
    原理：按优先级递归尝试分割符 ["\n\n", "\n", "。", " ", ""]，优先在段落边界切分，
          如果段落还太长，就在句子边界切，以此类推。

关键参数：
    - chunk_size: 每个块的最大长度（字符数）
    - chunk_overlap: 相邻块之间的重叠长度，保证上下文连贯
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import List
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
import config


def get_text_splitter() -> RecursiveCharacterTextSplitter:
    """
    获取文本切片器实例

    返回：
        RecursiveCharacterTextSplitter: 配置好的切片器

    配置说明：
        - chunk_size=500: 每个块最多 500 个字符（约 250 个中文汉字）
        - chunk_overlap=100: 相邻块重叠 100 个字符，避免信息丢失
        - length_function=len: 用字符数计算长度（也可用 tiktoken 计算 token 数）
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=config.CHUNK_SIZE,       # 从配置文件读取
        chunk_overlap=config.CHUNK_OVERLAP, # 从配置文件读取
        length_function=len,                # 使用字符长度
        # 分割符优先级：先按双换行（段落），再按单换行，再按句号，再按空格
        separators=["\n\n", "\n", "。", " ", ""],
    )
    return splitter


def split_documents(documents: List[Document]) -> List[Document]:
    """
    将文档列表切分成多个文本块

    参数：
        documents: 原始文档列表（每个 Document 可能很长）

    返回：
        List[Document]: 切分后的文本块列表
        - 每个块的 page_content 长度不超过 chunk_size
        - metadata 会继承原始文档的 metadata，并添加切片信息

    使用示例：
        >>> raw_docs = load_document("论文.pdf")      # 假设有 10 页
        >>> chunks = split_documents(raw_docs)        # 可能切成 50 个块
        >>> print(f"原始 {len(raw_docs)} 页 → 切分为 {len(chunks)} 块")
    """
    splitter = get_text_splitter()

    # split_documents 方法会：
    # 1. 遍历每个 Document
    # 2. 按分割符递归切分 page_content
    # 3. 为每个新块复制原始 metadata（保持 source、page 等信息）
    chunks = splitter.split_documents(documents)

    return chunks


# ==================== 快速测试 ====================
if __name__ == "__main__":
    # 测试切片功能
    test_text = "这是一段很长的测试文本。" * 100  # 构造一个长文本

    test_doc = Document(
        page_content=test_text,
        metadata={"source": "test.txt"}
    )

    chunks = split_documents([test_doc])
    print(f"原始文本长度: {len(test_text)} 字符")
    print(f"切分后块数: {len(chunks)}")
    print(f"每块长度: {[len(c.page_content) for c in chunks]}")
    print(f"\n第一块内容预览: {chunks[0].page_content[:100]}...")
