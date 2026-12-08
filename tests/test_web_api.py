from fastapi.testclient import TestClient
from codesage.web.app import app, generate_html_report

client = TestClient(app)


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
    html = generate_html_report(result, "<script>proj</script>")
    assert "<script>alert(1)</script>" not in html
    assert "<script>evil()</script>" not in html
    assert "<script>proj</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
