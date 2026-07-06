"""
main.py - 项目主入口

职责：
    提供两种使用方式：
    1. 命令行交互模式：在终端中直接对话
    2. Gradio Web 界面：通过浏览器访问，支持上传文档和聊天

Phase 4 增强：
    - Web 界面支持文档列表、数据库状态、清空数据库
    - CLI 支持更多命令（status, clear, help）
    - 统一日志和异常处理
"""

import argparse
import os
import shutil

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.document_loader import load_document, load_documents_from_directory
from src.text_splitter import split_documents
from src.vector_store import add_documents_to_vector_store, clear_vector_store, get_vector_store
from src.chain import get_rag_chain, get_chat_chain
from src.utils import logger, format_sources, format_sources_markdown, get_vector_db_stats, list_raw_documents


def build_index():
    """构建向量索引"""
    raw_dir = "./data/raw"

    if not os.path.exists(raw_dir) or not os.listdir(raw_dir):
        msg = f"[WARN] 目录 {raw_dir} 为空，请先放入文档"
        logger.warning(msg)
        print(msg)
        return False

    print("=== 开始构建向量索引 ===")

    clear_vector_store()

    print("\n[1/3] 加载文档...")
    documents = load_documents_from_directory(raw_dir)
    if not documents:
        print("[X] 未找到支持的文档")
        return False
    print(f"共加载 {len(documents)} 个原始文档片段")

    print("\n[2/3] 切分文档...")
    chunks = split_documents(documents)
    print(f"切分为 {len(chunks)} 个文本块")

    print("\n[3/3] 存入向量数据库...")
    add_documents_to_vector_store(chunks)

    stats = get_vector_db_stats()
    print(f"\n[OK] 索引构建完成！数据库中共有 {stats.get('document_count', 0)} 个向量")
    return True


def show_status():
    """显示系统状态"""
    print("\n" + "=" * 40)
    print("系统状态")
    print("=" * 40)

    # 已上传文档
    docs = list_raw_documents()
    print(f"已上传文档: {len(docs)} 个")
    for d in docs:
        print(f"  - {d}")

    # 向量数据库
    stats = get_vector_db_stats()
    if stats["exists"]:
        print(f"向量数据库: 已构建 ({stats['document_count']} 个向量)")
    else:
        print("向量数据库: 未构建")

    # 配置
    import config
    print(f"LLM 模型: {config.LLM_MODEL}")
    print(f"Embedding 模型: {config.EMBEDDING_MODEL}")
    print(f"混合检索: {'开启' if getattr(config, 'ENABLE_HYBRID_RETRIEVAL', False) else '关闭'}")
    print(f"重排序: {'开启' if getattr(config, 'ENABLE_RERANK', False) else '关闭'}")
    print(f"查询重写: {'开启' if getattr(config, 'ENABLE_QUERY_REWRITE', False) else '关闭'}")
    print("=" * 40)


def run_cli():
    """命令行交互模式"""
    print("=" * 50)
    print("RAG 知识库问答系统（命令行模式）")
    print("=" * 50)
    print("命令说明：")
    print("  - 直接输入问题：进行问答")
    print("  - status : 查看系统状态")
    print("  - clear  : 清空对话历史")
    print("  - rebuild: 重新构建文档索引")
    print("  - quit   : 退出程序")
    print("=" * 50)

    build_index()
    show_status()

    chain = get_chat_chain()
    session_id = "cli_session"

    while True:
        print()
        user_input = input("你: ").strip()

        if not user_input:
            continue

        if user_input.lower() in ("quit", "exit", "q"):
            print("再见！")
            break

        if user_input.lower() == "rebuild":
            build_index()
            continue

        if user_input.lower() == "status":
            show_status()
            continue

        if user_input.lower() == "clear":
            from src.chain import store
            if session_id in store:
                del store[session_id]
            print("[OK] 对话历史已清空")
            continue

        try:
            response = chain.invoke(
                {"input": user_input},
                config={"configurable": {"session_id": session_id}},
            )
            answer = response["answer"]
            sources = format_sources(response.get("context", []))
            print(f"AI: {answer}")
            if sources:
                print(f"[来源] {sources}")
        except Exception as e:
            logger.exception("CLI 对话出错")
            print(f"[X] 出错了: {e}")


