"""
src/hybrid_retriever.py - 混合检索模块

职责：
    结合向量检索（语义相似度）和 BM25 关键词检索，提升召回率和精度。

混合检索原理：
    向量检索擅长找语义相关但关键词不同的内容（如"汽车"和"轿车"）。
    BM25 关键词检索擅长找包含精确关键词的内容（如"LangChain""RAG"）。
    两者结合可以互补，覆盖更多相关文档。

融合策略 - RRF (Reciprocal Rank Fusion)：
    对每个检索结果的排名取倒数后求和，得分越高排名越靠前。
    score = Σ(1 / (k + rank_i))
    其中 k 是常数（通常取 60），rank_i 是该文档在第 i 个检索器中的排名。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import List
from langchain_core.documents import Document
from rank_bm25 import BM25Okapi

try:
    import jieba
    JIEBA_AVAILABLE = True
except ImportError:
    JIEBA_AVAILABLE = False

from src.retriever import get_retriever
from src.vector_store import get_vector_store
from src.utils import logger


class HybridRetriever:
    """
    混合检索器：向量检索 + BM25 关键词检索
    """

    def __init__(self, vector_weight: float = 0.6, bm25_weight: float = 0.4, k: int = 60):
        """
        初始化混合检索器

        参数：
            vector_weight: 向量检索结果权重（0~1）
            bm25_weight: BM25 检索结果权重（0~1）
            k: RRF 融合常数，通常取 60
        """
        self.vector_weight = vector_weight
        self.bm25_weight = bm25_weight
        self.k = k
        self.bm25 = None
        self.documents = []
        self.retriever = get_retriever()

    def _tokenize(self, text: str) -> List[str]:
        """中文分词"""
        if JIEBA_AVAILABLE:
            return list(jieba.cut(text))
        else:
            # fallback: 简单按空格和标点分词
            import re
            return re.findall(r'\w+', text)

    def build_bm25_index(self, documents: List[Document]) -> None:
        """
        基于文档列表构建 BM25 索引

        参数：
            documents: 文档列表（通常是被切分后的 chunks）
        """
        self.documents = documents
        tokenized_docs = [self._tokenize(doc.page_content) for doc in documents]
        self.bm25 = BM25Okapi(tokenized_docs)
        logger.info(f"BM25 索引构建完成，共 {len(documents)} 个文档")

    def bm25_search(self, query: str, top_k: int = 5) -> List[Document]:
        """
        使用 BM25 检索相关文档

        参数：
            query: 查询字符串
            top_k: 返回文档数量

        返回：
            相关文档列表
        """
        if self.bm25 is None:
            logger.warning("BM25 索引未构建，尝试从向量数据库加载...")
            self._load_docs_from_vector_store()

        if self.bm25 is None:
            logger.error("BM25 索引构建失败")
            return []

        tokenized_query = self._tokenize(query)
        scores = self.bm25.get_scores(tokenized_query)

        # 按得分排序，取 Top-K
        top_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:top_k]
        results = [self.documents[i] for i in top_indices]
        return results

    def _load_docs_from_vector_store(self) -> None:
        """从向量数据库加载所有文档构建 BM25 索引"""
        try:
            vs = get_vector_store()
            # 获取所有数据
            data = vs._collection.get()
            if data and "documents" in data:
                docs = []
                for i, content in enumerate(data["documents"]):
                    meta = data["metadatas"][i] if data["metadatas"] else {}
                    docs.append(Document(page_content=content, metadata=meta))
                self.build_bm25_index(docs)
        except Exception as e:
            logger.error(f"从向量数据库加载文档失败: {e}")

    def hybrid_search(self, query: str, top_k: int = 5) -> List[Document]:
        """
        混合检索：向量检索 + BM25，使用 RRF 融合排名

        参数：
            query: 查询字符串
            top_k: 返回文档数量

        返回：
            融合排序后的相关文档列表
        """
        # 1. 向量检索
        vector_results = self.retriever.invoke(query)
        logger.info(f"向量检索召回 {len(vector_results)} 个结果")

        # 2. BM25 检索
        bm25_results = self.bm25_search(query, top_k=top_k * 2)
        logger.info(f"BM25 检索召回 {len(bm25_results)} 个结果")

        # 3. RRF 融合
        fused = self._rrf_fuse(vector_results, bm25_results, top_k)
        logger.info(f"RRF 融合后返回 {len(fused)} 个结果")
        return fused

    def _rrf_fuse(self, vector_results: List[Document], bm25_results: List[Document], top_k: int) -> List[Document]:
        """
        RRF (Reciprocal Rank Fusion) 融合两种检索结果

        公式: score = vector_weight * Σ(1/(k+rank_vec)) + bm25_weight * Σ(1/(k+rank_bm25))
        """
        doc_scores = {}
        doc_map = {}

        # 给每个文档一个唯一标识（用 content 哈希 + source）
        def doc_id(doc):
            return f"{doc.page_content[:50]}|{doc.metadata.get('source', '')}"

        # 向量检索排名
        for rank, doc in enumerate(vector_results):
            d_id = doc_id(doc)
            score = self.vector_weight * (1.0 / (self.k + rank + 1))
            doc_scores[d_id] = doc_scores.get(d_id, 0) + score
            doc_map[d_id] = doc

        # BM25 排名
        for rank, doc in enumerate(bm25_results):
            d_id = doc_id(doc)
            score = self.bm25_weight * (1.0 / (self.k + rank + 1))
            doc_scores[d_id] = doc_scores.get(d_id, 0) + score
            doc_map[d_id] = doc

        # 按得分排序
        sorted_docs = sorted(doc_scores.items(), key=lambda x: x[1], reverse=True)
        results = [doc_map[d_id] for d_id, _ in sorted_docs[:top_k]]
        return results


# ==================== 便捷函数 ====================

def get_hybrid_retriever() -> HybridRetriever:
    """获取已构建好索引的混合检索器"""
    hr = HybridRetriever()
    hr._load_docs_from_vector_store()
    return hr
