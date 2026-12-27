"""Run the knowledge retrieval evaluation dataset.

Usage (from backend/, with the virtualenv active):
    python -m app.cli.evaluate_knowledge
    python -m app.cli.evaluate_knowledge --check
    python -m app.cli.evaluate_knowledge --json-out evaluation/baseline.json

The command ingests the evaluation corpus into the configured database under the
``[eval] `` title prefix, runs every query through the hybrid retriever, cleans up the
fixtures, writes evaluation/latest_results.json and docs/milestone-4-evaluation.md, and
optionally compares the result against evaluation/baseline.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.knowledge.evaluation import DEFAULT_DATASET, evaluate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate SENTINEL knowledge retrieval.")
    parser.add_argument("--dataset", type=Path, default=None, help="Path to the evaluation dataset JSON.")
    parser.add_argument("--top-k", type=int, default=None, help="Number of references to retrieve per query.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero when metrics regress against baseline.json.")
    parser.add_argument("--json-out", type=Path, default=None, help="Also write the result JSON to this path (e.g. baseline.json).")
    parser.add_argument("--no-files", action="store_true", help="Do not write latest_results.json or the markdown report.")
    args = parser.parse_args(argv)

    settings = get_settings()
    if not settings.database_url:
        print("DATABASE_URL is not configured.", file=sys.stderr)
        return 2
    db = SessionLocal()
    try:
        result = evaluate(
            db,
            settings,
            dataset_path=args.dataset or DEFAULT_DATASET,
            write_files=not args.no_files,
            check_baseline=args.check,
            top_k=args.top_k,
        )
    finally:
        db.close()
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    hybrid = result["metrics"]
    print(f"Dataset: {result['dataset']} ({result['queries']} queries, {result['corpus']['chunks']} chunks, top-{result['top_k']})")
    print(
        "Hybrid: "
        f"Recall@5={hybrid['recall@5']:.3f} MRR={hybrid['mrr']:.3f} nDCG@5={hybrid['ndcg@5']:.3f} "
        f"citation_precision={hybrid['citation_precision']:.3f} groundedness={hybrid['groundedness']:.3f} "
        f"zero_result_rate={hybrid['zero_result_rate']:.3f}"
    )
    for mode, metrics in result["ablations"].items():
        print(
            f"{mode:<8}: Recall@5={metrics['recall@5']:.3f} MRR={metrics['mrr']:.3f} nDCG@5={metrics['ndcg@5']:.3f}"
        )
    print(f"Latency (hybrid): median={result['latency']['median_ms']} ms p95={result['latency']['p95_ms']} ms")
    regression = result["regression"]
    if regression.get("regressions"):
        for item in regression["regressions"]:
            print(f"REGRESSION: {item['metric']} = {item['current']} (baseline {item['baseline']}, floor {item['floor']})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
