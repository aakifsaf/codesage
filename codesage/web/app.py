"""
FastAPI Web UI for CodeSage - Privacy-First AI Code Auditor
"""
from datetime import datetime
import html
import json
import logging
import re
import shutil
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import uvicorn

from ..auditor import LLMConnectionError, get_auditor
from ..config import settings
from ..sarif import issues_to_sarif
from ..vector_store import get_vector_store

logger = logging.getLogger(__name__)

MAX_FILES_PER_UPLOAD = 500
MAX_FILE_SIZE_BYTES = settings.max_file_size_bytes
MAX_TOTAL_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB aggregate per upload
PROJECT_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,49}$")

app = FastAPI(
    title="CodeSage",
    description="Privacy-First AI Semantic Code Auditor",
    version="0.2.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)

static_dir = Path(__file__).parent / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

templates_dir = Path(__file__).parent / "templates"
templates_dir.mkdir(exist_ok=True)
templates = Jinja2Templates(directory=templates_dir)

_state_lock = threading.Lock()
active_projects: Dict[str, Dict[str, Any]] = {}
cached_reports: Dict[str, Dict[str, Any]] = {}
_store_cache: Dict[str, Any] = {}


def _get_cached_store(project_name: str):
    """Return a cached CodeVectorStore instance per project under _state_lock."""
    with _state_lock:
        store = _store_cache.get(project_name)
        if store is None:
            store = get_vector_store(project_name)
            _store_cache[project_name] = store
        return store


def _validate_project_name(project_name: str) -> str:
    """Validate project_name to prevent path traversal and invalid Chroma collection names."""
    if not project_name or not PROJECT_NAME_PATTERN.match(project_name):
        raise HTTPException(
            status_code=400,
            detail="Invalid project name. Use 1-50 alphanumeric characters, '-' or '_' starting with a letter/digit.",
        )
    return project_name


def _safe_upload_path(base_dir: Path, raw_filename: Optional[str]) -> Path:
    """Resolve an uploaded filename safely inside base_dir, rejecting path traversal."""
    if not raw_filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a filename.")
    cleaned = raw_filename.replace("\\", "/").lstrip("/")
    base_resolved = base_dir.resolve()
    target = (base_resolved / cleaned).resolve()
    if not target.is_relative_to(base_resolved) or target == base_resolved:
        raise HTTPException(status_code=400, detail="Invalid file path.")
    return target


async def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
    """Read an UploadFile in chunks, failing fast if it exceeds max_bytes."""
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=400,
                detail=f"File '{Path(upload.filename or 'upload').name}' exceeds max size of {max_bytes // (1024 * 1024)} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _list_persisted_projects() -> List[str]:
    """Return sorted project names found in memory or persisted under chroma_persist_dir."""
    with _state_lock:
        names = set(active_projects.keys())
    persist_root = settings.chroma_persist_dir
    if persist_root and persist_root.exists():
        for entry in persist_root.iterdir():
            if entry.is_dir() and PROJECT_NAME_PATTERN.match(entry.name):
                names.add(entry.name)
    return sorted(names)


def _project_exists(project_name: str) -> bool:
    with _state_lock:
        if project_name in active_projects:
            return True
    persist_root = settings.chroma_persist_dir
    return bool(persist_root and (persist_root / project_name).is_dir())


def _save_cached_report(project_name: str, report: Dict[str, Any]) -> None:
    """Persist latest audit report in memory and on disk so exports never re-run the LLM."""
    with _state_lock:
        cached_reports[project_name] = report
    settings.ensure_dirs()
    if settings.reports_dir:
        report_path = (settings.reports_dir / f"{project_name}.json").resolve()
        if report_path.is_relative_to(settings.reports_dir.resolve()):
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")


def _load_cached_report(project_name: str) -> Optional[Dict[str, Any]]:
    with _state_lock:
        if project_name in cached_reports:
            return cached_reports[project_name]
    if settings.reports_dir:
        report_path = (settings.reports_dir / f"{project_name}.json").resolve()
        if report_path.is_relative_to(settings.reports_dir.resolve()) and report_path.is_file():
            return json.loads(report_path.read_text(encoding="utf-8"))
    return None


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    """Home page with upload form."""
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "title": "CodeSage - Privacy-First AI Code Auditor"},
    )


