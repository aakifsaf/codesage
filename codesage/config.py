"""
Core configuration for CodeSage.
Uses Pydantic Settings for robust environment variable and config file management.
"""
from pathlib import Path
from typing import Optional, List
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, model_validator


class Settings(BaseSettings):
    """
    Application settings. Can be loaded from environment variables, a .env file, or defaults.
    Example: To override the LLM model, set `CODESAGE_LLM_MODEL="llama3.1:8b"` in your .env file.
    """

    model_config = SettingsConfigDict(
        env_prefix="CODESAGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Paths ---
    data_dir: Path = Field(default_factory=lambda: Path.cwd() / ".codesage_data")

    # --- LLM (via Ollama) ---
    llm_model: str = "llama3.2:3b"  # Default model. Must be pulled via `ollama pull llama3.2:3b`
    llm_base_url: str = "http://localhost:11434"  # Default Ollama URL
    llm_temperature: float = 0.0  # Low temperature for more deterministic, factual output

    # --- Embeddings ---
    embedding_model: str = "all-MiniLM-L6-v2"  # Local sentence-transformers model

    # --- ChromaDB ---
    chroma_persist_dir: Optional[Path] = None  # Will be set relative to data_dir

    # --- Project Analysis ---
    code_extensions: List[str] = [
        ".py", ".js", ".ts", ".java", ".cpp", ".c", ".h", ".hpp",
        ".go", ".rs", ".php", ".rb", ".cs", ".swift", ".kt", ".scala",
        ".sql", ".html", ".css", ".json", ".yml", ".yaml", ".toml", ".md"
    ]

    ignore_dirs: List[str] = [
        ".git", "__pycache__", "node_modules", "venv", ".venv", "env",
        "dist", "build", "target", ".idea", ".vscode", ".codesage_data"
    ]

    # --- UI/API ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    ui_enabled: bool = True  # Whether to serve the web UI (FastAPI)

    @model_validator(mode="after")
    def finalize_paths(self) -> "Settings":
        """Ensure data_dir exists and default chroma_persist_dir under data_dir."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.chroma_persist_dir is None:
            self.chroma_persist_dir = self.data_dir / "chroma_db"
        return self


# Global settings instance
settings = Settings()