# 轻答 · 智能客服工作台

轻答 面向处理产品咨询和售后问题的一线客服。收到客户反馈后，客服可以根据产品手册、FAQ 和已审核的复盘核对答复和排查步骤。需要继续跟进时，把待核项和原文证据记录到工单，方便交接。结案后的复盘经审核发布后，可供下次咨询或排查引用。

仓库附带六份虚构软件产品手册，覆盖通知投递、数据同步、报表导出和权限等售后问题。

## 启动

在仓库根目录使用 Python 3.11。首次安装依赖后，可离线运行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-relaydesk.txt
.\.venv\Scripts\python.exe -m relaydesk
```

macOS 或 Linux 使用 `.venv/bin/python` 执行同样的安装和启动命令。打开 [本地工作台](http://127.0.0.1:8765/) 或 [OpenAPI 文档](http://127.0.0.1:8765/docs)。服务首次运行会创建 `data/relaydesk.sqlite3` 并载入演示资料。可通过 `python -m relaydesk --port 8766` 修改端口。

应用显示名为「轻答」。为兼容已有部署，Python 包名、环境变量和数据库路径继续使用 `relaydesk`。

## 本地售后演示

新建独立知识库，上传有权使用的产品说明或官方 FAQ，保留来源链接和适用机型。选择「客服助手」核对答案引用，再进入「知识图谱」查看关系。普通文章可通过主题 Wiki 编译建立来源连线。需要明确分类时，将人工整理的关系单独存为 TXT，例如 `支持关系：连接异常｜属于｜网络问题。`。第三方原文和本机数据库不随仓库分发。

## 处理一条客户反馈

1. 在「演示知识库 → 客服助手」点选「客户反馈数据同步失败」。答复完成后打开引用，核对 `SYNC-429` 的处理步骤和持续失败时的升级条件。可展开「客户更新模板」，整理要向客户说明的进展和下次更新时间。
2. 点击「记录到工单」，保留已有证据和待核项。在「工单看板」记录处理进展、安排跟进时间，或导出交接单。
3. 切换到「我的知识库」或自建知识库，上传产品手册、FAQ 或排查指南。在「任务中心」查看入库状态，在「资料库」预览或限定本轮问答范围，也可以用「检索测试」核对召回片段。在自建知识库办结工单后，可审核并发布复盘。

要体验跨会话记忆，可新建会话并点击「设置答复偏好」，审核候选后在另一个会话点击「客户反馈通知没送达」。答复会应用确认过的清单格式，右侧「记忆」可查看本轮应用的偏好。也可以用 `记住：工作区连接器 = ATLAS-17` 或 `记住：术语/蓝海限速 = SYNC-429` 添加工作区事实与术语，再通过 `从记忆查找：答复格式` 回查偏好。

## LLM Wiki 与关系问答

切换到「跨文档图谱演示」，点击「队列积压告警」。助手用三个文档依次确认告警所属链路、链路升级对象和团队联系渠道，每一步都可以打开原文。也可以在侧栏打开「主题 Wiki」浏览关联出处，或在「检索测试」选择「关系图谱」单独查看路径。

打开侧栏「知识图谱」，可按主题搜索、查看一至三跳邻域、缩放和平移。实线显示原文支持的业务关系，虚线显示 LLM Wiki 主题与来源文档之间的引用。点击连线可查看证据并跳到高亮原文。主题页可直接打开该主题的图谱，停用资料后刷新图谱即可看到更新。概览和邻域最多展示 36 个节点与 64 条连线。

上传自己的资料时，用一句完整的声明登记关系，例如 `支持关系：订单同步 | 升级至 | 数据平台值班。`。支持「别名指向」「表示」「属于」「依赖」「升级至」「联系渠道」「响应目标」。常见的 `SYNC-429 表示……` 形式也可识别。入库时自动编译，主题可以导出带交叉链接和原文摘录的 Markdown。启用、停用和删除资料都会更新可查询的主题和路径。

配置聊天模型后，在「主题 Wiki」点击「用模型更新」。后台任务让模型从普通说明文中选择原文句子并归并主题，再综合同主题的不同资料。开启「新增资料自动更新」可在上传、停用、恢复或删除资料后刷新相关主题。页面展示综述版本、原文出处和关联主题，也可以导出 Markdown。模型编译会把待处理的资料发送给已配置的聊天模型，自动更新默认关闭。

选择「Wiki 问答」时，助手通过已编译的主题召回原文，再走证据问答。选择「关系路径」时，助手从当前资料中的有向关系查找完整路径，最多三跳。一般性的提问会转入原来的混合问答。 [LLM Wiki 原文](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) · [GraphRAG Local Search](https://microsoft.github.io/graphrag/query/local_search/)

## 工单与复盘

在带引用的答复上点击「记录到工单」，可新建带排查项的工单，或把证据附到已有工单。看板支持按状态、标题、工单编号和处理人查找，并汇总超过下次更新时间的工单。详情分为「排查」「证据」「动态」「复盘」，支持下载 Markdown 交接单。

在「我的知识库」或自建知识库中解决工单后，可点击「审核复盘」，调整草稿再确认发布。发布后立即可用关键词查询。配置了向量模型的知识库可以通过已有的「补建向量」任务生成向量。发布新版会停用该工单此前生成的资料，工单证据快照可继续查看。演示知识库适合体验工单和交接流程。

打开工单中的「支持报告」可在后台汇总工单、检查项、记录和已关联的 RAG 引文。报告页可按章节阅读。工单变化后点击「增量更新」，按章节输入识别受影响的自动章节。人工编辑会生成新版本，可在「历史版本与对比」查看两版差异，也可重生成单节或导出任一版本的 Word 文件。

## 设计与实现

| 能力 | 实现 |
| --- | --- |
| 多知识库工作台 | 自建知识库、搜索和归档会话、资料属性和标签、出处预览、Markdown 排查笔记 |
| 任务恢复 | 上传、向量和问答写入 SQLite 队列。Worker 租约、幂等键、重试、SSE 回放和原子提交 |
| 有界 RAG | LangGraph 拆解与改写，BM25 / 余弦召回 / RRF，错误码与原文引用检查，补足影响排查的原文条件 |
| 长期记忆 | 答复提交后独立提炼、候选审批与同主题替换、词面匹配与已确认事实的语义召回 |
| 工单与复盘 | 从答复提取待核对项，跟踪排查进度和更新期限，导出交接单，审核后写回知识库 |
| 版本化支持报告 | 工单与 RAG 证据快照分章节生成，按输入变化增量更新，人工编辑、对比、Word 模板导出 |
| 检索性能 | 版本化索引快照、批量 NumPy 精确召回，以及可选 pgvector HNSW |
| LLM Wiki 与关系问答 | 按来源编号提炼，跨文档综述增量编译，原文引证与三跳关系路径 |

详见 [架构与运行边界](docs/architecture.md)。默认用单个命令启动本地 API 和 Worker。需要分进程运行时，在两个终端执行下面的命令，使用同一配置和 SQLite 路径。

```bash
python -m relaydesk --external-worker
python -m relaydesk --worker-only
```

## 可选模型接入

复制 `.env.example` 为 `.env`，然后填写模型配置。聊天和向量模型可以独立启用。

| 环境变量 | 用途 |
| --- | --- |
| `RELAYDESK_API_BASE` | OpenAI 兼容基地址，包含 `/v1` 等版本路径 |
| `RELAYDESK_API_KEY` | 模型接口要求的密钥，本机免鉴权服务可留空 |
| `RELAYDESK_CHAT_MODEL` | 聊天模型名称 |
| `RELAYDESK_EMBEDDING_MODEL` | 支持批量输入的向量模型名称 |
| `RELAYDESK_JSON_MODE` | 接口支持 `json_object` 时可置为 `1` |
| `RELAYDESK_MODEL_TIMEOUT` | 单次模型请求的读取超时，默认 35 秒 |
| `RELAYDESK_DB` | 本地数据库路径 |

一组已在本机联调的 Ollama 配置如下。使用前确保模型已安装，且 Ollama 运行在本机。

```dotenv
RELAYDESK_API_BASE=http://127.0.0.1:11434/v1
RELAYDESK_CHAT_MODEL=qwen2.5:1.5b
RELAYDESK_EMBEDDING_MODEL=qwen3-embedding:0.6b
RELAYDESK_JSON_MODE=1
RELAYDESK_MODEL_TIMEOUT=90
```

配置后可在知识库点击「补建向量」。留空模型配置时使用原文摘录，并继续支持本地记忆和任务。使用云模型时，模型接口会接收本轮所需的查询、相关证据或记忆背景。

在「工作区记忆 → 记忆策略」中打开模型建议，可在答复提交后启动独立的提炼任务，在任务中心查看处理结果。提炼使用用户当轮发言及相关已确认记忆，候选需要人工确认。配置向量模型后，助手也可以用同义提问召回已确认的工作区事实。

## 可选 PostgreSQL 向量索引

默认的 NumPy 路径在本机做精确召回。体验 pgvector 时，在已配置向量模型的基础上运行以下命令。

~~~powershell
docker compose -f compose.pgvector.yml up -d --wait
python -m pip install -r requirements-relaydesk-pgvector.txt
$env:RELAYDESK_PGVECTOR_DSN = 'postgresql://relaydesk:relaydesk-local@127.0.0.1:55438/relaydesk'
python -m relaydesk
~~~

也可将连接配置写入 `.env` 中。分进程运行时，API 和 Worker 使用同一个 SQLite 路径和 PostgreSQL 连接地址。接入现有数据库时，先安装 pgvector 0.8 或更高版本，执行 `CREATE EXTENSION IF NOT EXISTS vector`，并使用在目标 schema 有建表权限的账号。

在资料库点击「补建向量」后，打开「检索测试」并选择「向量」。检索测试与助手进度会显示本轮的向量后端。首次使用时，系统将当前工作区的向量批量写入 PostgreSQL 并建立索引。SQLite 保存原始资料和向量，PostgreSQL 保存可重建的向量索引。限定资料或 PostgreSQL 暂不可用时使用本地精确向量召回。

## 可复现的验证

```bash
python -m unittest discover -s tests -v
python -m relaydesk.evaluate --check
python -m relaydesk.knowledge_eval --check
python -m relaydesk.benchmark
python -m relaydesk.vector_benchmark
python -m relaydesk.process_probe
python -m relaydesk.soak --minutes 5 --journal data/soak-local.jsonl
```

| 虚构离线题集，6 份手册和 19 个片段 | 本机结果 |
| --- | ---: |
| 答复状态正确 | 27 / 27 |
| 引用标注章节 | 23 / 23 |
| 无证据题拒答 | 5 / 5 |
| 摘录可逐字回查 | 23 / 23 |
| 保留标注条件 | 15 / 15 |

1800 个合成片段与 60 次查询的本机检索微基准中，每次重建索引的中位耗时约 31.0 ms，复用索引快照后约 3.6 ms。该数据仅测量本地索引和召回。

使用 `python -m relaydesk.vector_benchmark --pgvector --chunks 50000 --dimensions 128` 对照 PostgreSQL 精确扫描与 HNSW，命令从进程环境读取 `RELAYDESK_PGVECTOR_DSN`。在本机 50,000 条合成向量的测试中，HNSW 将 PostgreSQL 查询 P95 从 12.20 ms 降到 1.76 ms，Recall@10 为 100%。本地精确路径、建索引耗时和测试范围见 [验收记录](docs/verification.md#11-月-25-日向量检索验收)。

可用 `python -m relaydesk.evaluate --with-models --json` 对当前模型运行相同的虚构题集。评测会列出状态、出处、缺少的答复条件和引用校验结果。这个小题集用于项目回归。

本机模型、进程中断和长时任务的结果见 [验收记录](docs/verification.md)。

## 写进简历

> **轻答 · 智能客服工作台**　Python / FastAPI / LangGraph / SQLite / pgvector / SSE
>
> - 实现产品资料入库与带引文的售后问答。以 LangGraph 编排查询拆解和有界改写，结合 BM25、向量召回与 RRF，校验引文和关键条件。
> - 实现 LLM Wiki 后台编译，按原文编号提炼跨文档主题，并根据证据变化增量更新综述。Wiki 问答召回可核查原文。
> - 为向量召回实现 NumPy 精确计算和可选 pgvector HNSW，按工作区、模型和维度隔离索引。5 万条合成向量下，PostgreSQL 查询 P95 从 12.20 ms 降至 1.76 ms，Recall@10 为 100%。
> - 设计工作区级长期记忆，支持对话候选审核、同主题替换和跨会话使用，记录答复时应用的偏好与术语。
> - 实现答复提交后的异步记忆提炼，按模型和记忆修订持久化向量，并结合词面与语义检索召回同工作区事实。
> - 实现任务持久化、Worker 租约、幂等和断线事件回放。构造 27 道离线回归题，验证全部答复状态和 15 个关键条件。
> - 将有出处的 RAG 答复接入工单看板，保留证据快照和排查时间线。实现交接导出、复盘审核、版本替换与检索缓存失效。
> - 设计证据可追溯的支持报告，按章节输入指纹增量更新，保留人工编辑和历史版本，通过 docxtpl 渲染 Word 模板。

旧版 LangChain 和 Gradio 学习入口仍可通过 `main.py` 使用，见 [旧版教程](tutorial.md)。轻答 的默认运行方式面向本机单人。上传支持 Markdown、TXT、文本 PDF 和 DOCX，单文件最大 8 MiB。
