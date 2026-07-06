# RAG 知识库问答系统 - 代码详解教程

> 本教程面向初学者，逐模块讲解项目代码，帮助你理解 RAG 的完整实现。

---

## 一、项目架构总览

```
用户提问
    |
    v
+-------------------+     +-------------------+     +-------------------+
|  1. 检索器        | --> |  2. 提示词组装    | --> |  3. LLM 生成答案  |
|  (Retriever)      |     |  (Prompt Template)|     |  (ChatZhipuAI)    |
+-------------------+     +-------------------+     +-------------------+
    ^                                                        |
    |                                                        v
+------------+     +------------+     +------------+     +-------+
| data/raw/  | -->| 文本切片   | -->| 向量数据库 | -->| 答案  |
| (原始文档) |     | (Splitter) |     | (ChromaDB) |     |       |
+------------+     +------------+     +------------+     +-------+
```

### 数据流（Indexing 阶段）

```
原始文档(PDF/TXT/MD)
    |
    v
Document Loader  (src/document_loader.py)  -->  Document 对象列表
    |
    v
Text Splitter    (src/text_splitter.py)    -->  Chunk 列表（小文本块）
    |
    v
Embedding 模型   (src/llm.py)              -->  2048 维向量
    |
    v
Vector Store     (src/vector_store.py)     -->  ChromaDB（持久化存储）
```

### 数据流（Query 阶段 - 基础版）

```
用户问题
    |
    +---> Embedding 向量化 ----------------------------------------+
    |                                                              |
    v                                                              v
Retriever (src/retriever.py)  -->  相似度搜索  -->  Top-K 相关文本块
    |                                                              |
    +---------------------> 组装提示词 <---------------------------+
                                |
                                v
                        LLM (src/llm.py)
                                |
                                v
                            生成答案
```

### 数据流（Query 阶段 - Phase 5 增强版）

```
用户问题
    |
    +--> Query Rewriter (src/query_rewriter.py) --> 精确查询
    |
    v
+---------------------+     +---------------------+
| 向量检索 (ChromaDB) |     | BM25 关键词检索     |
| src/retriever.py    |     | src/hybrid_         |
|                     |     | retriever.py        |
+----------+----------+     +----------+----------+
           |                           |
           v                           v
        Top-K 结果                 Top-K 结果
           |                           |
           +----------+  +-------------+
                      |  |
                      v  v
                RRF 融合排名
                      |
                      v
            混合检索结果 (Top-K)
                      |
                      v
            Reranker (src/reranker.py)
            LLM 评分 0-10，重排序
                      |
                      v
            精排后结果 (Top-K)
                      |
                      +--> 组装提示词 --> LLM --> 答案 + 来源
```

---

## 二、配置文件：config.py

```python
ZHIPU_API_KEY = "你的智谱API Key"
LLM_MODEL = "glm-4-flash"       # 免费模型，适合测试
EMBEDDING_MODEL = "embedding-3"  # 智谱 Embedding 模型
CHUNK_SIZE = 500                 # 每个文本块最大 500 字符
CHUNK_OVERLAP = 100              # 相邻块重叠 100 字符
RETRIEVER_TOP_K = 5              # 检索时返回 5 个最相关片段
```

**为什么参数这样设计？**

| 参数 | 取值 | 原因 |
|------|------|------|
| `CHUNK_SIZE=500` | 约 250 个汉字 | 中文场景下，500 字符通常包含 1-2 个完整段落，语义集中 |
| `CHUNK_OVERLAP=100` | 20% 重叠 | 保证边界信息不丢失，如"RAG的基本流程包括：1. 文档加载..."不会被切断 |
| `RETRIEVER_TOP_K=5` | 5 个片段 | 既能提供足够上下文（约 2500 字符），又不会超出 LLM 上下文限制 |

---

## 三、逐模块详解

### 3.1 文档加载器：src/document_loader.py

**职责**：把磁盘上的文件（PDF、TXT、MD）读入内存，转成 LangChain 的 `Document` 对象。

**Document 对象结构**：
```python
Document(
    page_content="文档的实际文本内容",
    metadata={"source": "文件路径", "page": 1}  # 附加信息
)
```

**核心函数**：

