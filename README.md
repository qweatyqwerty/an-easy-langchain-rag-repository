# LangChain RAG 知识库问答系统

> 本项目用于学习和实践 LangChain 框架，构建一个企业级的检索增强生成（RAG）知识库问答系统。
> **全部 5 个 Phase 已完成**，涵盖环境搭建、核心链路、功能增强、界面部署、进阶优化。

---

## 📌 项目目标

构建一个支持多文档上传、智能切片、向量检索、多轮对话的 RAG 问答系统。

- **核心能力**：用户上传文档 → 系统自动解析并建立索引 → 通过自然语言提问获取精准答案
- **技术栈**：LangChain + 智谱 GLM API + ChromaDB + Gradio
- **进阶特性**：混合检索（BM25 + 向量）、查询重写、LLM 重排序、LangSmith 追踪
- **实习价值**：覆盖 RAG 完整链路（文档解析 → 向量化 → 检索 → 生成），面试高频考点

---

## 🏗️ 项目架构

```
langchain/
├── README.md                 # 本文件：项目说明与进展
├── requirements.txt          # Python 依赖
├── config.py                 # 配置文件（API Key、模型参数、功能开关）
├── main.py                   # 主入口（CLI / Gradio Web）
├── tutorial.md               # 代码详解教程（适合学习）
├── src/                      # 核心源码
│   ├── __init__.py
│   ├── llm.py                # 大模型封装（智谱 ChatZhipuAI + Embedding）
│   ├── document_loader.py    # 文档加载（PDF、TXT、Markdown）
│   ├── text_splitter.py      # 文本切片（RecursiveCharacterTextSplitter）
│   ├── vector_store.py       # 向量数据库（ChromaDB）
│   ├── retriever.py          # 检索器（相似度 Top-K 召回）
│   ├── chain.py              # RAG Chain 组装（基础 + 对话式 + LangSmith）
│   ├── utils.py              # 通用工具（日志、格式化、状态查询）
│   ├── query_rewriter.py     # 查询重写（LLM 改写 + 查询扩展）
│   ├── hybrid_retriever.py   # 混合检索（BM25 + 向量，RRF 融合）
│   └── reranker.py           # LLM 重排序
├── data/
│   ├── raw/                  # 原始文档（用户上传至此）
│   └── vector_db/            # 向量数据库持久化文件
├── notebooks/
│   └── 01_quick_start.ipynb  # Jupyter 快速上手
└── tests/
    ├── test_llm.py           # 环境验证（Key / 依赖 / LLM / Embedding）
    ├── test_rag_pipeline.py  # 端到端 RAG 链路测试
    ├── test_phase3.py        # Phase 3 功能测试（记忆 / 溯源）
    └── test_phase45.py       # Phase 4+5 功能测试（混合检索 / 重排序）
```

---

## 🚀 快速开始

### 1. 环境准备

本项目使用 conda `torch` 环境（Python 3.11.14，位于 `D:\conda_envs\torch`）：

```bash
# 激活环境
conda activate torch

# 或直接使用全路径
D:/conda_envs/torch/python.exe --version
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 配置 API Key

1. 复制配置模板：

```bash
cp config.example.py config.py
```

2. 编辑 `config.py`，填入你的智谱 API Key：

```python
ZHIPU_API_KEY = "你的Key"
```

> 申请地址：https://open.bigmodel.cn/usercenter/apikeys
> ⚠️ `config.py` 已加入 `.gitignore`，不会提交到 Git。

### 4. 验证环境

```bash
python test_llm.py
```

预期输出：4 项测试全部通过（API Key、依赖、LLM 调用、Embedding 调用）。

### 5. 启动应用

```bash
# 命令行交互模式（默认）
python main.py

