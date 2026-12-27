"""Repeatable knowledge retrieval evaluation: Recall@k, MRR, nDCG@k, citation precision, latency."""

from __future__ import annotations

import json
import math
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.knowledge.embeddings import get_embedding_provider
from app.knowledge.ingestion import KnowledgeIngestionService
from app.knowledge.retrieval import KnowledgeRetriever, mean, percentile
from app.models.enums import KnowledgeAccessLevel, KnowledgeSourceType
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeDocumentVersion

REPO_ROOT = Path(__file__).resolve().parents[3]
EVAL_DIR = Path(__file__).resolve().parents[2] / "evaluation"
DEFAULT_DATASET = EVAL_DIR / "knowledge_eval.json"
DEFAULT_BASELINE = EVAL_DIR / "baseline.json"
DEFAULT_LATEST = EVAL_DIR / "latest_results.json"
DEFAULT_REPORT_MD = REPO_ROOT / "docs" / "milestone-4-evaluation.md"
EVAL_PREFIX = "[eval] "
REGRESSION_TOLERANCE = 0.03


def load_dataset(path: Path | None = None) -> dict:
    path = path or DEFAULT_DATASET
    return json.loads(path.read_text(encoding="utf-8"))


def _doc_ranking(references: list[dict]) -> list[str]:
    ranked: list[str] = []
    for ref in references:
        doc_id = ref["document_id"]
        if doc_id not in ranked:
            ranked.append(doc_id)
    return ranked


def _recall_at_k(ranked: list[str], expected: set[str], k: int) -> float:
    if not expected:
        return 0.0
    hits = len(set(ranked[:k]) & expected)
    return hits / len(expected)


def _mrr(ranked: list[str], expected: set[str]) -> float:
    for index, doc_id in enumerate(ranked, start=1):
        if doc_id in expected:
            return 1.0 / index
    return 0.0


def _ndcg_at_k(ranked: list[str], expected: set[str], k: int) -> float:
    if not expected:
        return 0.0
    dcg = 0.0
    for index, doc_id in enumerate(ranked[:k], start=1):
        if doc_id in expected:
            dcg += 1.0 / math.log2(index + 1)
    ideal_hits = min(k, len(expected))
    idcg = sum(1.0 / math.log2(index + 1) for index in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def _citation_precision(references: list[dict], expected: set[str]) -> float:
    if not references:
        return 0.0
    relevant = sum(1 for ref in references if ref["document_id"] in expected)
    return relevant / len(references)


def _grounded_reference(ref: dict, index: dict[str, dict]) -> bool:
    doc = index.get(ref["document_id"])
    if doc is None:
        return False
    if ref["chunk_id"] not in {chunk["chunk_id"] for chunk in doc["chunks"]}:
        return False
    if ref["version"] != doc["version"]:
        return False
    snippet = re.sub(r"\s+", " ", ref["snippet"].replace("…", " ")).strip()
    chunk_text = re.sub(r"\s+", " ", doc["chunk_text"][ref["chunk_id"]]).strip()
    core = snippet[:80]
    return bool(core) and core in chunk_text


def _index_external_reference(retriever: KnowledgeRetriever, ref: dict, index: dict[str, dict]) -> None:
    doc_key = ref["document_id"]
    if doc_key in index:
        return
    try:
        document_id = uuid.UUID(str(doc_key))
    except ValueError:
        return
    document = retriever.db.get(KnowledgeDocument, document_id)
    if document is None:
        return
    version = retriever.db.scalars(
        select(KnowledgeDocumentVersion).where(
            KnowledgeDocumentVersion.document_id == document_id,
            KnowledgeDocumentVersion.version == ref["version"],
        )
    ).first()
    if version is None:
        return
    chunks = retriever.db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.version_id == version.id)).all()
    index[doc_key] = {
        "slug": document.title,
        "version": version.version,
        "chunks": [
            {"chunk_id": str(chunk.id), "chunk_index": chunk.chunk_index, "heading": chunk.heading_path} for chunk in chunks
        ],
        "chunk_text": {str(chunk.id): chunk.content for chunk in chunks},
    }