```python
def load_document(file_path: str) -> List[Document]:
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".txt" or ext == ".md":
        loader = TextLoader(file_path, encoding="utf-8")
    elif ext == ".pdf":
        loader = PyPDFLoader(file_path)  # 按页解析，每页一个 Document
    # ...
    return loader.load()
```

**为什么用 metadata？**

后续检索到某个 Chunk 时，可以通过 `doc.metadata["source"]` 告诉用户"这个答案来自哪个文件的第几页"，实现**溯源**（Phase 3.4 的功能）。

**批量加载**：
```python
def load_documents_from_directory(dir_path: str) -> List[Document]:
    # 遍历目录，自动过滤 .txt/.pdf/.md，逐个调用 load_document()
```

---

### 3.2 文本切片器：src/text_splitter.py

**职责**：把长文档切成小文本块（Chunks）。这是 RAG 的关键步骤。

**为什么必须切片？**

1. **LLM 有上下文限制**：glm-4-flash 最大支持 128K tokens，但整本书可能有上百万字
2. **向量检索精度**：一个 Chunk 对应一个向量。Chunk 越大，包含的主题越多，向量越"模糊"，检索精度越低
3. **成本控制**：调用 Embedding API 和 LLM API 都按 token 数计费，小 Chunk 更省钱

**使用的策略**：`RecursiveCharacterTextSplitter`（递归字符切片）

```python
splitter = RecursiveCharacterTextSplitter(
    chunk_size=500,       # 每个块最多 500 字符
    chunk_overlap=100,    # 相邻块重叠 100 字符
    separators=["\n\n", "\n", "。", " ", ""],
    # 分割优先级：先按段落(\\n\\n)，再按行(\\n)，再按句号，再按空格，最后强制切
)
```

**切片过程示例**：

```
原始文本（1200 字符）：
  "LangChain是一个框架。它提供了很多工具。\n\nRAG是一种技术。"

切分后：
  Chunk 1: "LangChain是一个框架。它提供了很多工具。" (340 字符)
  Chunk 2: "它提供了很多工具。\n\nRAG是一种技术。"   (360 字符，与 Chunk 1 重叠 "它提供了很多工具。")
```

**overlap 的作用**：

假设关键信息跨越两个 Chunk 的边界：
```
"...RAG的基本流程包括：1. 文档加载 2. 文本切片"
```
如果没有 overlap，可能切成：
```
Chunk A: "...RAG的基本流程包括：1. 文档加载"
Chunk B: "2. 文本切片..."
```
用户问"RAG的流程有哪些？"，只检索到 Chunk A，就会漏掉第 2 步。有了 overlap，两个 Chunk 都包含完整信息。

---

### 3.3 大模型封装：src/llm.py

**职责**：封装对智谱 AI API 的调用，提供两个实例：
1. **LLM**：`ChatZhipuAI` —— 用于对话和生成答案
2. **Embedding**：`ZhipuAIEmbeddings` —— 用于把文本转成向量

**为什么封装？**

```python
# 不封装：业务代码直接依赖智谱
from langchain_community.chat_models import ChatZhipuAI
llm = ChatZhipuAI(zhipuai_api_key="...", model="glm-4-flash")

# 封装后：业务代码只依赖 get_llm()
from src.llm import get_llm
llm = get_llm()  # 配置集中管理，切换模型只需改 config.py
```

**Embedding 是什么？**

Embedding（嵌入）是将文本映射到高维向量空间的数学技术。语义相近的文本，在向量空间中的距离也近。

```python
embeddings = get_embeddings()
vector = embeddings.embed_query("LangChain 框架")  # 返回 2048 个浮点数
# 如: [-0.0113, 0.0118, -0.0189, 0.0052, -0.014, ...]
```

智谱的 `embedding-3` 模型输出 2048 维向量。你也可以用 OpenAI 的 `text-embedding-3-small`（1536 维），只需改 config.py 中的模型名和维度。

---

### 3.4 向量数据库：src/vector_store.py

**职责**：将文本块的向量持久化存储，并提供增删查改能力。

**为什么选 ChromaDB？**

| 特性 | ChromaDB | FAISS | Milvus |
|------|----------|-------|--------|
| 安装难度 | pip 一键安装 | 需要编译 | 需部署服务 |
| 持久化 | 自动保存到磁盘 | 需手动序列化 | 服务端持久化 |
| 适用场景 | 学习/中小型项目 | 高性能本地检索 | 大规模生产 |
| 与 LangChain 集成 | 原生支持 | 原生支持 | 需额外配置 |

