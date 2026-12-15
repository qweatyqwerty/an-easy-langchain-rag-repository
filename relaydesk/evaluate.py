import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from .graph_recall import GraphRecall
from .models import Gateway, environment
from .retrieval import Index, index_vectors
from .runtime import DEMO, load_demo
from .store import Store
from .workflow import answer


def covers(matches: set[tuple[str, str]], gold: list[list[str]]) -> int:
    return sum(any(name == target and location.startswith(section) for name, location in matches)
               for target, section in gold)


def run(gateway: Gateway | None = None, limit: int | None = None) -> dict:
    with TemporaryDirectory(prefix="relaydesk-eval-") as folder:
        store = Store(Path(folder) / "test.sqlite3")
        load_demo(store)
        cases = json.loads((DEMO / "eval.json").read_text(encoding="utf-8"))
        if limit is not None:
            cases = cases[:limit]
        gateway = gateway or Gateway()
        if gateway.embedding_model:
            index_vectors(store, "demo", gateway)
        index = Index(store.chunks("demo", gateway.vector_namespace), gateway)
        results = []
        for case in cases:
            question, gold = case["question"], case["sources"]
            baseline = index.search(question, limit=3, strategy="bm25").hits
            baseline_locations = {(hit.chunk["name"], hit.chunk["location"]) for hit in baseline}
            start = perf_counter()
            result = answer(index, gateway, question, case.get("mode", "lookup"), wiki_search=GraphRecall(index, None))
            elapsed = round((perf_counter() - start) * 1000, 2)
            citations = [source for claim in result["claims"] for source in claim["sources"]]
            locations = {(source["name"], source["location"]) for source in citations}
            rendered = "\n".join(claim["text"] for claim in result["claims"])
            required = case.get("required", [])
            results.append({
                "question": question, "expected": case.get("status", "answered" if gold else "insufficient"),
                "actual": result["status"], "gold": len(gold),
                "bm25_at_3": covers(baseline_locations, gold),
                "cited_gold": covers(locations, gold),
                "citations": len(citations), "exact_quotes": sum(source["quote"] in source["text"] for source in citations),
                "required": len(required), "missing_required": [fact for fact in required if fact not in rendered],
                "source_conditions": sum(claim.get("kind") == "source_condition" for claim in result["claims"]),
                "gaps": result["gaps"],
                "dropped_claims": sum(step.get("dropped", 0) for step in result["trace"]),
                "baseline_would_answer": bool(baseline), "locations": sorted(locations), "ms": elapsed,
                "model_composed": any(step.get("method") == "model" for step in result["trace"] if step["step"] == "compose"),
                "vector_used": any(count["vector"] for step in result["trace"] for count in step.get("retrieval", [])),
            })
        total_gold = sum(row["gold"] for row in results)
        no_gold = [row for row in results if not row["gold"]]
        metrics = {
            "questions": len(results), "expected_sections": total_gold,
            "bm25_at_3": sum(row["bm25_at_3"] for row in results),
            "cited_gold": sum(row["cited_gold"] for row in results),
            "correct_status": sum(row["actual"] == row["expected"] for row in results),
            "negative_questions": len(no_gold),
            "negative_baseline_would_answer": sum(row["baseline_would_answer"] for row in no_gold),
            "negative_abstained": sum(row["actual"] == "insufficient" for row in no_gold),
            "citations": sum(row["citations"] for row in results),
            "exact_quotes": sum(row["exact_quotes"] for row in results),
            "expected_facts": sum(row["required"] for row in results),
            "missing_facts": sum(len(row["missing_required"]) for row in results),
            "model_composed": sum(row["model_composed"] for row in results),
            "vector_used": sum(row["vector_used"] for row in results),
            "source_conditions": sum(row["source_conditions"] for row in results),
            "median_ms": round(median(row["ms"] for row in results), 2),
        }
        return {"metrics": metrics, "cases": results}


def main():
    parser = argparse.ArgumentParser(description="运行 轻答 固定题集，完全离线")
    parser.add_argument("--json", action="store_true", help="输出每题结果和汇总指标")
    parser.add_argument("--check", action="store_true", help="固定题集的状态、证据覆盖或引文不达标时返回失败")
    parser.add_argument("--with-models", action="store_true", help="明确使用当前模型配置运行虚构评测资料")
    parser.add_argument("--limit", type=int, help="仅评测前 N 题，便于快速验证模型接口")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    gateway = environment()[1] if args.with_models else None
    result = run(gateway, args.limit)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_report(result)
    metrics = result["metrics"]
    if args.check and (metrics["correct_status"] != metrics["questions"]
                       or metrics["cited_gold"] != metrics["expected_sections"]
                       or metrics["exact_quotes"] != metrics["citations"]
                       or metrics["missing_facts"]):
        raise SystemExit(1)


def print_report(result: dict) -> None:
    report = result["metrics"]
    print(f"题数 {report['questions']} ｜证据章节 {report['expected_sections']}")
    print(f"BM25 Recall@3 {report['bm25_at_3']}/{report['expected_sections']} ｜"
          f"工作流引用覆盖 {report['cited_gold']}/{report['expected_sections']}")
    print(f"回复状态正确 {report['correct_status']}/{report['questions']} ｜"
          f"无证据拒答 {report['negative_abstained']}/{report['negative_questions']} ｜"
          f"引文逐字回查 {report['exact_quotes']}/{report['citations']}")
    print(f"仅按 BM25 命中直接摘录会误答 {report['negative_baseline_would_answer']}/"
          f"{report['negative_questions']} 个无证据问题")
    print(f"工作流耗时中位数 {report['median_ms']} ms")
    print(f"答复涵盖标注条件 {report['expected_facts'] - report['missing_facts']}/{report['expected_facts']}")
    if report["model_composed"] or report["vector_used"]:
        print(f"模型组织答复 {report['model_composed']} 轮 ｜向量命中 {report['vector_used']} 轮 ｜"
              f"补充原文条件 {report['source_conditions']} 条")
    for row in result["cases"]:
        if row["actual"] != row["expected"] or row["gold"] != row["cited_gold"] or row["missing_required"]:
            print(f"- {row['question']}  状态 {row['actual']}/{row['expected']}  "
                  f"章节 {row['cited_gold']}/{row['gold']}  {row['locations']}  缺少条件 {row['missing_required']}")


if __name__ == "__main__":
    main()