def _metrics_for_mode(
    retriever: KnowledgeRetriever,
    dataset: dict,
    doc_ids_by_slug: dict[str, str],
    chunk_index: dict[str, dict],
    *,
    mode: str,
    top_k: int,
    k_values: list[int],
) -> tuple[dict, list[dict], list[float]]:
    recalls = {k: [] for k in k_values}
    mrrs: list[float] = []
    ndcgs = {k: [] for k in k_values}
    precisions: list[float] = []
    grounded: list[float] = []
    latencies: list[float] = []
    per_query: list[dict] = []
    zero_results = 0
    reference_index = dict(chunk_index)
    for item in dataset["queries"]:
        expected = {doc_ids_by_slug[slug] for slug in item["expected"] if slug in doc_ids_by_slug}
        outcome = retriever.search(
            item["query"],
            user=None,
            top_k=top_k,
            min_score=0.0,
            mode=mode,
            persist=False,
            content_chars=200,
            snippet_chars=300,
        )
        for ref in outcome.references:
            _index_external_reference(retriever, ref, reference_index)
        ranked = _doc_ranking(outcome.references)
        for k in k_values:
            recalls[k].append(_recall_at_k(ranked, expected, k))
            ndcgs[k].append(_ndcg_at_k(ranked, expected, k))
        mrrs.append(_mrr(ranked, expected))
        precisions.append(_citation_precision(outcome.references, expected))
        grounded_flags = [_grounded_reference(ref, reference_index) for ref in outcome.references]
        grounded.append(mean([1.0 if flag else 0.0 for flag in grounded_flags]) if grounded_flags else 1.0)
        latencies.append(float(outcome.latency_ms))
        if not outcome.references:
            zero_results += 1
        per_query.append(
            {
                "id": item["id"],
                "query": item["query"],
                "expected": item["expected"],
                "returned": [
                    chunk_index.get(str(ref["document_id"]), {}).get("slug", ref["document_title"])
                    for ref in outcome.references
                ],
                "recall_at_{}".format(k_values[-1]) if k_values else "recall": _recall_at_k(ranked, expected, k_values[-1] if k_values else 5),
                "first_relevant_rank": next((i for i, doc_id in enumerate(ranked, 1) if doc_id in expected), None),
                "grounded": all(grounded_flags) if grounded_flags else True,
                "latency_ms": outcome.latency_ms,
                "degraded": outcome.degraded,
            }
        )
    metrics: dict = {}
    for k in k_values:
        metrics[f"recall@{k}"] = round(mean(recalls[k]), 4)
        metrics[f"ndcg@{k}"] = round(mean(ndcgs[k]), 4)
    metrics["mrr"] = round(mean(mrrs), 4)
    metrics["citation_precision"] = round(mean(precisions), 4)
    metrics["groundedness"] = round(mean(grounded), 4)
    metrics["zero_result_rate"] = round(zero_results / len(dataset["queries"]), 4) if dataset["queries"] else 0.0
    return metrics, per_query, latencies


