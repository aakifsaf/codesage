"""
Core configuration for CodeSage.
Uses Pydantic Settings for robust environment variable and config file management.
"""
import os
from pathlib import Path
from typing import Optional, List
from pydantic_settings import BaseSettings
from pydantic import Field, validator


class Settings(BaseSettings):
    """
    Application settings. Can be loaded from environment variables, a .env file, or defaults.
    Example: To override the LLM model, set `CODESAGE_LLM_MODEL="llama3.1:8b"` in your .env file.
    """
    
    # --- Paths ---
    project_root: Path = Path.cwd()
    data_dir: Path = Field(default_factory=lambda: Path.cwd() / ".codesage_data")
    
    # --- LLM (via Ollama) ---
    llm_model: str = "llama3.2:3b"  # Default model. Must be pulled via `ollama pull llama3.1:8b`
    llm_base_url: str = "http://localhost:11434"  # Default Ollama URL
    llm_temperature: float = 0.1  # Low temperature for more deterministic, factual output
    
    # --- Embeddings ---
    embedding_model: str = "all-MiniLM-L6-v2"  # Local sentence-transformers model
    
    # --- ChromaDB ---
    chroma_persist_dir: Optional[Path] = None  # Will be set relative to data_dir
    
    # --- Project Analysis ---
    # File extensions to include in code indexing
    code_extensions: List[str] = [
        ".py", ".js", ".ts", ".java", ".cpp", ".c", ".h", ".hpp",
        ".go", ".rs", ".php", ".rb", ".cs", ".swift", ".kt", ".scala",
        ".sql", ".html", ".css", ".json", ".yml", ".yaml", ".toml", ".md"
    ]
    
    # Directories to always ignore (supports glob patterns)
    ignore_dirs: List[str] = [
        ".git", "__pycache__", "node_modules", "venv", ".venv", "env",
        "dist", "build", "target", ".idea", ".vscode", ".codesage_data"
    ]
    
    # --- UI/API ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    ui_enabled: bool = True  # Whether to serve the web UI (FastAPI)
    
    class Config:
        env_prefix = "CODESAGE_"  # Environment variables must start with CODESAGE_
        case_sensitive = False
    
    @validator("chroma_persist_dir", always=True)
    def set_chroma_persist_dir(cls, v, values):
        """If not set, default to <data_dir>/chroma_db."""
        if v is None:
            return values["data_dir"] / "chroma_db"
        return v
    
    @validator("data_dir")
    def create_data_dir(cls, v):
        """Ensure the data directory exists."""
        v.mkdir(parents=True, exist_ok=True)
        return v


# Global settings instance
settings = Settings()