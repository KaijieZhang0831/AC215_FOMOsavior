"""Retrieval-only evaluation: does a retriever find the documents a question's answer rests on?

    python -m agent retrieval-eval --retrievers corpus,http,hybrid [--k 5] [--out benchmark/results/retrieval.json]

131 of the 500 questions in benchmark/questions/questions_ms3.json name their evidence documents
(`evidence_docs`: corpus doc ids, checked by the benchmark's authors). For each of them the retriever is
asked the question as the user typed it, and its top-k results are compared with those ids. No LLM is
called, so a run is free and repeatable, and it isolates retrieval from planning and answer writing.

Per question, over the documents of the top-k results (a document counts once, however many of its chunks
were returned):

    hit       1 if any evidence document was retrieved
    recall    share of the evidence documents that were retrieved
    rr        1 / rank of the first evidence document (0 if none): its mean is MRR

Reported per retriever, overall and per question category, with the mean and p95 latency of retrieve()
and how many questions failed or were answered in a degraded way (HybridRetriever.last_error).
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from statistics import mean
from typing import Callable

from .retrieval import Retriever, document_id

DEFAULT_BENCH = "benchmark/questions/questions_ms3.json"


def load_questions(path: Path | str = DEFAULT_BENCH) -> list[dict]:
    """The questions that name evidence documents."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    questions = data["questions"] if isinstance(data, dict) else data
    return [q for q in questions if q.get("evidence_docs")]


def ranked_documents(chunks) -> list[str]:
    """Document ids in the order they first appear in the results."""
    seen: list[str] = []
    for chunk in chunks:
        doc = document_id(chunk)
        if doc not in seen:
            seen.append(doc)
    return seen


def score(retrieved: list[str], evidence: list[str]) -> dict:
    wanted = set(evidence)
    found = [doc for doc in retrieved if doc in wanted]
    first = next((i for i, doc in enumerate(retrieved, start=1) if doc in wanted), None)
    return {"hit": 1 if found else 0, "recall": len(set(found)) / len(wanted), "rr": 1 / first if first else 0.0}


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile; 0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered), max(1, math.ceil(p / 100 * len(ordered)))) - 1]


def summarize(items: list[dict]) -> dict:
    scored = [i for i in items if not i["error"]]
    return {"n": len(items),
            "hit_at_k": round(mean(i["hit"] for i in items), 4) if items else 0.0,
            "recall_at_k": round(mean(i["recall"] for i in items), 4) if items else 0.0,
            "mrr": round(mean(i["rr"] for i in items), 4) if items else 0.0,
            "latency_ms_mean": round(mean(i["latency_ms"] for i in scored)) if scored else 0,
            "latency_ms_p95": round(percentile([i["latency_ms"] for i in scored], 95)),
            "errors": sum(1 for i in items if i["error"]),
            "degraded": sum(1 for i in items if i["degraded"])}


def evaluate(retriever: Retriever, questions: list[dict], k: int = 5,
             clock: Callable[[], float] = time.monotonic) -> dict:
    """Ask every question; a retriever that raises scores 0 on that question and is counted in `errors`."""
    items = []
    for q in questions:
        started, error, chunks = clock(), None, []
        try:
            chunks = retriever.retrieve(q["question"], k)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        latency_ms = (clock() - started) * 1000
        retrieved = ranked_documents(chunks)
        items.append({"id": q["id"], "category": q.get("category") or "", "retrieved": retrieved,
                      "evidence": list(q["evidence_docs"]), "latency_ms": round(latency_ms, 1), "error": error,
                      "degraded": getattr(retriever, "last_error", None) if not error else None,
                      **score(retrieved, q["evidence_docs"])})
    categories = sorted({i["category"] for i in items})
    return {"retriever": retriever.name, "k": k, "summary": summarize(items),
            "by_category": {c: summarize([i for i in items if i["category"] == c]) for c in categories},
            "items": items}


class Cached:
    """Remembers a retriever's results per (query, k), so several hybrid settings reuse one keyword and one
    vector run instead of repeating them. Latency of a cached answer is near zero: compare latency on the
    first setting only."""

    def __init__(self, retriever: Retriever):
        self.retriever, self.name, self._results = retriever, retriever.name, {}

    def retrieve(self, query: str, k: int = 5):
        key = (query, k)
        if key not in self._results:
            self._results[key] = self.retriever.retrieve(query, k)
        return self._results[key]


def compare(reports: list[dict]) -> str:
    """A Markdown table, one row per retriever, plus which questions each one found that the first did not."""
    lines = ["| retriever | questions | Hit@k | Recall@k | MRR | mean ms | p95 ms | errors | degraded |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in reports:
        s = r["summary"]
        lines.append(f"| {r['retriever']} | {s['n']} | {s['hit_at_k']:.3f} | {s['recall_at_k']:.3f} | {s['mrr']:.3f} | "
                     f"{s['latency_ms_mean']} | {s['latency_ms_p95']} | {s['errors']} | {s['degraded']} |")
    base = {i["id"]: i["hit"] for i in reports[0]["items"]} if reports else {}
    for r in reports[1:]:
        gained = [i["id"] for i in r["items"] if i["hit"] and not base.get(i["id"])]
        lost = [i["id"] for i in r["items"] if not i["hit"] and base.get(i["id"])]
        lines.append(f"\n{r['retriever']} vs {reports[0]['retriever']}: finds {len(gained)} questions it misses, "
                     f"misses {len(lost)} it finds.")
    return "\n".join(lines)
