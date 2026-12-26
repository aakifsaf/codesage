"""
Fast retrieval-only ablation benchmark comparing Dense vs. BM25 vs. Hybrid RRF.

Usage:
    python -m evals.eval_retrieval
"""
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import time
from typing import Dict, List

from codesage.vector_store import CodeVectorStore, compute_bm25_scores


@dataclass(frozen=True)
class RetrievalCase:
    query: str
    expected_source: str
    query_type: str  # "lexical" | "semantic" | "hybrid"


_MINI_REPO: Dict[str, str] = {
    "auth_service.py": (
        "def verify_jwt_signature(token: str, public_key: str) -> dict:\n"
        "    # Validates RS256 JWT token expiration and issuer claims\n"
        "    return decode_rs256(token, public_key)\n"
    ),
    "db_pool.py": (
        "def acquire_pg_conn(pool_cfg: dict):\n"
        "    # Opens a pooled PostgreSQL connection with statement_timeout\n"
        "    return create_pool(pool_cfg, timeout_ms=5000)\n"
    ),
    "rate_limiter.py": (
        "def check_sliding_window_quota(redis_client, ip_addr: str, limit: int = 60) -> bool:\n"
        "    # Enforces per-IP API request throttling using a sorted set\n"
        "    return redis_client.zcard(ip_addr) < limit\n"
    ),
    "crypto_helpers.py": (
        "import hmac, hashlib\n\n"
        "def constant_time_mac_check(secret: bytes, payload: bytes, sig: str) -> bool:\n"
        "    digest = hmac.new(secret, payload, hashlib.sha256).hexdigest()\n"
        "    return hmac.compare_digest(digest, sig)\n"
    ),
}

_RETRIEVAL_CASES: List[RetrievalCase] = [
    RetrievalCase("verify_jwt_signature RS256", "auth_service.py", "lexical"),
    RetrievalCase("acquire_pg_conn statement_timeout", "db_pool.py", "lexical"),
    RetrievalCase("prevent brute force API abuse with request throttling", "rate_limiter.py", "semantic"),
    RetrievalCase("prevent timing attacks when validating webhook signatures", "crypto_helpers.py", "semantic"),
    RetrievalCase("check_sliding_window_quota per-IP limit", "rate_limiter.py", "hybrid"),
    RetrievalCase("constant_time_mac_check hmac sha256", "crypto_helpers.py", "hybrid"),
]


def _score_rankings(ranked_sources: List[str], expected: str, k: int = 3) -> tuple[float, float]:
    top_k = ranked_sources[:k]
    recall = 1.0 if expected in top_k else 0.0
    mrr = 0.0
    for idx, src in enumerate(top_k, start=1):
        if src == expected:
            mrr = 1.0 / idx
            break
    return recall, mrr


def run_retrieval_eval(k: int = 3) -> Dict[str, Dict[str, float]]:
    """Evaluate Dense-only, BM25-only, and Hybrid RRF retrieval on Recall@K & MRR@K."""
    with tempfile.TemporaryDirectory(prefix="codesage_ret_eval_") as tmp:
        repo_dir = Path(tmp) / "repo"
        repo_dir.mkdir(parents=True, exist_ok=True)
        for name, content in _MINI_REPO.items():
            (repo_dir / name).write_text(content, encoding="utf-8")

        store = CodeVectorStore(project_name="codesage_retrieval_eval")
        store.index_project(repo_dir, clear_existing=True)
        all_docs = store.search_by_metadata({}, limit=100)

        results: Dict[str, Dict[str, float]] = {}
        try:
            for mode in ("dense", "bm25", "hybrid_rrf"):
                recalls: List[float] = []
                mrrs: List[float] = []
                latencies: List[float] = []

                for case in _RETRIEVAL_CASES:
                    t0 = time.perf_counter()
                    if mode == "dense":
                        docs = store.search_similar_code(case.query, k=k)
                        ranked = [(d.metadata or {}).get("source", "") for d in docs]
                    elif mode == "bm25":
                        scores = compute_bm25_scores(case.query, all_docs)
                        ordered = sorted(zip(all_docs, scores), key=lambda x: x[1], reverse=True)
                        ranked = [(d.metadata or {}).get("source", "") for d, _ in ordered[:k]]
                    else:
                        hybrid = store.search_hybrid(case.query, k=k)
                        ranked = [(d.metadata or {}).get("source", "") for d, _ in hybrid]
                    latencies.append((time.perf_counter() - t0) * 1000.0)

                    rec, mrr = _score_rankings(ranked, case.expected_source, k=k)
                    recalls.append(rec)
                    mrrs.append(mrr)

                results[mode] = {
                    f"recall@{k}": round(sum(recalls) / len(recalls), 4),
                    f"mrr@{k}": round(sum(mrrs) / len(mrrs), 4),
                    "avg_latency_ms": round(sum(latencies) / len(latencies), 2),
                }
        finally:
            store.clear_index()

    return results


if __name__ == "__main__":
    print(json.dumps(run_retrieval_eval(k=3), indent=2))