def evaluate(
    db: Session,
    settings: Settings | None = None,
    *,
    dataset_path: Path | None = None,
    write_files: bool = True,
    check_baseline: bool = False,
    top_k: int | None = None,
) -> dict:
    settings = settings or get_settings()
    dataset = load_dataset(dataset_path)
    k_values = sorted(dataset.get("k_values", [1, 3, 5]))
    top_k = top_k or max(k_values)

    # Remove leftover evaluation fixtures from an interrupted run.
    stale_ids = db.scalars(select(KnowledgeDocument.id).where(KnowledgeDocument.title.like(f"{EVAL_PREFIX}%"))).all()
    if stale_ids:
        db.execute(delete(KnowledgeDocument).where(KnowledgeDocument.id.in_(stale_ids)))
        db.commit()

    ingestion = KnowledgeIngestionService(db, settings)
    doc_ids_by_slug: dict[str, str] = {}
    chunk_index: dict[str, dict] = {}
    created_ids: list[uuid.UUID] = []
    try:
        for item in dataset["corpus"]:
            outcome = ingestion.ingest_text(
                item["content"],
                title=f"{EVAL_PREFIX}{item['title']}",
                source_type=KnowledgeSourceType(item.get("source_type", "runbook")),
                source_ref=item.get("source_ref"),
                tags=item.get("tags", []),
                service_ids=None,
                summary=None,
                access_level=KnowledgeAccessLevel.organization,
                allowed_roles=[],
                actor=None,
            )
            db.commit()
            document = outcome.document
            if outcome.outcome == "created":
                created_ids.append(document.id)
            slug = item["slug"]
            doc_ids_by_slug[slug] = str(document.id)
            current = ingestion.current_version(document)
            db.refresh(document)
            chunks = list(document.chunks)
            chunk_index[str(document.id)] = {
                "slug": slug,
                "version": current.version if current else document.current_version,
                "chunks": [
                    {"chunk_id": str(chunk.id), "chunk_index": chunk.chunk_index, "heading": chunk.heading_path}
                    for chunk in chunks
                    if current is not None and chunk.version_id == current.id
                ],
                "chunk_text": {
                    str(chunk.id): chunk.content for chunk in chunks if current is not None and chunk.version_id == current.id
                },
            }

        retriever = KnowledgeRetriever(db, settings)
        hybrid_metrics, per_query, hybrid_latency = _metrics_for_mode(
            retriever, dataset, doc_ids_by_slug, chunk_index, mode="hybrid", top_k=top_k, k_values=k_values
        )
        ablations: dict[str, dict] = {}
        ablation_latency: dict[str, dict] = {}
        for mode in ("lexical", "semantic", "keyword"):
            metrics, _rows, latencies = _metrics_for_mode(
                retriever, dataset, doc_ids_by_slug, chunk_index, mode=mode, top_k=top_k, k_values=k_values
            )
            ablations[mode] = metrics
            ablation_latency[mode] = {
                "median_ms": round(percentile(latencies, 50), 2),
                "p95_ms": round(percentile(latencies, 95), 2),
            }
        latency = {
            "median_ms": round(percentile(hybrid_latency, 50), 2),
            "p95_ms": round(percentile(hybrid_latency, 95), 2),
            "max_ms": round(max(hybrid_latency), 2) if hybrid_latency else 0.0,
            "by_mode": ablation_latency,
        }
        try:
            provider = get_embedding_provider(settings)
            embedding = {"provider": provider.provider, "model": provider.model, "dimension": provider.dimension}
        except Exception:  # noqa: BLE001
            embedding = {"provider": settings.knowledge_embedding_provider, "model": None, "dimension": None}
        result = {
            "dataset": dataset.get("name", "knowledge-eval"),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "top_k": top_k,
            "k_values": k_values,
            "weights": {
                "lexical": settings.knowledge_weight_lexical,
                "semantic": settings.knowledge_weight_semantic,
                "keyword": settings.knowledge_weight_keyword,
            },
            "chunking": {
                "chunk_size": settings.knowledge_chunk_size,
                "chunk_overlap": settings.knowledge_chunk_overlap,
            },
            "embedding": embedding,
            "corpus": {
                "documents": len(dataset["corpus"]),
                "chunks": sum(len(item["chunks"]) for item in chunk_index.values()),
            },
            "queries": len(dataset["queries"]),
            "metrics": hybrid_metrics,
            "ablations": ablations,
            "latency": latency,
            "per_query": per_query,
        }
    finally:
        if created_ids:
            db.execute(delete(KnowledgeDocument).where(KnowledgeDocument.id.in_(created_ids)))
            db.commit()

    baseline_payload = {}
    regression = {"checked": False, "regressions": [], "tolerance": REGRESSION_TOLERANCE}
    if DEFAULT_BASELINE.exists():
        try:
            baseline_payload = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            baseline_payload = {}
        base_metrics = baseline_payload.get("metrics", {})
        regressions: list[dict] = []
        for key in ("recall@5", "mrr", "ndcg@5", "citation_precision"):
            if key in base_metrics and key in hybrid_metrics:
                floor = round(float(base_metrics[key]) - REGRESSION_TOLERANCE, 4)
                if hybrid_metrics[key] < floor:
                    regressions.append({"metric": key, "baseline": base_metrics[key], "current": hybrid_metrics[key], "floor": floor})
        regression = {"checked": bool(base_metrics), "regressions": regressions, "tolerance": REGRESSION_TOLERANCE}
    result["baseline"] = baseline_payload.get("metrics", {})
    result["regression"] = regression

    if write_files:
        DEFAULT_LATEST.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_LATEST.write_text(json.dumps(result, indent=2), encoding="utf-8")
        DEFAULT_REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_REPORT_MD.write_text(render_markdown(result), encoding="utf-8")
    if check_baseline and regression["regressions"]:
        raise SystemExit(
            "Evaluation regressed against baseline: "
            + ", ".join(f"{item['metric']} {item['current']} < {item['floor']}" for item in regression["regressions"])
        )
    return result


