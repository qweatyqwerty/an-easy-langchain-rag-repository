"""Exercise the local API and worker queue against disposable data over a configurable period."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from fastapi.testclient import TestClient

from .api import create_app
from .models import Gateway
from .runtime import Runtime

DEMO = "/api/workspaces/demo"
PERSONAL = "/api/workspaces/personal"


def api(client: TestClient, method: str, path: str, **options) -> dict:
    response = client.request(method, path, **options)
    if response.is_error:
        raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
    return response.json()


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def wait(client: TestClient, prefix: str, job_id: str) -> dict:
    deadline = monotonic() + 12
    while monotonic() < deadline:
        job = api(client, "GET", f"{prefix}/jobs/{job_id}")
        if job["status"] in ("succeeded", "failed", "canceled"):
            return job
        sleep(0.08)
    raise TimeoutError(f"Job {job_id} exceeded deadline")


def ask(client: TestClient, prefix: str, question: str, number: int) -> tuple[dict, dict]:
    thread = api(client, "POST", f"{prefix}/threads")
    url = f"{prefix}/threads/{thread['id']}/runs"
    options = {"json": {"question": question, "revision": 0, "mode": "triage"},
               "headers": {"Idempotency-Key": f"soak:{prefix}:{number}:{thread['id']}"}}
    job = api(client, "POST", url, **options)
    duplicate = api(client, "POST", url, **options)
    check(job["id"] == duplicate["id"], "Idempotency key did not return the original job")
    final = wait(client, prefix, job["id"])
    check(final["status"] == "succeeded", f"Assistant job failed: {final['error']}")
    persisted = api(client, "GET", f"{prefix}/threads/{thread['id']}")
    check(persisted["revision"] == 1 and len(persisted["turns"]) == 1, "Assistant job committed more than once")
    return final, persisted["turns"][0]["result"]


def exercise(client: TestClient, pool: ThreadPoolExecutor, number: int) -> dict:
    started = monotonic()
    file = {"file": ("synthetic-runbook.md", b"# Canary\n## Offline probe\nCANARY-207 is handled by the queue lead.", "text/markdown")}
    upload = api(client, "POST", f"{PERSONAL}/jobs/uploads", files=file)
    document = wait(client, PERSONAL, upload["id"])
    check(document["status"] == "succeeded", f"Document job failed: {document['error']}")
    check(bool(document["result"]["duplicate"]) == (number > 1), "Document upload was not deduplicated")

    requests = [
        (DEMO, "遇到 SYNC-429 怎么处理？同步持续失败时怎么升级？"),
        (PERSONAL, "CANARY-207"),
        (PERSONAL, "从记忆查找：巡检编号"),
    ]
    calls = [pool.submit(ask, client, prefix, question, number) for prefix, question in requests]
    (job, triage), (_, personal), (_, memory) = [call.result() for call in calls]
    check(len(triage["claims"]) == 2, "Demo triage returned unexpected evidence")
    check(all(claim["sources"][0]["name"] == "02-sync.md" for claim in triage["claims"]), "Irrelevant demo evidence")
    check(personal["claims"][0]["sources"][0]["name"] == "synthetic-runbook.md", "Cross-workspace evidence")
    check(memory["memory_notes"][0]["content"] == "RD-CANARY-207", "Cross-session memory was lost")
    stream = client.get(f"{DEMO}/jobs/{job['id']}/events")
    check(stream.is_success and "event: done" in stream.text and '"stage":"verify"' in stream.text,
          "SSE did not replay the verify stage and terminal event")
    check(client.get(f"{PERSONAL}/jobs/{job['id']}/events").status_code == 404, "Task scope boundary failed")
    return {"cycle": number, "duration_ms": round((monotonic() - started) * 1000, 2),
            "upload": document["result"]["duplicate"], "turns": len(requests)}


def expired_worker(path: Path) -> tuple[str, str]:
    runtime = Runtime(path, Gateway())
    thread = runtime.store.create_thread("demo")
    job = runtime.queue.enqueue("demo", "turn", "租约恢复探针", {"question": "SYNC-429", "revision": 0},
                                subject=thread["id"])
    lost = runtime.queue.claim()
    check(lost is not None and lost.id == job["id"], "Recovery probe did not get first lease")
    with runtime.store.connect() as conn:
        conn.execute("UPDATE jobs SET lease_until = unixepoch() - 1 WHERE id = ?", (lost.id,))
    return job["id"], thread["id"]


def run(path: Path, minutes: float, interval: float, restart_every: int, write) -> None:
    started = monotonic()
    deadline = started + minutes * 60
    cycle = 0
    restarts = 0
    timings = []
    while True:
        recovery = expired_worker(path) if cycle else None
        with TestClient(create_app(path, Gateway())) as client, ThreadPoolExecutor(max_workers=3) as pool:
            if not cycle:
                api(client, "POST", f"{PERSONAL}/memories", json={
                    "kind": "fact", "title": "巡检编号", "content": "RD-CANARY-207"
                })
            if recovery:
                restarts += 1
                job_id, thread_id = recovery
                recovered = wait(client, DEMO, job_id)
                check(recovered["status"] == "succeeded" and recovered["attempt"] == 2, "Expired lease was not recovered")
                check(api(client, "GET", f"{DEMO}/threads/{thread_id}")["revision"] == 1, "Recovery repeated the turn")
                write("recovery", restart=restarts)
            for _ in range(restart_every):
                cycle += 1
                item = exercise(client, pool, cycle)
                timings.append(item["duration_ms"])
                write("cycle", **item)
                left = deadline - monotonic()
                if left <= 0:
                    write("completed", cycles=cycle, restarts=restarts, elapsed_seconds=round(monotonic() - started, 1),
                          median_ms=round(median(timings), 2),
                          p95_ms=round(quantiles(timings, n=20, method="inclusive")[-1], 2) if cycle > 1 else timings[0])
                    return
                sleep(min(interval, left))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=1)
    parser.add_argument("--interval", type=float, default=10)
    parser.add_argument("--restart-every", type=int, default=20)
    parser.add_argument("--journal", type=Path, required=True)
    args = parser.parse_args()
    if args.minutes <= 0 or args.interval < 0 or args.restart_every <= 0:
        parser.error("minutes and restart-every must be positive; interval must be nonnegative")
    with args.journal.open("x", encoding="utf-8") as journal, TemporaryDirectory(prefix="relaydesk-soak-") as temp:
        def write(event: str, **details) -> None:
            record = {"event": event, "timestamp": datetime.now(timezone.utc).isoformat(), **details}
            journal.write(json.dumps(record, ensure_ascii=False) + "\n")
            journal.flush()
            if event != "cycle":
                print(json.dumps(record, ensure_ascii=False), flush=True)

        package = Path(__file__).resolve().parent
        digest = hashlib.sha256()
        for path in sorted(package.glob("*.py")):
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
        write("started", minutes=args.minutes, interval=args.interval, restart_every=args.restart_every,
              backend_sha256=digest.hexdigest())
        try:
            run(Path(temp) / "soak.sqlite3", args.minutes, args.interval, args.restart_every, write)
        except BaseException as exc:
            write("failed", reason=str(exc))
            raise


if __name__ == "__main__":
    main()