# Gradio Web 界面模式
python main.py --mode web
# 浏览器访问 http://localhost:7860
```

---

## 📋 工作计划与进展

### Phase 1：项目初始化与基础环境 ✅

| 序号 | 任务                     | 状态 | 备注                                    |
| ---- | ------------------------ | ---- | --------------------------------------- |
| 1.1  | 创建项目目录结构         | ✅   | src/, data/, notebooks/ 等              |
| 1.2  | 初始化 Python 虚拟环境   | ✅   | 使用 conda `torch` 环境               |
| 1.3  | 安装核心依赖             | ✅   | langchain、chromadb、zhipuai、gradio 等 |
| 1.4  | 申请并配置大模型 API Key | ✅   | 配置模板已就绪，用户填入 Key 即可       |
| 1.5  | 验证环境                 | ✅   | test_llm.py 全部通过                    |

### Phase 2：核心 RAG 链路实现 ✅

| 序号 | 任务                       | 状态 | 备注                                             |
| ---- | -------------------------- | ---- | ------------------------------------------------ |
| 2.1  | 文档加载器（PDF、TXT、MD） | ✅   | `src/document_loader.py`                       |
| 2.2  | 文本切片                   | ✅   | `src/text_splitter.py`，chunk=500，overlap=100 |
| 2.3  | 向量化与存储               | ✅   | `src/vector_store.py`，智谱 embedding-3        |
| 2.4  | 检索器（Top-K 召回）       | ✅   | `src/retriever.py`                             |
| 2.5  | LLM 问答链                 | ✅   | `src/chain.py`，基础 RAG + 对话式 RAG          |
| 2.6  | 端到端测试                 | ✅   | `test_rag_pipeline.py` 全部通过                |

### Phase 3：功能增强 ✅

| 序号 | 任务             | 状态 | 备注                                        |
| ---- | ---------------- | ---- | ------------------------------------------- |
| 3.1  | 多轮对话记忆     | ✅   | `RunnableWithMessageHistory`              |
| 3.2  | 对话式 RAG Chain | ✅   | `create_history_aware_retriever` 指代消解 |
| 3.3  | 多文档批量上传   | ✅   | Web 多文件上传 + CLI 目录批量加载           |
| 3.4  | 检索结果溯源     | ✅   | 显示答案来源文件和页码                      |

### Phase 4：交互界面与部署 ✅

| 序号 | 任务               | 状态 | 备注                                       |
| ---- | ------------------ | ---- | ------------------------------------------ |
| 4.1  | Gradio Web 界面    | ✅   | 多文件上传、文档列表、数据库状态、新建会话 |
| 4.2  | 界面优化           | ✅   | Markdown 来源引用、配置信息面板            |
| 4.3  | 代码重构与异常处理 | ✅   | `src/utils.py` 统一日志和格式化          |
| 4.4  | 项目文档           | ✅   | README + tutorial.md                       |

### Phase 5：进阶优化 ✅

| 序号 | 任务                    | 状态 | 备注                                  |
| ---- | ----------------------- | ---- | ------------------------------------- |
| 5.1  | 混合检索（BM25 + 向量） | ✅   | `src/hybrid_retriever.py`，RRF 融合 |
| 5.2  | 查询重写                | ✅   | `src/query_rewriter.py`             |
| 5.3  | 重排序                  | ✅   | `src/reranker.py`，LLM 评分         |
| 5.4  | LangSmith 链路追踪      | ✅   | 配置项就绪，开关控制                  |

---

## 🔑 API 密钥配置

本项目需要大模型 API Key，推荐以下平台（均有免费额度）：

| 平台       | 模型                      | 免费额度      | 申请地址                           |
| ---------- | ------------------------- | ------------- | ---------------------------------- |
| 智谱 AI    | GLM-4 / GLM-4-Flash       | 100万 tokens  | https://open.bigmodel.cn           |
| DeepSeek   | DeepSeek-V3 / DeepSeek-R1 | 1000万 tokens | https://platform.deepseek.com      |
| 阿里云百炼 | 通义千问系列              | 有免费额度    | https://bailian.console.aliyun.com |

> ⚠️ **注意**：请勿将 API Key 提交到 Git！`config.py` 已加入 `.gitignore`。

---

## 🧪 测试命令

```bash
# 环境验证（检查 Key + 依赖 + LLM + Embedding）
python test_llm.py

# 核心 RAG 链路测试（文档加载 → 切片 → 存储 → 检索 → 生成）
python test_rag_pipeline.py

# Phase 3 功能测试（多轮对话 + 溯源）
python test_phase3.py

# Phase 4+5 功能测试（Web 组件 + 混合检索 + 重排序 + LangSmith）
python test_phase45.py

# 一键运行全部测试
python test_llm.py && python test_rag_pipeline.py && python test_phase3.py && python test_phase45.py
```

---

## 📚 学习资源

- **项目教程**：[tutorial.md](tutorial.md) —— 逐模块代码详解，适合初学者系统学习
- [LangChain 官方文档](https://python.langchain.com/)
- [LangChain RAG 教程](https://python.langchain.com/docs/tutorials/rag/)
- [智谱 AI 开放平台](https://open.bigmodel.cn/)
- [DeepSeek 开放平台](https://platform.deepseek.com/)

