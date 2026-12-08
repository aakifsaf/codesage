from codesage.auditor import AuditIssueParser


def test_parser_handles_valid_json():
    parser = AuditIssueParser()
    raw = '[{"title": "SQLi", "severity": "critical", "category": "security", "line": 10, "confidence": 0.9}]'
    issues = parser.parse(raw)
    assert len(issues) == 1
    assert issues[0]["title"] == "SQLi"
    assert issues[0]["severity"] == "critical"


def test_parser_strips_markdown_fences_and_handles_nested_braces():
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
```"""
    issues = parser.parse(raw)
    assert len(issues) == 1
    assert issues[0]["code_snippet"] == "x = [{}]"
    assert issues[0]["confidence"] == 1.0  # clamped to [0, 1]


def test_parser_returns_empty_list_on_garbage():
    parser = AuditIssueParser()
    assert parser.parse("not json at all") == []