**核心代码**：

```python
def get_vector_store(persist_directory: str = None) -> Chroma:
    return Chroma(
        embedding_function=get_embeddings(),  # 用于新文本的向量化
        persist_directory=db_path,            # 数据存储路径
    )

def add_documents_to_vector_store(documents: List[Document]):
    vector_store = get_vector_store()
    vector_store.add_documents(documents)  # 自动向量化 + 存储
```

**ChromaDB 内部做了什么？**

1. 对每个 Document 调用 `embedding_function`，得到 2048 维向量
2. 将（向量, 原始文本, metadata）存入 SQLite 数据库
3. 构建近似最近邻索引（ANN），加速相似度搜索
4. 自动持久化到 `./data/vector_db/` 目录

**数据存储结构**：
```
data/vector_db/
  chroma.sqlite3      # 主数据库文件
  <uuid>/
    data_level0.bin   # 向量数据
    header.bin        # 索引头信息
    length.bin        # 向量长度信息
```

---

### 3.5 检索器：src/retriever.py

**职责**：根据用户问题，从向量数据库中召回最相关的文本块。

**核心逻辑**：

```python
def get_retriever(vector_store=None, top_k=None):
    vs = vector_store or get_vector_store()
    return vs.as_retriever(
        search_type="similarity",           # 余弦相似度
        search_kwargs={"k": top_k or 5},    # 返回 Top-K
    )
```

**检索过程**：

```
用户问题: "什么是 RAG？"
    |
    v
Embedding 模型 --> 问题向量 Q (2048 维)
    |
    v
在向量数据库中计算 Q 与所有 Chunk 向量的余弦相似度
    |
    v
排序后取 Top-K
    |
    v
返回对应的文本块（带 metadata）
```

**余弦相似度公式**：

```
cos(θ) = (A · B) / (|A| × |B|)
```

- 值为 1：两个向量方向完全相同（语义完全一致）
- 值为 0：两个向量正交（完全不相关）
- 值为 -1：两个向量方向相反

实际应用中，通常返回 0.6~0.9 之间的值。

---

### 3.6 RAG 链组装：src/chain.py

**职责**：将 LLM、检索器、提示词模板组装成一个完整的处理流水线（Chain）。

这是整个项目的**核心引擎**。

#### 3.6.1 基础 RAG Chain（get_rag_chain）

```python
def get_rag_chain():
    llm = get_llm()
    retriever = get_retriever()

    system_prompt = """你是一个专业的知识库问答助手。请根据以下检索到的上下文信息，回答用户的问题。
...
上下文信息：\n{context}"""

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        ("human", "{input}"),
    ])

    # create_stuff_documents_chain: 将检索到的文档"塞"进提示词，发给 LLM
    question_answer_chain = create_stuff_documents_chain(llm, prompt)

    # create_retrieval_chain: 先检索，再问答
    # 输出: {"input": "...", "context": [Document, ...], "answer": "..."}
    rag_chain = create_retrieval_chain(retriever, question_answer_chain)

    return rag_chain
```

**为什么用 `create_retrieval_chain`？**

相比纯 LCEL 组装，`create_retrieval_chain` 的优势：
1. **自动保留 source_documents**：输出中自带 `context` 字段，包含检索到的原始 Document 列表
2. **代码更简洁**：无需手动拼接 `retriever | format_docs | prompt | llm`
3. **与对话式 Chain 保持一致**：`get_chat_chain()` 也使用 `create_retrieval_chain`，统一心智模型

**数据流**：

```
用户输入 "什么是RAG？"
    |
    v
  create_retrieval_chain
    |---> retriever.invoke("什么是RAG？")  --> [Doc1, Doc2, Doc3]
    |                                          |
    |                                          v
    |---> create_stuff_documents_chain  <--  将 Doc1+Doc2+Doc3 塞进 prompt
    |       |
    |       v
    |     llm.invoke(prompt)  -->  "RAG是检索增强生成..."
    |       |
    |       v
    |     {"answer": "RAG是...", "context": [Doc1, Doc2, Doc3]}
    v
  返回完整结果（含溯源所需的 source documents）
```

