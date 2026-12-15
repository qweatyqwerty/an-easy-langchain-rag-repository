import argparse
from os import getenv
from time import sleep

import uvicorn

from .api import create_app
from .models import ModelError, environment
from .runtime import Runtime


def main():
    parser = argparse.ArgumentParser(description="启动 轻答 智能客服工作台")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--access-log", action="store_true", help="记录本机 HTTP 访问日志")
    worker_mode = parser.add_mutually_exclusive_group()
    worker_mode.add_argument("--external-worker", action="store_true", help="API 单独运行，使用独立 Worker")
    worker_mode.add_argument("--worker-only", action="store_true", help="仅启动 Worker，使用同一个数据库")
    parser.add_argument("--check-models", action="store_true", help="用合成内容测试对话和向量接口，不读取业务数据")
    args = parser.parse_args()
    if args.check_models:
        _, gateway = environment()
        if not gateway.chat_model or not gateway.embedding_model:
            parser.error("请在本机配置密钥、对话模型和向量模型。")
        failed = False
        try:
            result = gateway.chat('只返回 JSON 对象 {"ok":true}', {"task": "ping"})
            if result.get("ok") is not True:
                raise ModelError("未返回预期 JSON。")
            print("对话通过", gateway.chat_model)
        except ModelError as exc:
            print("对话失败", exc)
            failed = True
        try:
            vector = gateway.embed(["测试文本"])[0]
            print("向量通过", gateway.embedding_model, len(vector), "维")
        except ModelError as exc:
            print("向量失败", exc)
            failed = True
        if failed:
            raise SystemExit(1)
        return
    if args.worker_only:
        path, gateway = environment()
        runtime = Runtime(path, gateway, getenv("RELAYDESK_PGVECTOR_DSN", ""))
        runtime.worker.start()
        print("轻答 Worker 已启动。按 Ctrl+C 停止。", flush=True)
        try:
            while True:
                sleep(0.75)
        except KeyboardInterrupt:
            pass
        finally:
            runtime.worker.stop()
            runtime.close()
    else:
        uvicorn.run(create_app(embedded_worker=not args.external_worker), host="127.0.0.1", port=args.port,
                    access_log=args.access_log)


if __name__ == "__main__":
    main()
