"""
Command Line Interface for CodeSage.
"""
import argparse
import json
import logging
import sys
from pathlib import Path

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.syntax import Syntax
from rich.table import Table

from .auditor import LLMConnectionError, get_auditor
from .config import settings
from .sarif import issues_to_sarif
from .vector_store import get_vector_store

# Configure logging
logging.basicConfig(
    level=getattr(logging, settings.log_level, logging.INFO),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Rich console for beautiful output
console = Console()


def print_banner():
    """Print CodeSage banner."""
    banner = """
    ╔═══════════════════════════════════════════════════════════╗
    ║                   [bold cyan]CodeSage[/bold cyan] v0.1.0                         ║
    ║      Privacy-First AI Semantic Code Auditor               ║
    ╚═══════════════════════════════════════════════════════════╝
    """
    console.print(banner)
    console.print(f"[dim]LLM: {settings.llm_model} | Embeddings: {settings.embedding_model}[/dim]\n")


def index_command(args):
    """Handle index command."""
    print_banner()
    
    project_path = Path(args.path).resolve()
    if not project_path.exists():
        console.print(f"[red]Error: Path does not exist: {project_path}[/red]")
        sys.exit(1)
    
    project_name = args.project_name or project_path.name
    
    console.print(f"[bold]Indexing project:[/bold] {project_name}")
    console.print(f"[dim]Source: {project_path}[/dim]")
    console.print(f"[dim]Extensions: {', '.join(settings.code_extensions)}[/dim]")
    console.print(f"[dim]Ignoring: {', '.join(settings.ignore_dirs)}[/dim]\n")
    
    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
            transient=True,
        ) as progress:
            task = progress.add_task("Indexing codebase...", total=None)
            
            # Initialize vector store and index
            vector_store = get_vector_store(project_name)
            stats = vector_store.index_project(
                project_path, 
                clear_existing=args.clear
            )
            
            progress.update(task, completed=True)
        
        # Display results
        console.print("\n[green]✓ Indexing complete![/green]")
        
        table = Table(title="Indexing Statistics", show_header=False)
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="white")
        
        table.add_row("Project", vector_store.project_name)
        table.add_row("Files Indexed", str(stats.get("total_files", 0)))
        table.add_row("Code Chunks", str(stats.get("indexed_chunks", 0)))
        table.add_row("Vector Database", str(vector_store.persist_dir))
        
        console.print(table)

    except KeyboardInterrupt:
        console.print("\n[yellow]Indexing interrupted by user.[/yellow]")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Error during indexing: {e}[/red]")
        logger.exception("Indexing failed")
        sys.exit(1)