#### 3.6.2 对话式 RAG Chain（get_chat_chain）

基础 Chain 的问题是：**没有记忆**。

用户问："什么是 LangChain？"
用户再问："它有什么优缺点？"  -- 这里的"它"指 LangChain，但基础 Chain 不知道。

**解决方案**：`create_history_aware_retriever`

```python
# 步骤 1：将用户问题 + 历史记录 --> 改写为独立问题
history_aware_retriever = create_history_aware_retriever(
    llm, retriever, contextualize_q_prompt
)

# 步骤 2：用改写后的问题检索，再生成答案
question_answer_chain = create_stuff_documents_chain(llm, qa_prompt)
rag_chain = create_retrieval_chain(history_aware_retriever, question_answer_chain)

# 步骤 3：包装为带会话记忆的 Chain
conversational_rag_chain = RunnableWithMessageHistory(
    rag_chain,
    get_session_history,     # 从内存/Redis 中获取历史
    input_messages_key="input",
    history_messages_key="chat_history",
    output_messages_key="answer",
)
```

**多轮对话示例**：

```
Round 1:
  用户: "什么是 LangChain？"
  改写: "什么是 LangChain？"  （无历史，不变）
  检索: [关于 LangChain 的文档]
  回答: "LangChain 是一个用于开发 LLM 应用的框架..."

Round 2:
  用户: "它有什么优缺点？"
  改写: "LangChain 框架有什么优缺点？"  （根据历史补全"它"的指代）
  检索: [关于 LangChain 优缺点的文档]
  回答: "优点：模块化、生态丰富... 缺点：学习曲线陡峭..."
```

**会话存储**：

```python
store = {}  # 内存中的会话存储（实际生产环境用 Redis）

def get_session_history(session_id: str):
    if session_id not in store:
        store[session_id] = ChatMessageHistory()
    return store[session_id]
```

---

## 四、Phase 3 功能增强详解

### 4.1 多轮对话记忆（3.1 & 3.2）

**核心问题**：基础 RAG 没有记忆。用户问"什么是 LangChain？"后再问"它有什么优缺点？"，基础 Chain 不知道"它"指什么。

**解决方案**：`create_history_aware_retriever`

```python
# 1. 历史感知检索器：根据对话历史改写问题
history_aware_retriever = create_history_aware_retriever(
    llm, retriever, contextualize_q_prompt
)

# 2. 组装完整 Chain
rag_chain = create_retrieval_chain(history_aware_retriever, question_answer_chain)

# 3. 包装为带记忆的 Chain
conversational_rag_chain = RunnableWithMessageHistory(
    rag_chain,
    get_session_history,    # 从内存中获取历史
    input_messages_key="input",
    history_messages_key="chat_history",
    output_messages_key="answer",
)
```

**改写效果示例**：

| Round | 用户输入 | 改写后的问题 |
|-------|----------|-------------|
| 1 | "什么是 RAG？" | "什么是 RAG？"（无历史，不变） |
| 2 | "它有什么优缺点？" | "RAG 有什么优缺点？"（补全指代） |
| 3 | "详细解释第二点" | "RAG 的缺点中第二点是什么？"（结合历史） |

**会话存储**：

```python
store = {}  # 内存存储（生产环境用 Redis）

def get_session_history(session_id: str):
    if session_id not in store:
        store[session_id] = ChatMessageHistory()
    return store[session_id]
```

### 4.2 多文档批量上传（3.3）

**Web 界面**：Gradio 的 `File` 组件设置 `file_count="multiple"`

```python
file_output = gr.File(file_count="multiple", label="上传文档")

def handle_upload(files):
    for file in files:
        shutil.copy(file.name, "./data/raw/")
    build_index()
```

**CLI 模式**：`load_documents_from_directory()` 自动加载目录下所有支持的文件。

### 4.3 检索结果溯源（3.4）

**核心实现**：利用 `create_retrieval_chain` 输出中的 `context` 字段

```python
result = chain.invoke({"input": "什么是 RAG？"})
answer = result["answer"]           # LLM 生成的答案
sources = result["context"]         # List[Document]，检索到的原始片段

# 提取来源文件
for doc in sources:
    print(doc.metadata["source"])   # 如: "./data/raw/test_rag_doc.txt"
    print(doc.metadata.get("page")) # 如: 3 (PDF 页码)
```

