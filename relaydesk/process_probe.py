"""Run the API and Worker in separate processes and interrupt an in-flight job."""

import argparse
import json
import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

import httpx

from .jobs import LEASE_SECONDS


@contextmanager
def child(arguments: list[str], env: dict[str, str]):
    process = subprocess.Popen([sys.executable, "-m", "relaydesk", *arguments], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


class ModelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        evidence = json.loads(data["messages"][1]["content"])["evidence"][0]
        if not self.server.inference_started.is_set():
            self.server.inference_started.set()
            self.server.release_request.wait(LEASE_SECONDS + 20)
        body = {"claims": [{"text": evidence["text"], "sources": [
            {"id": evidence["id"], "quote": evidence["text"]}]}], "gaps": []}
        response = json.dumps({"choices": [{"message": {"content": json.dumps(body)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        try:
            self.wfile.write(response)
        except (BrokenPipeError, ConnectionResetError):
            # The first worker is intentionally terminated while this response is pending.
            pass

    def log_message(self, *_args):
        pass


def idle_port() -> int:
    with socket.socket() as owned:
        owned.bind(("127.0.0.1", 0))
        return owned.getsockname()[1]


def poll(function, seconds: float):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        try:
            result = function()
            if result:
                return result
        except (httpx.ConnectError, httpx.ConnectTimeout):
            pass
        sleep(0.25)
    raise TimeoutError("Local probe exceeded its deadline")


def probe(path: Path, model_port: int, started: Event, release: Event, mode: str) -> dict:
    port = idle_port()
    env = dict(os.environ, RELAYDESK_DB=str(path), RELAYDESK_API_BASE=f"http://127.0.0.1:{model_port}/v1",
               RELAYDESK_CHAT_MODEL="process-probe", RELAYDESK_EMBEDDING_MODEL="", RELAYDESK_API_KEY="",
               RELAYDESK_MODEL_TIMEOUT="75")
    base = "/api/workspaces/demo"
    with (
        child(["--external-worker", "--port", str(port)], env),
        httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as client,
    ):
        poll(lambda: client.get("/api/health").is_success, 14)
        now = monotonic()
        thread = client.post(f"{base}/threads").raise_for_status().json()
        job = client.post(f"{base}/threads/{thread['id']}/runs", json={"question": "SYNC-429 怎么处理？",
                          "revision": 0}, headers={"Idempotency-Key": "process-probe-once"}).raise_for_status().json()
        thread_url = f"{base}/threads/{thread['id']}"
        job_url = f"{base}/jobs/{job['id']}"

        def terminal():
            record = client.get(job_url).raise_for_status().json()
            return record if record["status"] in ("succeeded", "failed", "canceled") else None

        if job["status"] != "queued":
            raise RuntimeError("Expected a queued job while the external worker is offline")
        with child(["--worker-only"], env) as first:
            if not started.wait(15):
                raise TimeoutError("First worker did not reach the model stub")
            with client.stream("GET", job_url + "/events") as stream:
                stream.raise_for_status()
                if not any('"stage":"retrieve"' in line for line in stream.iter_lines()):
                    raise RuntimeError("Could not observe live retrieval before model completion")
            if mode == "heartbeat":
                with child(["--worker-only"], env):
                    sleep(LEASE_SECONDS + 2)
                    state = client.get(job_url).raise_for_status().json()
                    if (state["status"], state["attempt"]) != ("running", 1):
                        raise RuntimeError("An active lease should be renewed instead of being reassigned")
                    release.set()
                    final = poll(terminal, 12)
                    saved = client.get(thread_url).raise_for_status().json()
                    if (final["status"], final["attempt"], saved["revision"]) != ("succeeded", 1, 1):
                        raise RuntimeError("Heartbeat probe did not commit exactly once")
                    return {"kept_lease_past_seconds": LEASE_SECONDS, "attempts": final["attempt"],
                            "committed_turns": saved["revision"], "elapsed_seconds": round(monotonic() - now, 2)}
            if mode == "cancel":
                client.patch(job_url, json={"action": "cancel"}).raise_for_status()
                release.set()
                retry = client.post(thread_url + "/runs", json={"question": "SYNC-429 怎么处理？", "revision": 0},
                                    headers={"Idempotency-Key": "process-probe-retry"}).raise_for_status().json()

                def replacement():
                    record = client.get(f"{base}/jobs/{retry['id']}").raise_for_status().json()
                    return record if record["status"] in ("succeeded", "failed", "canceled") else None

                finished = poll(replacement, 12)
                canceled = terminal()
                saved = client.get(thread_url).raise_for_status().json()
                if (canceled["status"], finished["status"], saved["revision"]) != ("canceled", "succeeded", 1):
                    raise RuntimeError("Canceled in-flight work was committed or blocked the replacement")
                return {"first_job": canceled["status"], "replacement": finished["status"],
                        "committed_turns": saved["revision"], "elapsed_seconds": round(monotonic() - now, 2)}
            first.terminate()
            first.wait(5)
            release.set()
        latest = client.get(thread_url).raise_for_status().json()
        if latest["active_job"] != job["id"] or latest["revision"] != 0:
            raise RuntimeError("Worker termination should leave its uncommitted task active")

        with child(["--worker-only"], env):
            final = poll(terminal, LEASE_SECONDS + 15)
            latest = client.get(thread_url).raise_for_status().json()
            events = client.get(job_url + "/events").raise_for_status().text
            if (final["status"], final["attempt"], latest["revision"], len(latest["turns"])) != ("succeeded", 2, 1, 1):
                raise RuntimeError("Second worker did not recover exactly one answer")
            if '"recovered":true' not in events or '"stage":"verify"' not in events or "event: done" not in events:
                raise RuntimeError("Recovered task did not retain its event history")
            return {"worker_interrupted": True, "attempts": final["attempt"], "committed_turns": latest["revision"],
                    "verified_events": True, "elapsed_seconds": round(monotonic() - now, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--heartbeat", dest="mode", action="store_const", const="heartbeat",
                      help="verify that a live worker renews its long-running lease")
    mode.add_argument("--cancel", dest="mode", action="store_const", const="cancel",
                      help="cancel in-flight work and submit a replacement")
    args = parser.parse_args()
    with (
        TemporaryDirectory(prefix="relaydesk-worker-probe-") as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler) as model,
    ):
        model.inference_started = Event()
        model.release_request = Event()
        thread = Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            result = probe(Path(folder) / "probe.sqlite3", model.server_port, model.inference_started,
                           model.release_request, args.mode or "crash")
            print(json.dumps(result, indent=2))
        finally:
            model.release_request.set()
            model.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
