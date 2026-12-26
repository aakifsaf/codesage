import pytest
from langchain_core.documents import Document
from langchain_core.runnables import RunnableLambda

from codesage.auditor import AuditIssueParser, CodeAuditor, LLMConnectionError


def test_parser_handles_valid_json():
    parser = AuditIssueParser()
    raw = '[{"title": "SQLi", "severity": "critical", "category": "security", "line": 10, "confidence": 0.9}]'
    issues = parser.parse(raw)
    assert len(issues) == 1
    assert issues[0]["title"] == "SQLi"
    assert issues[0]["severity"] == "critical"


def test_parser_handles_wrapped_issues_object_and_coerces_bad_fields():
    parser = AuditIssueParser()
    raw = (
        '{"issues": [{"title": "XSS", "severity": "HIGH", "category": "Security", '
        '"line": "not-a-number", "confidence": "invalid"}]}'
    )
    issues = parser.parse(raw)
    assert len(issues) == 1
    assert issues[0]["severity"] == "high"
    assert issues[0]["category"] == "security"
    assert issues[0]["line"] == 0
    assert issues[0]["confidence"] == 0.5


def test_parser_strips_markdown_fences_and_ignores_trailing_brackets():
    parser = AuditIssueParser()
    raw = """Here is the audit:
```json
[
  {
    "title": "Dict Literal",
    "severity": "low",
    "category": "maintainability",
    "description": "Contains braces",
    "file": "app.py",
    "line": 5,
    "confidence": 1.5,
    "recommendation": "Ok",
    "code_snippet": "x = [{}]"
  }
]
```
Trailing note [1]"""
    issues = parser.parse(raw)
    assert len(issues) == 1
    assert issues[0]["code_snippet"] == "x = [{}]"
    assert issues[0]["confidence"] == 1.0


def test_parser_returns_empty_list_on_garbage():
    parser = AuditIssueParser()
    assert parser.parse("not json at all") == []


class _StubVectorStore:
    def __init__(self):
        self.last_exclude_source = None

    def search_hybrid(self, query: str, k: int = 8, exclude_source=None, rrf_k: int = 60):
        self.last_exclude_source = exclude_source
        return [
            (
                Document(
                    page_content="def helper(): pass",
                    metadata={"source": "helper.py", "symbol_name": "helper", "start_line": 1},
                ),
                0.032,
            )
        ]


def test_auditor_uses_cross_file_hybrid_rag_and_raises_on_llm_failure():
    store = _StubVectorStore()
    ok_llm = RunnableLambda(
        lambda _: '{"issues": [{"title": "Bug", "file": "auth.py", "severity": "medium", "confidence": 0.85}, {"title": "Leaked", "file": "helper.py", "severity": "high", "confidence": 0.95}, {"title": "Nit", "severity": "info", "confidence": 0.9}, {"title": "Noise", "severity": "low", "confidence": 0.3}]}'
    )
    auditor = CodeAuditor(project_name="demo", llm=ok_llm, vector_store=store)

    issues = auditor.audit_query("def login(): pass", category="security", exclude_source="auth.py")
    assert store.last_exclude_source == "auth.py"
    assert len(issues) == 1
    assert issues[0]["title"] == "Bug"
    assert issues[0]["file"] == "auth.py"

    def _boom(_):
        raise ConnectionError("Ollama offline")

    failing_auditor = CodeAuditor(
        project_name="demo", llm=RunnableLambda(_boom), vector_store=store
    )
    with pytest.raises(LLMConnectionError, match="Ollama offline"):
        failing_auditor.audit_query("def login(): pass")