**来源格式化**（`main.py` 中的 `_format_sources`）：

```python
def _format_sources(context_docs):
    sources = []
    for doc in context_docs:
        src = doc.metadata.get("source", "未知来源")
        page = doc.metadata.get("page", None)
        if page:
            sources.append(f"{src} (第{page}页)")
        else:
            sources.append(src)
    # 去重并保持顺序
    return " | ".join(unique_sources)
```

**展示效果**：

```
AI: RAG 是检索增强生成...
[来源] ./data/raw/test_rag_doc.txt | ./data/raw/README.md
```

---

## 五、主程序：main.py

**两种运行模式**：

### 命令行模式（默认）
```bash
python main.py
```

交互逻辑：
```
1. 启动时自动构建索引（加载 data/raw/ 下所有文档）
2. 等待用户输入问题
3. 调用对话式 Chain 生成答案 + 显示来源
4. 输入 'rebuild' 重建索引，输入 'quit' 退出
```

### Web 界面模式
```bash
python main.py --mode web
```

功能：
- 左侧**多文件上传**，自动构建索引
- 右侧聊天对话，**显示引用来源**
- 基于 Gradio，浏览器访问 `http://localhost:7860`

---

## 六、Phase 4 & 5 进阶功能详解

### 6.1 日志与异常处理（4.3）

**src/utils.py** 提供统一的日志配置：

```python
from src.utils import logger

logger.info("信息日志")
logger.warning("警告日志")
logger.error("错误日志")
```

输出格式：`2026-06-01 14:30:00 [INFO] rag_app: 信息日志`

### 6.2 混合检索（5.1）

**原理**：向量检索找语义相似，BM25 找关键词匹配，两者互补。

**RRF 融合公式**：
```
score = 0.6 * (1/(60 + vec_rank)) + 0.4 * (1/(60 + bm25_rank))
```

**使用**：在 `config.py` 中设置 `ENABLE_HYBRID_RETRIEVAL = True`

### 6.3 查询重写（5.2）

**作用**：将口语化问题改写为精确检索查询。

```python
from src.query_rewriter import rewrite_query

rewrite_query("LangChain 是个啥？")
# -> "LangChain 框架的定义、核心功能以及主要应用场景是什么？"
```

### 6.4 重排序（5.3）

**作用**：对粗排结果用 LLM 评估相关性，重新排序。

```python
from src.reranker import rerank_with_llm

reranked = rerank_with_llm("什么是RAG？", docs, top_k=3)
# LLM 给每个文档打 0-10 分，按分数排序
```

### 6.5 LangSmith 追踪（5.4）

**配置**：
```python
# config.py
ENABLE_LANGSMITH = True
LANGCHAIN_API_KEY = "你的Key"
LANGCHAIN_PROJECT = "rag-knowledge-base"
```

追踪内容：每次 Chain 调用的输入、输出、延迟、token 消耗。

---

## 七、扩展与面试要点

### 如何扩展这个项目？

| 方向 | 改动点 | 难度 |
|------|--------|------|
| 换用 DeepSeek/OpenAI | 修改 `src/llm.py` 中的模型类 | ⭐ |
| 换用 FAISS | 修改 `src/vector_store.py` 导入 `FAISS` | ⭐⭐ |
| 添加 BM25 混合检索 | 在 `src/retriever.py` 中组合向量检索 + 关键词检索 | ⭐⭐⭐ |
| 接入 Redis 存储会话 | 修改 `get_session_history()` 使用 Redis | ⭐⭐ |
| 添加重排序（Rerank） | 在检索后加一层 Rerank 模型排序 | ⭐⭐⭐ |

### 高频面试题

**Q1: RAG 的核心流程是什么？解决了 LLM 的什么问题？**

> RAG = Retrieval-Augmented Generation（检索增强生成）。
> 流程：文档加载 → 文本切片 → 向量化 → 向量存储 → 检索召回 → LLM 生成。
> 解决：知识过时、幻觉问题、私有知识无法回答。

**Q2: 为什么要做文本切片？Chunk size 和 overlap 怎么选？**

