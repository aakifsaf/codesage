"""
FastAPI Web UI for CodeSage - Privacy-First AI Code Auditor
"""
import os
import tempfile
import shutil
import json
from pathlib import Path
from typing import List, Optional, Dict, Any
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import uvicorn

from ..auditor import get_auditor
from ..vector_store import get_vector_store
from ..config import settings

# Initialize FastAPI app
app = FastAPI(
    title="CodeSage",
    description="Privacy-First AI Semantic Code Auditor",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc"
)

# Mount static files
static_dir = Path(__file__).parent / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

# Setup templates
templates_dir = Path(__file__).parent / "templates"
templates_dir.mkdir(exist_ok=True)
templates = Jinja2Templates(directory=templates_dir)

# Store temporary projects in memory (for demo)
active_projects: Dict[str, Dict[str, Any]] = {}


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    """Home page with upload form."""
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "title": "CodeSage - Privacy-First AI Code Auditor"}
    )


@app.get("/api/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "codesage",
        "version": "0.1.0",
        "llm_model": settings.llm_model,
        "privacy": "100% local processing"
    }


@app.post("/api/projects")
async def create_project(
    project_name: str = Form(...),
    files: List[UploadFile] = File(...)
):
    """
    Create a new project by uploading code files.
    """
    try:
        # Create temporary directory for uploaded files
        temp_dir = Path(tempfile.mkdtemp(prefix=f"codesage_{project_name}_"))
        
        # Save all uploaded files
        for file in files:
            # Preserve directory structure if provided
            file_path = temp_dir / file.filename
            file_path.parent.mkdir(parents=True, exist_ok=True)
            
            content = await file.read()
            with open(file_path, "wb") as f:
                f.write(content)
        
        # Index the project
        vector_store = get_vector_store(project_name)
        stats = vector_store.index_project(temp_dir, clear_existing=True)
        
        # Store project info
        active_projects[project_name] = {
            "name": project_name,
            "path": str(temp_dir),
            "indexed_at": os.path.getmtime(temp_dir),
            "stats": stats
        }
        
        # Cleanup temp directory after indexing
        shutil.rmtree(temp_dir)
        
        return {
            "success": True,
            "project": project_name,
            "message": f"Project indexed successfully",
            "stats": stats
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/audit")
async def run_audit(
    project_name: str = Form(...),
    audit_type: str = Form("security"),
    custom_query: Optional[str] = Form(None)
):
    """
    Run an audit on an indexed project.
    """
    try:
        if project_name not in active_projects:
            raise HTTPException(status_code=404, detail=f"Project '{project_name}' not found")
        
        auditor = get_auditor(project_name)
        
        if custom_query:
            # Custom query audit
            issues = auditor.audit_query(custom_query, audit_type if audit_type != "custom" else None)
            result = {
                "audit_type": "custom_query",
                "query": custom_query,
                "issues": issues,
                "summary": {
                    "total_issues": len(issues),
                    "severity_counts": count_severities(issues)
                }
            }
        elif audit_type == "full":
            # Full project audit
            result = auditor.full_project_audit(sample_files=10)
        else:
            # Category-specific audit
            query = f"Analyze code for {audit_type} issues"
            issues = auditor.audit_query(query, audit_type)
            result = {
                "audit_type": audit_type,
                "issues": issues,
                "summary": {
                    "total_issues": len(issues),
                    "severity_counts": count_severities(issues)
                }
            }
        
        return {
            "success": True,
            "project": project_name,
            "audit_type": audit_type,
            "result": result
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/projects/{project_name}")
async def get_project_info(project_name: str):
    """Get information about a project."""
    if project_name not in active_projects:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Get vector store stats
    vector_store = get_vector_store(project_name)
    stats = vector_store.get_collection_stats()
    
    return {
        "project": project_name,
        "active": True,
        "stats": stats,
        "info": active_projects[project_name]
    }


@app.get("/api/projects")
async def list_projects():
    """List all active projects."""
    return {
        "projects": list(active_projects.keys()),
        "count": len(active_projects)
    }


@app.delete("/api/projects/{project_name}")
async def delete_project(project_name: str):
    """Delete a project and its index."""
    try:
        if project_name in active_projects:
            # Clear vector store
            vector_store = get_vector_store(project_name)
            vector_store.clear_index()
            
            # Remove from active projects
            del active_projects[project_name]
        
        return {
            "success": True,
            "message": f"Project '{project_name}' deleted"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/analyze-file")
async def analyze_single_file(
    file: UploadFile = File(...),
    audit_type: str = Form("security")
):
    """
    Analyze a single file without creating a project.
    """
    try:
        # Save uploaded file temporarily
        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".py")
        content = await file.read()
        temp_file.write(content)
        temp_file.close()
        
        # Read file content
        with open(temp_file.name, 'r', encoding='utf-8') as f:
            file_content = f.read()
        
        # Create a temporary project name
        import hashlib
        project_hash = hashlib.md5(file.filename.encode()).hexdigest()[:8]
        temp_project = f"temp_{project_hash}"
        
        # Index the single file
        temp_dir = Path(tempfile.mkdtemp())
        temp_file_path = temp_dir / file.filename
        temp_file_path.write_text(file_content)
        
        vector_store = get_vector_store(temp_project)
        vector_store.index_project(temp_dir, clear_existing=True)
        
        # Run audit
        auditor = get_auditor(temp_project)
        query = f"File: {file.filename}\n\nContent:\n{file_content[:2000]}"
        issues = auditor.audit_query(query, audit_type)
        
        # Cleanup
        os.unlink(temp_file.name)
        shutil.rmtree(temp_dir)
        vector_store.clear_index()
        
        return {
            "success": True,
            "filename": file.filename,
            "audit_type": audit_type,
            "issues": issues,
            "summary": {
                "total_issues": len(issues),
                "severity_counts": count_severities(issues)
            }
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/export/{project_name}")
async def export_results(project_name: str, format: str = "json"):
    """
    Export audit results in different formats.
    """
    if project_name not in active_projects:
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Get latest audit (for demo, run a quick audit)
    auditor = get_auditor(project_name)
    result = auditor.full_project_audit(sample_files=5)
    
    if format == "json":
        return JSONResponse(content=result)
    elif format == "html":
        # Generate HTML report
        html_content = generate_html_report(result, project_name)
        return HTMLResponse(content=html_content)
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {format}")


def count_severities(issues: List[Dict[str, Any]]) -> Dict[str, int]:
    """Count issues by severity."""
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    for issue in issues:
        severity = issue.get("severity", "medium")
        if severity in counts:
            counts[severity] += 1
    return counts


def generate_html_report(result: Dict[str, Any], project_name: str) -> str:
    """Generate HTML report from audit results."""
    issues = result.get("issues", [])
    summary = result.get("summary", {})
    
    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>CodeSage Audit Report - {project_name}</title>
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
            <h1>🔍 CodeSage Audit Report</h1>
            <p>Project: {project_name} | Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
            <p>Privacy: 100% local processing | Model: {settings.llm_model}</p>
        </div>
        
        <div class="summary">
            <h2>📊 Summary</h2>
            <p>Total Issues Found: {len(issues)}</p>
    """
    
    # Add severity counts
    if "severity_distribution" in summary:
        for severity, count in summary["severity_distribution"].items():
            html += f'<span class="severity-badge {severity}-badge">{severity}: {count}</span> '
    
    html += """
        </div>
    """
    
    # Add issues
    if issues:
        html += "<h2>🔎 Issues Found</h2>"
        for issue in issues:
            severity = issue.get("severity", "medium")
            html += f"""
            <div class="issue {severity}">
                <h3>{issue.get('title', 'Untitled Issue')} 
                    <span class="severity-badge {severity}-badge">{severity.upper()}</span>
                </h3>
                <p><strong>Category:</strong> {issue.get('category', 'misc')} | 
                   <strong>Confidence:</strong> {issue.get('confidence', 0.5)*100:.0f}%</p>
                <p><strong>File:</strong> {issue.get('file', 'unknown')}:{issue.get('line', 0)}</p>
                <p><strong>Description:</strong> {issue.get('description', '')}</p>
            """
            
            if issue.get('code_snippet'):
                html += f"""
                <p><strong>Code Snippet:</strong></p>
                <pre><code>{issue['code_snippet']}</code></pre>
                """
            
            if issue.get('recommendation'):
                html += f"""
                <p><strong>✅ Recommendation:</strong> {issue['recommendation']}</p>
                """
            
            html += "</div>"
    else:
        html += """
        <div style="text-align: center; padding: 40px; background: #d4edda; border-radius: 10px;">
            <h2 style="color: #155724;">✅ No Issues Found!</h2>
            <p>Your code appears to be clean and secure.</p>
        </div>
        """
    
    html += """
        <div style="margin-top: 40px; padding: 20px; background: #f8f9fa; border-radius: 10px; text-align: center;">
            <p>Generated by <strong>CodeSage</strong> - Privacy-First AI Code Auditor</p>
            <p>🔒 All analysis performed locally | 🤖 Powered by Ollama + ChromaDB</p>
        </div>
    </body>
    </html>
    """
    
    return html


# CLI command to start the server
def start_server(host: str = "127.0.0.1", port: int = 8000):
    """Start the FastAPI server."""
    print(f"🚀 Starting CodeSage Web UI at http://{host}:{port}")
    print(f"🔒 Privacy: 100% local processing | 🤖 Model: {settings.llm_model}")
    print(f"📚 API Docs: http://{host}:{port}/api/docs")
    print(f"📊 Redoc: http://{host}:{port}/api/redoc")
    print("\nPress Ctrl+C to stop the server")
    
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    from datetime import datetime
    start_server()