def audit_command(args):
    """Handle audit command."""
    print_banner()
    
    project_name = args.project_name or "default_project"
    
    try:
        auditor = get_auditor(project_name)
        stats = auditor.vector_store.get_collection_stats()
        
        if stats.get('total_chunks', 0) == 0:
            console.print("[yellow]Project not indexed. Please run 'codesage index' first.[/yellow]")
            return
        
        if args.mode == "query":
            console.print(f"[bold]Auditing query:[/bold] {args.query[:100]}...\n")
            issues = auditor.audit_query(args.query, args.category)
            
        elif args.mode == "file":
            file_path = Path(args.file).resolve()
            if not file_path.exists():
                console.print(f"[red]File not found: {file_path}[/red]")
                return
            
            console.print(f"[bold]Auditing file:[/bold] {file_path}\n")
            issues = auditor.audit_file(file_path)
            
        elif args.mode == "project":
            console.print(f"[bold]Performing full project audit:[/bold] {project_name}\n")
            console.print("[dim]This may take several minutes depending on codebase size...[/dim]\n")
            
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
                transient=True,
            ) as progress:
                task = progress.add_task("Auditing project...", total=None)
                result = auditor.full_project_audit(sample_files=args.sample)
                progress.update(task, completed=True)
            
            issues = result.get("issues", [])
            summary = result.get("summary", {})
            
            # Display summary
            if summary.get("status") == "completed":
                console.print("\n[green]✓ Project audit complete![/green]\n")
                
                summary_table = Table(title="Audit Summary")
                summary_table.add_column("Metric", style="cyan")
                summary_table.add_column("Value", style="white")
                
                summary_table.add_row("Project", summary.get("project", "unknown"))
                summary_table.add_row("Files Sampled", str(summary.get("total_files_sampled", 0)))
                summary_table.add_row("Total Issues Found", str(summary.get("total_issues_found", 0)))
                
                # Severity distribution
                severity_dist = summary.get("severity_distribution", {})
                severity_str = ", ".join([f"{k}: {v}" for k, v in severity_dist.items()])
                summary_table.add_row("Severity Distribution", severity_str)
                
                console.print(summary_table)
                console.print()
        
        else:
            console.print("[red]Invalid audit mode.[/red]")
            return
        
        # Display issues
        if not issues:
            console.print("[green]No issues found! Your code looks clean. 🎉[/green]")
            return
        
        # Group issues by severity
        severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
        issues_by_severity = {}
        
        for issue in issues:
            severity = issue.get("severity", "info")
            if severity not in issues_by_severity:
                issues_by_severity[severity] = []
            issues_by_severity[severity].append(issue)
        
        # Display issues grouped by severity
        for severity in sorted(issues_by_severity.keys(), key=lambda x: severity_order.get(x, 5)):
            severity_issues = issues_by_severity[severity]
            
            # Color coding for severity
            if severity == "critical":
                color = "red"
                icon = "🔥"
            elif severity == "high":
                color = "bright_red"
                icon = "⚠️"
            elif severity == "medium":
                color = "yellow"
                icon = "📝"
            elif severity == "low":
                color = "blue"
                icon = "ℹ️"
            else:
                color = "dim"
                icon = "📄"
            
            console.print(f"\n{icon} [bold {color}]{severity.upper()} Issues ({len(severity_issues)})[/bold {color}]")
            console.print(f"[{color}]{'─' * 50}[/{color}]")
            
            for i, issue in enumerate(severity_issues, 1):
                # Create issue card
                title = issue.get("title", "Untitled Issue")
                category = issue.get("category", "misc").capitalize()
                file = issue.get("file", "unknown")
                line = issue.get("line", 0)
                confidence = issue.get("confidence", 0.5)
                
                # Header
                header = f"[bold]{title}[/bold]"
                if file != "unknown":
                    header += f" [dim]in {file}"
                    if line > 0:
                        header += f":{line}"
                    header += "[/dim]"
                
                console.print(f"\n{i}. {header}")
                console.print(f"   [dim]Category: {category} | Confidence: {confidence:.0%}[/dim]")
                
                # Description
                desc = issue.get("description", "")
                if desc:
                    console.print(f"   [white]{desc}[/white]")
                
                # Code snippet
                snippet = issue.get("code_snippet", "")
                if snippet:
                    console.print("   [dim]Code:[/dim]")
                    # Use rich syntax highlighting if we can detect language
                    try:
                        ext = Path(file).suffix.lstrip('.')
                        syntax = Syntax(snippet, ext or "text", theme="monokai", padding=(0, 4))
                        console.print(syntax)
                    except Exception:
                        console.print(f"   [cyan]{snippet}[/cyan]")
                
                # Recommendation
                recommendation = issue.get("recommendation", "")
                if recommendation:
                    console.print(f"   [green]✅ Recommendation:[/green] [white]{recommendation}[/white]")
                
                console.print(f"   [dim]{'─' * 40}[/dim]")
        
        # Export if requested
        if args.export:
            export_path = Path(args.export)
            if export_path.suffix.lower() == ".sarif":
                export_data = issues_to_sarif(issues)
            else:
                export_data = {
                    "project": project_name,
                    "audit_mode": args.mode,
                    "issues": issues,
                    "summary": summary if args.mode == "project" else None,
                }

            with open(export_path, "w", encoding="utf-8") as f:
                json.dump(export_data, f, indent=2)

            console.print(f"\n[green]✓ Issues exported to: {export_path}[/green]")
        
    except LLMConnectionError as e:
        console.print(f"\n[red]Ollama connection error: {e}[/red]")
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]Audit interrupted by user.[/yellow]")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Error during audit: {e}[/red]")
        logger.exception("Audit failed")
        sys.exit(1)


def stats_command(args):
    """Handle stats command."""
    print_banner()
    
    project_name = args.project_name or "default_project"
    
    try:
        vector_store = get_vector_store(project_name)
        stats = vector_store.get_collection_stats()
        
        if stats.get('total_chunks', 0) == 0:
            console.print("[yellow]Project not indexed. Please run 'codesage index' first.[/yellow]")
            return
        
        console.print(f"[bold]Project Statistics:[/bold] {project_name}\n")
        
        table = Table(title="Vector Database Statistics")
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="white")
        
        table.add_row("Total Code Chunks", str(stats.get("total_chunks", 0)))
        table.add_row("Unique Files", str(stats.get("unique_files", 0)))
        table.add_row("Collection Name", stats.get("collection_name", "unknown"))
        table.add_row("Storage Path", stats.get("persist_directory", "unknown"))
        
        console.print(table)
        
        # Show sample of indexed files
        console.print("\n[bold]Sample of Indexed Files:[/bold]")
        sample_docs = vector_store.search_by_metadata({}, limit=10)
        
        for doc in sample_docs:
            source = doc.metadata.get('source', 'unknown')
            ext = doc.metadata.get('file_extension', '')
            console.print(f"  [dim]•[/dim] {source} [cyan]{ext}[/cyan]")
        
    except Exception as e:
        console.print(f"[red]Error getting statistics: {e}[/red]")
        logger.exception("Stats command failed")
        sys.exit(1)