> 原因：LLM 有上下文限制；Chunk 越小向量语义越聚焦；小 Chunk 检索精度更高。
> 经验值：中文 500~1000 字符，overlap 取 10%~20%。

**Q3: Embedding 模型是什么作用？**

> 将文本映射到高维向量空间，语义相近的文本向量距离近。检索时通过向量相似度找相关内容。

**Q4: 向量数据库的工作原理是什么？**

> 存储（文本, 向量, metadata）。检索时计算查询向量与库中向量的余弦相似度，返回 Top-K。

**Q5: 多轮对话中，历史消息如何与 RAG 结合？**

> 使用 `create_history_aware_retriever` 将用户问题根据历史改写为独立问题，再用改写后的问题检索。

**Q6: 如何防止 LLM 编造答案（Hallucination）？**

> 1. 提示词约束："如果上下文中没有答案，请诚实地说无法回答"
> 2. 检索结果溯源：显示答案来自哪个文档
> 3. 设置 temperature 较低（如 0.3），减少随机性
> 4. 使用更精确的检索策略（如重排序）

**Q7: 混合检索（BM25 + 向量）的原理是什么？为什么比单一检索好？**

> 向量检索找语义相似（如"汽车"和"轿车"），BM25 找关键词匹配（精确命中"LangChain"）。
> RRF 融合：score = 0.6/(60+vec_rank) + 0.4/(60+bm25_rank)。两者互补，召回率更高。

**Q8: 查询重写和重排序分别解决什么问题？**

> 查询重写：将口语化/模糊问题（"它有什么缺点？"）改写成精确检索查询（"RAG 有什么缺点？"）。
> 重排序：对粗排召回的文档用 LLM 评估相关性，做精细排序，滤除边缘相关文档。

---

## 七、快速参考

### 文件职责速查表

| 文件 | 职责 | 核心类/函数 |
|------|------|-------------|
| `config.py` | 配置中心 | `ZHIPU_API_KEY`, `CHUNK_SIZE`, `ENABLE_HYBRID_RETRIEVAL` |
| `src/llm.py` | 大模型封装 | `get_llm()`, `get_embeddings()` |
| `src/document_loader.py` | 文档加载 | `load_document()`, `load_documents_from_directory()` |
| `src/text_splitter.py` | 文本切片 | `split_documents()` |
| `src/vector_store.py` | 向量存储 | `get_vector_store()`, `add_documents_to_vector_store()` |
| `src/retriever.py` | 检索召回 | `get_retriever()`, `retrieve_documents()` |
| `src/chain.py` | 链路组装 | `get_rag_chain()`, `get_chat_chain()`, `rewrite_user_query()` |
| `src/utils.py` | 通用工具 | `logger`, `format_sources()`, `get_vector_db_stats()` |
| `src/query_rewriter.py` | 查询重写 | `rewrite_query()`, `expand_query()` |
| `src/hybrid_retriever.py` | 混合检索 | `HybridRetriever.hybrid_search()` |
| `src/reranker.py` | 重排序 | `rerank_with_llm()` |
| `main.py` | 主入口 | `run_cli()`, `run_web()` |
| `test_llm.py` | 环境验证 | 检查 Key、依赖、LLM、Embedding |
| `test_rag_pipeline.py` | 端到端测试 | 验证完整 RAG 链路（含溯源） |
| `test_phase3.py` | Phase 3 测试 | 多轮对话、批量加载、溯源功能 |
| `test_phase45.py` | Phase 4+5 测试 | Web 界面、日志、混合检索、重排序 |

### 常用命令

```bash
# 环境验证
D:/conda_envs/torch/python.exe test_llm.py

# 端到端测试
D:/conda_envs/torch/python.exe test_rag_pipeline.py

# 命令行交互
D:/conda_envs/torch/python.exe main.py

# Web 界面
D:/conda_envs/torch/python.exe main.py --mode web
```

---

> 完成本教程后，你应该能：
> 1. 说清楚 RAG 的完整数据流（Indexing + Query）
> 2. 理解每个模块的设计意图和关键代码
> 3. 解释混合检索、查询重写、重排序的原理和实现
> 4. 独立排查和修改代码
> 5. 回答上述所有面试问题（包括 Phase 5 进阶问题）
> 6. 向面试官展示一个完整的、可运行的 RAG 项目