@app.get("/api/health")
def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "codesage",
        "version": "0.2.0",
        "llm_model": settings.llm_model,
        "privacy": "100% local processing",
    }


@app.post("/api/projects")
async def create_project(
    project_name: str = Form(...),
    files: List[UploadFile] = File(...),
):
    """Create or update a project by uploading code files."""
    _validate_project_name(project_name)
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400, detail=f"Too many files (max {MAX_FILES_PER_UPLOAD})."
        )

    temp_dir = Path(tempfile.mkdtemp(prefix="codesage_upload_"))
    try:
        total_upload_bytes = 0
        for file in files:
            target_path = _safe_upload_path(temp_dir, file.filename)
            content = await _read_bounded_upload(file, MAX_FILE_SIZE_BYTES)
            total_upload_bytes += len(content)
            if total_upload_bytes > MAX_TOTAL_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Total upload size exceeds {MAX_TOTAL_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
                )
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(content)

        def _index():
            vector_store = _get_cached_store(project_name)
            return vector_store.index_project(temp_dir, clear_existing=False)

        stats = await run_in_threadpool(_index)
        with _state_lock:
            active_projects[project_name] = {
                "name": project_name,
                "indexed_at": datetime.now().timestamp(),
                "stats": stats,
            }

        return {
            "success": True,
            "project": project_name,
            "message": "Project indexed successfully",
            "stats": stats,
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error creating project '%s'", project_name)
        raise HTTPException(status_code=500, detail="Failed to index project.")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/api/audit")
def run_audit(
    project_name: str = Form(...),
    audit_type: str = Form("security"),
    custom_query: Optional[str] = Form(None),
):
    """Run an audit on an indexed project."""
    _validate_project_name(project_name)
    if not _project_exists(project_name):
        raise HTTPException(status_code=404, detail=f"Project '{project_name}' not found")

    try:
        auditor = get_auditor(project_name)

        if custom_query:
            issues = auditor.audit_query(
                custom_query, audit_type if audit_type != "custom" else None
            )
            result = {
                "audit_type": "custom_query",
                "query": custom_query,
                "issues": issues,
                "summary": {
                    "total_issues": len(issues),
                    "severity_counts": count_severities(issues),
                },
            }
        elif audit_type == "full":
            result = auditor.full_project_audit(sample_files=10)
        else:
            query = f"Analyze code for {audit_type} issues"
            issues = auditor.audit_query(query, audit_type)
            result = {
                "audit_type": audit_type,
                "issues": issues,
                "summary": {
                    "total_issues": len(issues),
                    "severity_counts": count_severities(issues),
                },
            }

        _save_cached_report(project_name, result)
        return {
            "success": True,
            "project": project_name,
            "audit_type": audit_type,
            "result": result,
        }
    except LLMConnectionError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error auditing project '%s'", project_name)
        raise HTTPException(status_code=500, detail="Audit failed.")


@app.get("/api/projects/{project_name}")
def get_project_info(project_name: str):
    """Get information about a project."""
    _validate_project_name(project_name)
    if not _project_exists(project_name):
        raise HTTPException(status_code=404, detail="Project not found")

    vector_store = _get_cached_store(project_name)
    stats = vector_store.get_collection_stats()
    with _state_lock:
        info = active_projects.get(project_name, {"name": project_name, "stats": stats})

    return {
        "project": project_name,
        "active": True,
        "stats": stats,
        "info": info,
    }


@app.get("/api/projects")
def list_projects():
    """List all indexed projects."""
    projects = _list_persisted_projects()
    return {"projects": projects, "count": len(projects)}


@app.delete("/api/projects/{project_name}")
def delete_project(project_name: str):
    """Delete a project, its index, and any cached reports."""
    _validate_project_name(project_name)
    try:
        if _project_exists(project_name):
            vector_store = _get_cached_store(project_name)
            vector_store.clear_index()
            with _state_lock:
                _store_cache.pop(project_name, None)
                active_projects.pop(project_name, None)
                cached_reports.pop(project_name, None)
            persist_dir = (settings.chroma_persist_dir.resolve() / project_name).resolve()
            if persist_dir.is_relative_to(settings.chroma_persist_dir.resolve()) and persist_dir.exists():
                shutil.rmtree(persist_dir, ignore_errors=True)
            if settings.reports_dir:
                report_path = settings.reports_dir / f"{project_name}.json"
                if report_path.exists():
                    report_path.unlink(missing_ok=True)

        return {"success": True, "message": f"Project '{project_name}' deleted"}
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error deleting project '%s'", project_name)
        raise HTTPException(status_code=500, detail="Failed to delete project.")


@app.post("/api/analyze-file")
async def analyze_single_file(
    file: UploadFile = File(...),
    audit_type: str = Form("security"),
):
    """Analyze a single file without creating a persistent project."""
    safe_name = Path(file.filename or "snippet.py").name
    content_bytes = await _read_bounded_upload(file, MAX_FILE_SIZE_BYTES)
    file_content = content_bytes.decode("utf-8", errors="replace")

    temp_project = f"temp_{uuid.uuid4().hex[:12]}"
    temp_dir = Path(tempfile.mkdtemp(prefix="codesage_single_"))

    try:
        temp_file_path = _safe_upload_path(temp_dir, safe_name)
        temp_file_path.write_text(file_content, encoding="utf-8")

        def _analyze():
            vector_store = get_vector_store(temp_project)
            try:
                vector_store.index_project(temp_dir, clear_existing=True)
                auditor = get_auditor(temp_project)
                query = f"File: {safe_name}\n\nContent:\n{file_content[:4000]}"
                category = None if audit_type == "full" else audit_type
                return auditor.audit_query(query, category, exclude_source=safe_name)
            finally:
                vector_store.clear_index()
                shutil.rmtree(vector_store.persist_dir, ignore_errors=True)

        issues = await run_in_threadpool(_analyze)

        return {
            "success": True,
            "filename": safe_name,
            "audit_type": audit_type,
            "issues": issues,
            "summary": {
                "total_issues": len(issues),
                "severity_counts": count_severities(issues),
            },
        }
    except LLMConnectionError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error analyzing single file '%s'", safe_name)
        raise HTTPException(status_code=500, detail="File analysis failed.")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.get("/api/export/{project_name}")
def export_results(project_name: str, format: str = "json"):
    """Export the latest cached audit results (or run once if none cached)."""
    _validate_project_name(project_name)
    if not _project_exists(project_name):
        raise HTTPException(status_code=404, detail="Project not found")

    result = _load_cached_report(project_name)
    if result is None:
        try:
            auditor = get_auditor(project_name)
            result = auditor.full_project_audit(sample_files=5)
            _save_cached_report(project_name, result)
        except LLMConnectionError as e:
            raise HTTPException(status_code=503, detail=str(e))

    if format == "json":
        return JSONResponse(content=result)
    if format == "html":
        return HTMLResponse(content=generate_html_report(result, project_name))
    if format == "sarif":
        sarif_doc = issues_to_sarif(result.get("issues", []))
        return JSONResponse(content=sarif_doc, media_type="application/sarif+json")
    raise HTTPException(status_code=400, detail=f"Unsupported format: {format}")


def count_severities(issues: List[Dict[str, Any]]) -> Dict[str, int]:
    """Count issues by severity."""
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    for issue in issues:
        severity = str(issue.get("severity", "medium")).lower()
        if severity in counts:
            counts[severity] += 1
    return counts


def generate_html_report(result: Dict[str, Any], project_name: str) -> str:
    """Generate an XSS-safe HTML report from audit results."""
    issues = result.get("issues", [])
    summary = result.get("summary", {})
    safe_project = html.escape(project_name)
    safe_model = html.escape(settings.llm_model)
    allowed_severities = {"critical", "high", "medium", "low", "info"}

    html_out = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>CodeSage Audit Report - {safe_project}</title>
        <style>
            body {{ font-family: Arial, sans-serif; margin: 40px; }}
            .header {{ background: #2c3e50; color: white; padding: 20px; border-radius: 10px; }}
            .summary {{ background: #ecf0f1; padding: 20px; border-radius: 10px; margin: 20px 0; }}
            .issue {{ border-left: 5px solid #e74c3c; padding: 15px; margin: 15px 0; background: white; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }}
            .critical {{ border-color: #e74c3c; }}
            .high {{ border-color: #e67e22; }}
            .medium {{ border-color: #f1c40f; }}
            .low {{ border-color: #2ecc71; }}
            .info {{ border-color: #3498db; }}
            pre {{ background: #f8f9fa; padding: 10px; border-radius: 5px; overflow-x: auto; }}
            .severity-badge {{ padding: 3px 8px; border-radius: 3px; color: white; font-size: 12px; }}
            .critical-badge {{ background: #e74c3c; }}
            .high-badge {{ background: #e67e22; }}
            .medium-badge {{ background: #f1c40f; color: #333; }}
            .low-badge {{ background: #2ecc71; }}
            .info-badge {{ background: #3498db; }}
        </style>
    </head>
    <body>
        <div class="header">
            <h1>CodeSage Audit Report</h1>
            <p>Project: {safe_project} | Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
            <p>Privacy: 100% local processing | Model: {safe_model}</p>
        </div>

        <div class="summary">
            <h2>Summary</h2>
            <p>Total Issues Found: {len(issues)}</p>
    """

    sev_dist = summary.get("severity_distribution") or summary.get("severity_counts") or {}
    for severity, count in sev_dist.items():
        sev_class = severity if severity in allowed_severities else "info"
        html_out += (
            f'<span class="severity-badge {sev_class}-badge">'
            f'{html.escape(str(severity))}: {int(count)}</span> '
        )

    html_out += "</div>"

    if issues:
        html_out += "<h2>Issues Found</h2>"
        for issue in issues:
            raw_sev = str(issue.get("severity", "medium")).lower()
            sev_class = raw_sev if raw_sev in allowed_severities else "info"
            title = html.escape(str(issue.get("title", "Untitled Issue")))
            category = html.escape(str(issue.get("category", "misc")))
            file_name = html.escape(str(issue.get("file", "unknown")))
            line_num = html.escape(str(issue.get("line", 0)))
            try:
                confidence = min(max(float(issue.get("confidence", 0.5)), 0.0), 1.0) * 100
            except (TypeError, ValueError):
                confidence = 50.0
            description = html.escape(str(issue.get("description", "")))

            html_out += f"""
            <div class="issue {sev_class}">
                <h3>{title}
                    <span class="severity-badge {sev_class}-badge">{sev_class.upper()}</span>
                </h3>
                <p><strong>Category:</strong> {category} |
                   <strong>Confidence:</strong> {confidence:.0f}%</p>
                <p><strong>File:</strong> {file_name}:{line_num}</p>
                <p><strong>Description:</strong> {description}</p>
            """

            if issue.get("code_snippet"):
                snippet = html.escape(str(issue["code_snippet"]))
                html_out += f"""
                <p><strong>Code Snippet:</strong></p>
                <pre><code>{snippet}</code></pre>
                """

            if issue.get("recommendation"):
                rec = html.escape(str(issue["recommendation"]))
                html_out += f"<p><strong>Recommendation:</strong> {rec}</p>"

            html_out += "</div>"
    else:
        html_out += """
        <div style="text-align: center; padding: 40px; background: #d4edda; border-radius: 10px;">
            <h2 style="color: #155724;">No Issues Found!</h2>
            <p>Your code appears to be clean and secure.</p>
        </div>
        """

    html_out += """
        <div style="margin-top: 40px; padding: 20px; background: #f8f9fa; border-radius: 10px; text-align: center;">
            <p>Generated by <strong>CodeSage</strong> - Privacy-First AI Code Auditor</p>
            <p>All analysis performed locally | Powered by Ollama + ChromaDB</p>
        </div>
    </body>
    </html>
    """

    return html_out


def start_server(host: str = "127.0.0.1", port: int = 8000):
    """Start the FastAPI server."""
    print(f"Starting CodeSage Web UI at http://{host}:{port}")
    print(f"Privacy: 100% local processing | Model: {settings.llm_model}")
    print(f"API Docs: http://{host}:{port}/api/docs")
    print(f"Redoc: http://{host}:{port}/api/redoc")
    print("\nPress Ctrl+C to stop the server")

    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    start_server()