def clear_command(args):
    """Handle clear command."""
    print_banner()
    
    project_name = args.project_name or "default_project"
    
    if not args.yes:
        console.print(f"[yellow]Warning: This will delete ALL indexed data for project '{project_name}'[/yellow]")
        confirm = input("Type 'yes' to confirm: ")
        if confirm.lower() != 'yes':
            console.print("[yellow]Clear cancelled.[/yellow]")
            return
    
    try:
        vector_store = get_vector_store(project_name)
        success = vector_store.clear_index()
        
        if success:
            console.print(f"[green]✓ Cleared index for project: {project_name}[/green]")
        else:
            console.print(f"[red]Failed to clear index.[/red]")
            
    except Exception as e:
        console.print(f"[red]Error clearing index: {e}[/red]")
        logger.exception("Clear command failed")
        sys.exit(1)


def serve_command(args):
    """Handle serve command to start web UI/API server."""
    print_banner()
    
    if not settings.ui_enabled:
        console.print("[yellow]Web UI is disabled in configuration.[/yellow]")
        return
    
    console.print(f"[bold]Starting CodeSage Web UI on http://{settings.api_host}:{settings.api_port}[/bold]")
    console.print("[dim]Press Ctrl+C to stop the server.[/dim]\n")
    
    try:
        from codesage.web.app import start_server
        start_server(host=settings.api_host, port=settings.api_port)
    except ImportError as e:
        console.print(f"[red]Error starting web server: {e}[/red]")
        console.print("[yellow]Make sure FastAPI and uvicorn are installed.[/yellow]")
        console.print("[dim]Install with: pip install fastapi uvicorn[/dim]")


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description="CodeSage: Privacy-First AI Semantic Code Auditor",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  codesage index ./my_project --project-name myapp
  codesage audit project --project-name myapp
  codesage audit query "function authenticate(user, password)" --category security
  codesage audit file ./my_project/src/auth.py
  codesage stats --project-name myapp
        """
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Command to execute")
    
    # Index command
    index_parser = subparsers.add_parser("index", help="Index a codebase")
    index_parser.add_argument("path", help="Path to project directory")
    index_parser.add_argument("--project-name", help="Name for this project (default: directory name)")
    index_parser.add_argument("--clear", action="store_true", help="Clear existing index first")
    index_parser.set_defaults(func=index_command)
    
    # Audit command
    audit_parser = subparsers.add_parser("audit", help="Audit code")
    audit_subparsers = audit_parser.add_subparsers(dest="mode", help="Audit mode")
    
    # Audit: query
    query_parser = audit_subparsers.add_parser("query", help="Audit a code query")
    query_parser.add_argument("query", help="Code snippet or natural language query")
    query_parser.add_argument("--category", choices=["security", "performance", "maintainability", "best_practices", "architecture"], help="Specific audit category")
    query_parser.add_argument("--project-name", help="Project name (default: default_project)")
    query_parser.add_argument("--export", help="Export results to JSON file")
    
    # Audit: file
    file_parser = audit_subparsers.add_parser("file", help="Audit a specific file")
    file_parser.add_argument("file", help="Path to file")
    file_parser.add_argument("--project-name", help="Project name (default: default_project)")
    file_parser.add_argument("--export", help="Export results to JSON file")
    
    # Audit: project
    project_parser = audit_subparsers.add_parser("project", help="Audit entire project")
    project_parser.add_argument("--project-name", help="Project name (default: default_project)")
    project_parser.add_argument("--sample", type=int, default=20, help="Number of files to sample (default: 20)")
    project_parser.add_argument("--export", help="Export results to JSON file")
    
    audit_parser.set_defaults(func=audit_command)
    
    # Stats command
    stats_parser = subparsers.add_parser("stats", help="Show indexing statistics")
    stats_parser.add_argument("--project-name", help="Project name (default: default_project)")
    stats_parser.set_defaults(func=stats_command)
    
    # Clear command
    clear_parser = subparsers.add_parser("clear", help="Clear indexed data")
    clear_parser.add_argument("--project-name", help="Project name (default: default_project)")
    clear_parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    clear_parser.set_defaults(func=clear_command)
    
    # Serve command
    serve_parser = subparsers.add_parser("serve", help="Start web UI/API server")
    serve_parser.set_defaults(func=serve_command)
    
    # Parse arguments
    args = parser.parse_args()
    
    if args.command is None:
        parser.print_help()
        sys.exit(1)
    
    # Execute command
    if not hasattr(args, "func"):
        parser.print_help()
        sys.exit(1)
    args.func(args)


if __name__ == "__main__":
    main()