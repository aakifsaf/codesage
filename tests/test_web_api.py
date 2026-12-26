from fastapi.testclient import TestClient

from codesage.web import app as web_app

client = TestClient(web_app.app)


def test_health_endpoint():
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["service"] == "codesage"


def test_rejects_path_traversal_in_project_name():
    resp = client.post(
        "/api/projects",
        data={"project_name": "../../evil"},
        files=[("files", ("main.py", b"print(1)", "text/plain"))],
    )
    assert resp.status_code == 400


def test_rejects_path_traversal_in_uploaded_filename():
    resp = client.post(
        "/api/projects",
        data={"project_name": "valid-proj"},
        files=[("files", ("../../evil.py", b"print(1)", "text/plain"))],
    )
    assert resp.status_code == 400


def test_export_uses_cached_report_without_rerunning_auditor(monkeypatch):
    sample_report = {
        "summary": {"severity_distribution": {"high": 1}},
        "issues": [
            {
                "title": "Cached Issue",
                "severity": "high",
                "category": "security",
                "file": "app.py",
                "line": 12,
                "confidence": 0.9,
                "description": "From cache",
                "recommendation": "Fix it",
            }
        ],
    }
    monkeypatch.setattr(web_app, "_project_exists", lambda name: name == "cached-proj")
    monkeypatch.setattr(web_app, "_load_cached_report", lambda name: sample_report)
    monkeypatch.setattr(
        web_app,
        "get_auditor",
        lambda name: (_ for _ in ()).throw(AssertionError("Should not re-run auditor")),
    )

    resp_json = client.get("/api/export/cached-proj?format=json")
    assert resp_json.status_code == 200
    assert resp_json.json()["issues"][0]["title"] == "Cached Issue"

    resp_html = client.get("/api/export/cached-proj?format=html")
    assert resp_html.status_code == 200
    assert "Cached Issue" in resp_html.text

    resp_sarif = client.get("/api/export/cached-proj?format=sarif")
    assert resp_sarif.status_code == 200
    sarif = resp_sarif.json()
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"][0]["level"] == "error"
    assert sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 12


def test_audit_endpoint_returns_503_when_ollama_unavailable(monkeypatch):
    class _FailingAuditor:
        def audit_query(self, query, category=None):
            raise web_app.LLMConnectionError("Ollama unreachable")

    monkeypatch.setattr(web_app, "_project_exists", lambda name: True)
    monkeypatch.setattr(web_app, "get_auditor", lambda name: _FailingAuditor())

    resp = client.post(
        "/api/audit",
        data={"project_name": "demo-proj", "audit_type": "security"},
    )
    assert resp.status_code == 503
    assert "Ollama unreachable" in resp.json()["detail"]


def test_html_report_escapes_xss_payloads():
    result = {
        "summary": {"severity_distribution": {"critical": 1}},
        "issues": [
            {
                "title": "<script>alert(1)</script>",
                "severity": "critical",
                "category": "security",
                "file": "<img src=x onerror=alert(2)>",
                "line": 1,
                "confidence": 0.9,
                "description": "<b>desc</b>",
                "code_snippet": "<script>evil()</script>",
                "recommendation": "<i>fix</i>",
            }
        ],
    }
    html = web_app.generate_html_report(result, "<script>proj</script>")
    assert "<script>alert(1)</script>" not in html
    assert "<script>evil()</script>" not in html
    assert "<script>proj</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
