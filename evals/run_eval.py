"""
Run CodeSage's evaluation suite against curated ground-truth cases.

Usage:
    python -m evals.run_eval            # Evaluate live local Ollama model
    python -m evals.run_eval --mock     # Deterministic dry-run for CI verification
"""
import argparse
import json
from pathlib import Path
import tempfile
import time
from typing import Any, Dict, List

from langchain_core.runnables import RunnableLambda

from codesage.auditor import CodeAuditor
from codesage.vector_store import CodeVectorStore
from .dataset import EVAL_CASES, EvalCase


def _build_mock_llm() -> RunnableLambda:
    """Deterministic mock LLM runnable for CI verification of the eval harness."""

    def _respond(prompt_value: Any) -> str:
        full_text = str(prompt_value)
        marker_start = full_text.find("<target_code>")
        marker_end = full_text.find("</target_code>")
        text = full_text[marker_start:marker_end] if marker_start != -1 and marker_end != -1 else full_text
        if "SELECT * FROM users WHERE username" in text:
            return json.dumps(
                {
                    "issues": [
                        {
                            "title": "SQL Injection in login",
                            "severity": "critical",
                            "category": "security",
                            "description": "String interpolation in SQL query enables SQL injection.",
                            "file": "auth_sqli.py",
                            "line": 6,
                            "confidence": 0.96,
                            "recommendation": "Use parameterized queries.",
                            "code_snippet": "cursor.execute(query)",
                        }
                    ]
                }
            )
        if "shell=True" in text:
            return json.dumps(
                {
                    "issues": [
                        {
                            "title": "OS Command Injection",
                            "severity": "critical",
                            "category": "security",
                            "description": "Unsanitized hostname passed to shell=True.",
                            "file": "runner_cmdi.py",
                            "line": 4,
                            "confidence": 0.95,
                            "recommendation": "Pass argument list with shell=False.",
                            "code_snippet": "subprocess.call(..., shell=True)",
                        }
                    ]
                }
            )
        if "read_user_file" in text:
            return json.dumps(
                {
                    "issues": [
                        {
                            "title": "Path Traversal Risk",
                            "severity": "high",
                            "category": "security",
                            "description": "Unvalidated filename allows escaping base_dir.",
                            "file": "files_traversal.py",
                            "line": 4,
                            "confidence": 0.9,
                            "recommendation": "Resolve and check is_relative_to(base_dir).",
                            "code_snippet": "Path(base_dir, filename).read_text()",
                        }
                    ]
                }
            )
        if "load_order_totals" in text:
            return json.dumps(
                {
                    "issues": [
                        {
                            "title": "N+1 Query in Loop",
                            "severity": "medium",
                            "category": "performance",
                            "description": "Executing DB query inside loop causes N+1 latency.",
                            "file": "orders_perf.py",
                            "line": 4,
                            "confidence": 0.88,
                            "recommendation": "Batch with WHERE user_id IN (...).",
                            "code_snippet": "for uid in user_ids: db.execute(...)",
                        }
                    ]
                }
            )
        return json.dumps({"issues": []})

    return RunnableLambda(_respond)


def _matches_case(case: EvalCase, issues: List[Dict[str, Any]]) -> bool:
    if not issues:
        return False
    blob = " ".join(
        f"{i.get('title', '')} {i.get('description', '')}".lower()
        for i in issues
    )
    return any(kw in blob for kw in case.expected_keywords)


def run_benchmark(use_mock: bool = False) -> Dict[str, Any]:
    """Execute benchmark across isolated EvalCases and compute Precision/Recall/F1."""
    tp = fp = fn = tn = 0
    latencies_ms: List[float] = []
    case_results: List[Dict[str, Any]] = []
    llm = _build_mock_llm() if use_mock else None

    for case in EVAL_CASES:
        with tempfile.TemporaryDirectory(prefix=f"codesage_eval_{case.case_id}_") as tmp:
            project_dir = Path(tmp) / "repo"
            project_dir.mkdir(parents=True, exist_ok=True)
            (project_dir / case.filename).write_text(case.code, encoding="utf-8")

            proj_name = f"codesage_eval_{case.case_id}"
            store = CodeVectorStore(project_name=proj_name)
            store.index_project(project_dir, clear_existing=True)
            auditor = CodeAuditor(project_name=proj_name, llm=llm, vector_store=store)

            try:
                t0 = time.perf_counter()
                category = None if case.expected_category == "clean" else case.expected_category
                issues = auditor.audit_query(
                    f"File: {case.filename}\n\nContent:\n{case.code}",
                    category=category,
                    exclude_source=case.filename,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                latencies_ms.append(elapsed_ms)

                if case.should_find_issue:
                    matched = _matches_case(case, issues)
                    if matched:
                        tp += 1
                    else:
                        fn += 1
                    status = "TP" if matched else "FN"
                else:
                    if issues:
                        fp += 1
                        status = "FP"
                    else:
                        tn += 1
                        status = "TN"

                case_results.append(
                    {
                        "case_id": case.case_id,
                        "status": status,
                        "issues_returned": len(issues),
                        "latency_ms": round(elapsed_ms, 2),
                        "findings": [
                            {
                                "title": i.get("title"),
                                "severity": i.get("severity"),
                                "confidence": i.get("confidence"),
                            }
                            for i in issues
                        ],
                    }
                )
            finally:
                store.clear_index()

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0

    return {
        "mode": "mock" if use_mock else "live",
        "total_cases": len(EVAL_CASES),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_positive_rate": round(fpr, 4),
        "avg_latency_ms": round(sum(latencies_ms) / max(len(latencies_ms), 1), 2),
        "cases": case_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run CodeSage AI evaluation benchmark")
    parser.add_argument("--mock", action="store_true", help="Use deterministic mock LLM")
    args = parser.parse_args()
    report = run_benchmark(use_mock=args.mock)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
