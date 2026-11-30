import argparse
from os import getenv
from time import sleep

import uvicorn

from .api import create_app
from .models import environment
from .runtime import Runtime


def main():
    parser = argparse.ArgumentParser(description="启动 RelayDesk 技术支持工作台")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--access-log", action="store_true", help="记录本机 HTTP 访问日志")
    worker_mode = parser.add_mutually_exclusive_group()
    worker_mode.add_argument("--external-worker", action="store_true", help="API 单独运行，使用独立 Worker")
    worker_mode.add_argument("--worker-only", action="store_true", help="仅启动 Worker，使用同一个数据库")
    args = parser.parse_args()
    if args.worker_only:
        path, gateway = environment()
        runtime = Runtime(path, gateway, getenv("RELAYDESK_PGVECTOR_DSN", ""))
        runtime.worker.start()
        print("RelayDesk Worker 已启动。按 Ctrl+C 停止。", flush=True)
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
