import json
from pathlib import Path
import sys

from codesage import cli


def test_cli_audit_query_exports_sarif(tmp_path: Path, monkeypatch):
    out_file = tmp_path / "report.sarif"

    class _FakeStore:
        def get_collection_stats(self):
            return {"total_chunks": 3, "unique_files": 1}

    class _FakeAuditor:
        vector_store = _FakeStore()

        def audit_query(self, query, category=None):
            return [
                {
                    "title": "Hardcoded Secret",
                    "severity": "high",
                    "category": "security",
                    "description": "API key committed in source.",
                    "file": "config.py",
                    "line": 4,
                    "confidence": 0.92,
                    "recommendation": "Use environment variables.",
                    "code_snippet": "API_KEY = 'secret'",
                }
            ]

    monkeypatch.setattr(cli, "get_auditor", lambda project_name: _FakeAuditor())
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "codesage",
            "audit",
            "query",
            "check secrets",
            "--category",
            "security",
            "--export",
            str(out_file),
        ],
    )

    cli.main()
    assert out_file.is_file()
    sarif = json.loads(out_file.read_text(encoding="utf-8"))
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"][0]["ruleId"] == "CODESAGE-SECURITY-001"
    assert sarif["runs"][0]["results"][0]["level"] == "error"
