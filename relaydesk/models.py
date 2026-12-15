import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


class ModelError(RuntimeError):
    """The configured model could not complete this operation."""


@dataclass(frozen=True)
class Gateway:
    base: str = ""
    key: str = field(default="", repr=False)
    chat_model: str = ""
    embedding_model: str = ""
    json_mode: bool = False
    timeout_seconds: float = 35

    @property
    def bigmodel(self) -> bool:
        return self.base.rstrip("/") == "https://open.bigmodel.cn/api/paas/v4"

    @property
    def vector_namespace(self) -> str:
        if not self.embedding_model:
            return ""
        identity = f"{self.base}/{self.embedding_model}"
        if self.bigmodel and self.embedding_model == "embedding-3":
            identity += "/1024"
        return hashlib.sha256(identity.encode()).hexdigest()

    def request(self, endpoint: str, payload: dict) -> dict:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        try:
            host = urlsplit(self.base).hostname
            # httpx can inherit Windows system proxies, even without proxy environment variables.
            local = host in ("127.0.0.1", "localhost", "::1")
            response = httpx.post(f"{self.base.rstrip('/')}/{endpoint}", json=payload,
                                  headers=headers, timeout=httpx.Timeout(self.timeout_seconds, connect=5),
                                  trust_env=not local, follow_redirects=False)
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException as exc:
            raise ModelError("模型响应超时，请稍后重试。") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            hint = {401: "请检查本机密钥", 403: "请检查模型权限", 429: "请检查额度或稍后重试"}.get(status, "请检查模型和请求参数")
            raise ModelError(f"模型接口 HTTP {status}，{hint}。") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ModelError("模型接口请求失败，请检查模型、地址与网络。") from exc

    def chat(self, instruction: str, payload: dict) -> dict:
        body = {
            "model": self.chat_model,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "temperature": 0,
            "max_tokens": 900,
        }
        if self.bigmodel:
            body.pop("temperature")
            body["max_tokens"] = 4096
            if self.chat_model.lower() in {"glm-4.5-flash", "glm-4.7-flash"}:
                body["thinking"] = {"type": "disabled"}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            text = self.request("chat/completions", body)["choices"][0]["message"]["content"].strip()
            if text.startswith("```") and text.endswith("```"):
                text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            result = json.loads(text)
            if not isinstance(result, dict):
                raise ValueError("Expected JSON object")
            return result
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ModelError("模型返回了无法读取的结构化结果。") from exc

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            payload = {"model": self.embedding_model, "input": texts}
            if self.bigmodel and self.embedding_model == "embedding-3":
                payload["dimensions"] = 1024
            data = self.request("embeddings", payload)["data"]
            rows = sorted(data, key=lambda row: row["index"])
            if [row["index"] for row in rows] != list(range(len(texts))):
                raise ValueError("Embedding indexes do not match inputs")
            vectors = []
            for row in rows:
                vector = [float(value) for value in row["embedding"]]
                if len(vector) != payload.get("dimensions", len(vector)):
                    raise ValueError("Unexpected embedding size")
                norm = math.hypot(*vector)
                if not norm or not math.isfinite(norm) or len(vector) > 8192:
                    raise ValueError("Invalid embedding")
                vectors.append([value / norm for value in vector])
            if len({len(vector) for vector in vectors}) > 1:
                raise ValueError("Embedding dimensions changed within request")
            return vectors
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ModelError("模型返回了无效的向量。") from exc


def environment() -> tuple[Path, Gateway]:
    load_dotenv(ROOT / ".env")
    path = Path(os.getenv("RELAYDESK_DB") or ROOT / "data" / "relaydesk.sqlite3")
    if not path.is_absolute():
        path = ROOT / path
    try:
        timeout = float(os.getenv("RELAYDESK_MODEL_TIMEOUT", "35"))
        if not 5 <= timeout <= 180:
            raise ValueError
    except ValueError as exc:
        raise ValueError("RELAYDESK_MODEL_TIMEOUT 需要是 5–180 秒。") from exc
    provider = os.getenv("RELAYDESK_PROVIDER", "").strip().lower()
    if provider not in ("", "bigmodel"):
        raise ValueError("RELAYDESK_PROVIDER 仅支持 bigmodel 或留空。")
    key = os.getenv("RELAYDESK_API_KEY", "").strip()
    if provider and not key:
        return path, Gateway(timeout_seconds=timeout)
    gateway = Gateway(
        base="https://open.bigmodel.cn/api/paas/v4" if provider else os.getenv("RELAYDESK_API_BASE", "").strip().rstrip("/"),
        key=key,
        chat_model=os.getenv("RELAYDESK_CHAT_MODEL", "glm-5.3-flash" if provider else "").strip(),
        embedding_model=os.getenv("RELAYDESK_EMBEDDING_MODEL", "embedding-3" if provider else "").strip(),
        json_mode=os.getenv("RELAYDESK_JSON_MODE", "1" if provider else "").strip().lower() in ("1", "true", "yes"),
        timeout_seconds=timeout,
    )
    if (gateway.chat_model or gateway.embedding_model) and not gateway.base.startswith(("https://", "http://")):
        raise ValueError("启用模型时请配置含协议的 RELAYDESK_API_BASE。")
    return path, gateway