def load_latest_results() -> dict | None:
    if not DEFAULT_LATEST.exists():
        return None
    try:
        return json.loads(DEFAULT_LATEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def render_markdown(result: dict) -> str:
    metrics = result["metrics"]
    lines = [
        "# Milestone 4 knowledge retrieval evaluation",
        "",
        f"Generated: {result['generated_at']}  ",
        f"Dataset: `{result['dataset']}` — {result['queries']} queries over {result['corpus']['documents']} documents ({result['corpus']['chunks']} chunks), top-{result['top_k']}  ",
        f"Embedding: `{result['embedding']['provider']}` / `{result['embedding']['model']}` ({result['embedding']['dimension']} dims)  ",
        f"Weights: lexical {result['weights']['lexical']}, semantic {result['weights']['semantic']}, keyword {result['weights']['keyword']}  ",
        f"Chunking: {result['chunking']['chunk_size']} chars, {result['chunking']['chunk_overlap']} overlap",
        "",
        "Run with:",
        "",
        "```bash",
        "cd backend",
        "DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel' .venv/bin/python -m app.cli.evaluate_knowledge",
        "```",
        "",
        "## Hybrid retrieval vs single signals",
        "",
        "| Mode | Recall@5 | MRR | nDCG@5 | Citation precision | Groundedness | Zero-result rate |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    rows = [("hybrid", metrics)] + [(mode, result["ablations"][mode]) for mode in ("lexical", "semantic", "keyword") if mode in result["ablations"]]
    for label, values in rows:
        lines.append(
            f"| {label} | {values.get('recall@5', 0):.3f} | {values.get('mrr', 0):.3f} | {values.get('ndcg@5', 0):.3f} | "
            f"{values.get('citation_precision', 0):.3f} | {values.get('groundedness', 0):.3f} | {values.get('zero_result_rate', 0):.3f} |"
        )
    lines += [
        "",
        "Definitions: Recall@k and nDCG@k are computed over the ranked, de-duplicated document list; citation precision is the share of returned top-k references whose document is labelled relevant; groundedness checks that every reference resolves to the indexed document version and chunk text; zero-result rate is the share of queries returning no reference.",
        "",
        "## Latency (hybrid)",
        "",
        f"- Median: {result['latency']['median_ms']} ms",
        f"- p95: {result['latency']['p95_ms']} ms",
        f"- Max: {result['latency']['max_ms']} ms",
        "",
        "## Per-query results (hybrid)",
        "",
        "| Query | Expected | First relevant rank | References returned | Latency (ms) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in result["per_query"]:
        returned = ", ".join(dict.fromkeys(row["returned"]))[:160]
        lines.append(
            f"| {row['query'][:90]} | {', '.join(row['expected'])} | {row['first_relevant_rank'] if row['first_relevant_rank'] is not None else '—'} | {returned} | {row['latency_ms']} |"
        )
    regression = result.get("regression", {})
    lines += ["", "## Baseline regression check", ""]
    if regression.get("regressions"):
        for item in regression["regressions"]:
            lines.append(f"- REGRESSION: {item['metric']} = {item['current']} (baseline {item['baseline']}, floor {item['floor']})")
    elif regression.get("checked"):
        lines.append(f"No metric fell more than {regression['tolerance']} below the stored baseline.")
    else:
        lines.append("No baseline stored yet; record this run as the baseline.")
    lines.append("")
    return "\n".join(lines)