def _get_doc_list():
    """获取文档列表文本（全局辅助函数）"""
    docs = list_raw_documents()
    if not docs:
        return "暂无文档"
    return "\n".join(f"- {d}" for d in docs)


def _get_db_status_text():
    """获取数据库状态文本（全局辅助函数）"""
    stats = get_vector_db_stats()
    if stats["exists"]:
        return f"已索引: {stats['document_count']} 个文本块"
    return "未构建索引"


def _handle_new_session():
    """新建会话（生成新 session_id）"""
    import uuid
    return str(uuid.uuid4())


def run_web():
    """Gradio Web 界面模式"""
    import gradio as gr
    import config

    print("启动 Gradio Web 界面...")

    build_index()
    chain = get_chat_chain()

    def chat(message, history, session_id):
        """Gradio 聊天回调"""
        try:
            response = chain.invoke(
                {"input": message},
                config={"configurable": {"session_id": session_id}},
            )
            answer = response["answer"]
            sources_md = format_sources_markdown(response.get("context", []))
            if sources_md:
                answer += f"\n\n{sources_md}"
            return answer
        except Exception as e:
            logger.exception("Web 对话出错")
            return f"[X] 出错了: {e}"

    def _get_file_path(f):
        """兼容 Gradio 不同版本返回的文件对象/路径字符串/字典"""
        if isinstance(f, str):
            return f
        if isinstance(f, dict):
            return f.get("name") or f.get("path") or f.get("data", "")
        if hasattr(f, "name"):
            return f.name
        return str(f)

    def handle_upload(files):
        """处理多文件上传"""
        if not files:
            return "请先选择文件", _get_doc_list(), _get_db_status_text()

        # 统一兼容单文件或多文件上传
        if isinstance(files, dict) or hasattr(files, "name") or isinstance(files, str):
            files = [files]

        os.makedirs("./data/raw", exist_ok=True)
        uploaded = []
        skipped = []
        supported_ext = (".txt", ".pdf", ".md", ".docx")

        for f in files:
            src_path = _get_file_path(f)
            if not src_path or not os.path.exists(src_path):
                skipped.append(f"未知文件 ({f})")
                continue

            filename = os.path.basename(src_path)
            ext = os.path.splitext(filename)[1].lower()
            if ext not in supported_ext:
                skipped.append(f"{filename} (不支持的格式 {ext})")
                continue

            dest = os.path.join("./data/raw", filename)
            try:
                shutil.copy(src_path, dest)
                uploaded.append((filename, dest))
            except Exception as e:
                skipped.append(f"{filename} (复制失败: {e})")

        if not uploaded:
            msg = "[X] 没有成功上传任何文件"
            if skipped:
                msg += "\n" + "\n".join(f"  - {s}" for s in skipped)
            return msg, _get_doc_list(), _get_db_status_text()

        # 增量索引：不清空数据库，避免 Windows 文件锁问题
        try:
            vector_store = get_vector_store()
            total_added = 0

            # 文本清洗函数（与 vector_store.py 保持一致）
            def _clean_text(text: str) -> str:
                return text.encode("utf-8", "ignore").decode("utf-8")

            for filename, dest in uploaded:
                # 删除该文件旧的向量（避免重复）
                try:
                    vector_store.delete(where={"source": dest})
                except Exception as e:
                    logger.warning(f"删除旧向量失败 {filename}: {e}")

                # 加载、切分、添加
                docs = load_document(dest)
                chunks = split_documents(docs)
                if chunks:
                    for chunk in chunks:
                        chunk.page_content = _clean_text(chunk.page_content)
                    # 智谱 Embedding API 单次最多 64 条，分批添加
                    batch_size = 32
                    for i in range(0, len(chunks), batch_size):
                        vector_store.add_documents(chunks[i : i + batch_size])
                    total_added += len(chunks)

            msg = f"[OK] 已上传 {len(uploaded)} 个文件，新增/更新 {total_added} 个文本块"
        except Exception as e:
            logger.exception("上传后增量索引失败")
            msg = f"[X] 文件上传成功，但索引构建失败: {e}"

        if skipped:
            msg += "\n" + "\n".join(f"  - 跳过: {s}" for s in skipped)

        return msg, _get_doc_list(), _get_db_status_text()

    def handle_clear_db():
        """清空向量数据库"""
        try:
            clear_vector_store()
            return "[OK] 向量数据库已清空", _get_doc_list(), _get_db_status_text()
        except Exception as e:
            return f"[X] 清空失败: {e}", _get_doc_list(), _get_db_status_text()

    with gr.Blocks(title="RAG 知识库问答系统") as demo:
        gr.Markdown("# RAG 知识库问答系统")
        gr.Markdown("上传文档后，在下方输入问题进行对话。支持多轮对话、答案溯源、混合检索。")

        with gr.Row():
            # 左侧面板
            with gr.Column(scale=1):
                gr.Markdown("### 文档管理")

                file_input = gr.File(file_count="multiple", label="上传文档")
                with gr.Row():
                    upload_btn = gr.Button("上传并索引", variant="primary")
                    clear_db_btn = gr.Button("清空数据库", variant="secondary")

                status_text = gr.Textbox(label="操作状态", interactive=False)

                gr.Markdown("### 已上传文档")
                doc_list = gr.Textbox(
                    label="",
                    value=_get_doc_list(),
                    interactive=False,
                    lines=6,
                )

                gr.Markdown("### 数据库状态")
                db_status = gr.Textbox(
                    label="",
                    value=_get_db_status_text(),
                    interactive=False,
                )

                gr.Markdown("### 系统配置")
                cfg_text = (
                    f"LLM: {config.LLM_MODEL}\n"
                    f"Embedding: {config.EMBEDDING_MODEL}\n"
                    f"混合检索: {'开启' if getattr(config, 'ENABLE_HYBRID_RETRIEVAL', False) else '关闭'}\n"
                    f"重排序: {'开启' if getattr(config, 'ENABLE_RERANK', False) else '关闭'}\n"
                    f"查询重写: {'开启' if getattr(config, 'ENABLE_QUERY_REWRITE', False) else '关闭'}"
                )
                gr.Textbox(label="", value=cfg_text, interactive=False, lines=5)

            # 右侧面板
            with gr.Column(scale=2):
                session_id = gr.State(value=_handle_new_session())

                with gr.Row():
                    gr.Markdown("### 对话区域")
                    new_session_btn = gr.Button("新建会话")

                chatbot = gr.Chatbot(height=500)
                msg = gr.Textbox(label="输入问题", placeholder="请输入你的问题...")

                with gr.Row():
                    submit_btn = gr.Button("发送", variant="primary")
                    clear_chat_btn = gr.ClearButton([msg, chatbot], value="清空对话")

                def respond(message, chat_history, sid):
                    bot_message = chat(message, chat_history, sid)
                    chat_history.append((message, bot_message))
                    return "", chat_history

                submit_btn.click(
                    respond,
                    [msg, chatbot, session_id],
                    [msg, chatbot],
                )
                msg.submit(
                    respond,
                    [msg, chatbot, session_id],
                    [msg, chatbot],
                )
                new_session_btn.click(
                    lambda: (_handle_new_session(), []),
                    outputs=[session_id, chatbot],
                )

        # 绑定按钮事件
        upload_btn.click(
            handle_upload,
            inputs=file_input,
            outputs=[status_text, doc_list, db_status],
        )
        clear_db_btn.click(
            handle_clear_db,
            outputs=[status_text, doc_list, db_status],
        )

    demo.launch(server_name="0.0.0.0", server_port=config.GRADIO_PORT, share=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RAG 知识库问答系统")
    parser.add_argument(
        "--mode",
        choices=["cli", "web"],
        default="cli",
        help="运行模式: cli(命令行) 或 web(网页界面)",
    )
    args = parser.parse_args()

    if args.mode == "web":
        run_web()
    else:
        run_cli()
