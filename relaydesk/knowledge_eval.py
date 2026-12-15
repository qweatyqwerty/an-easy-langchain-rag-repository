"""Compare original hybrid Q&A and relationship paths on the same fixture."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .graph_recall import GraphRecall
from .models import Gateway
from .retrieval import IndexCache
from .runtime import load_graph_demo
from .store import Store
from .workflow import answer

CASES = (
    ("队列积压告警要通知哪里？", "stream-ops",
     {"01-alert-routing.md", "02-escalation.md", "03-oncall-directory.md"}),
    ("导出超时告警要在哪联系？", "reporting-oncall",
     {"01-alert-routing.md", "02-escalation.md", "03-oncall-directory.md"}),
    ("投递堆积提示应该升级给谁？", "流处理值班", {"01-alert-routing.md", "02-escalation.md"}),
    ("异步交付链路的依赖链是什么？", "消息存储", {"04-dependencies.md"}),
    ("未登记的紫杉告警要通知哪里？", "", set()),
    ("事件中继该怎么联系？", "", set()),
)


def run() -> list[dict]:
    with TemporaryDirectory(prefix="relaydesk-wiki-") as folder:
        store = Store(Path(folder) / "corpus.sqlite3")
        load_graph_demo(store)
        gateway = Gateway()
        index = IndexCache(store, gateway).get("graph-demo")
        rows = []
        for question, expected, files in CASES:
            row = {"question": question, "target": expected}
            for mode in ("lookup", "expanded", "graph"):
                result = (answer(index, gateway, question, wiki_search=GraphRecall(index, None))
                          if mode == "expanded" else answer(index, gateway, question, mode))
                sources = [source for claim in result["claims"] for source in claim["sources"]]
                text = "\n".join(claim["text"] for claim in result["claims"])
                succeeded = (expected in text and files <= {item["name"] for item in sources}) if expected else (
                    result["status"] == "insufficient")
                row[mode] = {"complete": succeeded, "status": result["status"],
                             "exact": sum(source["quote"] in source["text"] for source in sources),
                             "citations": len(sources)}
            rows.append(row)
        return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = run()
    summary = {mode: {"positive_complete": sum(row[mode]["complete"] for row in rows if row["target"]),
                      "negative_abstained": sum(row[mode]["complete"] for row in rows if not row["target"]),
                      "exact_quotes": sum(row[mode]["exact"] for row in rows),
                      "citations": sum(row[mode]["citations"] for row in rows)}
               for mode in ("lookup", "expanded", "graph")}
    print(json.dumps({"summary": summary, "cases": rows}, ensure_ascii=False, indent=2))
    if args.check and any(not row[mode]["complete"] or row[mode]["exact"] != row[mode]["citations"]
                          for row in rows for mode in ("expanded", "graph")):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
