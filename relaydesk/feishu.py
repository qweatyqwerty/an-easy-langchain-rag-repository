"""Feishu websocket entry point. Keep credentials and event payloads out of SDK logs."""
import argparse
import json
import logging
import os
import threading

from .models import environment


class Status(logging.Filter):
    def filter(self, record):
        msg = record.getMessage()
        if "connected to " in msg:
            print("飞书长连接已建立，可以保存事件订阅。", flush=True)
        elif "connect failed" in msg or "loop exit" in msg:
            print("飞书连接中断，请检查网络、应用凭证和重连状态。", flush=True)
        elif record.levelno >= logging.ERROR:
            print("飞书事件处理异常，请检查任务状态。", flush=True)
        return False


def main():
    parser = argparse.ArgumentParser(description="轻答飞书应用机器人")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--setup", action="store_true", help="仅验证连接和事件，不入库、不回复")
    mode.add_argument("--reply", action="store_true", help="启用飞书文本问答和回复")
    mode.add_argument("--catalog-test", action="store_true", help="只回复一次指定的 Mac 单聊测试，不调用模型")
    args = parser.parse_args()
    path, gateway = environment()
    app_id = os.getenv("FEISHU_APP_ID", "").strip()
    secret = os.getenv("FEISHU_APP_SECRET", "").strip()
    if not app_id or not secret:
        parser.error("请在本地 .env 设置 FEISHU_APP_ID 和 FEISHU_APP_SECRET")
    try:
        import lark_oapi as lark
        from lark_oapi.core.log import logger
    except ImportError:
        parser.error("请安装 requirements-feishu.txt")
    logger.addFilter(Status())
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    runtime = bridge = None
    stop = threading.Event()
    if args.reply:
        from .feishu_bridge import Bridge
        from .runtime import Runtime
        workspace = os.getenv("FEISHU_WORKSPACE", "").strip()
        if not workspace:
            parser.error("请在 .env 指定 FEISHU_WORKSPACE 知识库编号")
        runtime = Runtime(path, gateway, os.getenv("RELAYDESK_PGVECTOR_DSN", ""))
        if workspace not in {w["id"] for w in runtime.store.workspaces()}:
            parser.error("知识库不存在")
    if not args.setup:
        client = lark.Client.builder().app_id(app_id).app_secret(secret).build()

        def reply(mid, text, uid):
            from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody
            body = ReplyMessageRequestBody.builder().msg_type("text").uuid(uid).content(
                json.dumps({"text": text}, ensure_ascii=False)).build()
            request = ReplyMessageRequest.builder().message_id(mid).request_body(body).build()
            result = client.im.v1.message.reply(request)
            if not result.success():
                raise RuntimeError("飞书回复失败，错误码 " + str(result.code))

    if args.reply:
        bridge = Bridge(runtime, workspace, app_id, reply, os.getenv("FEISHU_BOT_OPEN_ID", "").strip())
        runtime.worker.start()
        threading.Thread(target=bridge.run, args=(stop,), daemon=True).start()

    test_sent = threading.Event()

    def test_reply(mid):
        from .apple_store import lookup
        from .feishu_bridge import digest, render
        try:
            text = render(lookup("Mac系列最新的产品是什么？价格是多少？"))
            reply(mid, text, digest(app_id, mid))
            print("单次官网查询回复成功。", flush=True)
        except Exception as exc:
            print("单次回复失败", type(exc).__name__, flush=True)

    def receive(data):
        if args.catalog_test:
            msg = data.event.message
            if (not test_sent.is_set() and data.event.sender.sender_type == "user"
                    and msg.chat_type == "p2p" and msg.message_type == "text"
                    and json.loads(msg.content).get("text", "").strip() == "Mac系列最新的产品是什么？价格是多少？"):
                test_sent.set()
                threading.Thread(target=test_reply, args=(msg.message_id,), daemon=True).start()
        elif bridge is None:
            print("收到接收消息事件，配置验证通过。未保存、未回复。", flush=True)
        else:
            bridge.receive(data)

    handler = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(receive).build()
    ws = lark.ws.Client(app_id, secret, event_handler=handler, log_level=lark.LogLevel.INFO)
    print("仅验证订阅" if args.setup else "单次 Mac 测试" if args.catalog_test else "已启用自动回复", flush=True)
    try:
        ws.start()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        raise SystemExit("飞书连接失败：" + type(exc).__name__) from None
    finally:
        stop.set()
        if runtime:
            runtime.worker.stop()
            runtime.close()


if __name__ == "__main__":
    main()
