"""
Core configuration for CodeSage.
Uses Pydantic Settings for robust environment variable and config file management.
"""
from pathlib import Path
from typing import Any, List, Optional
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application settings. Loaded from environment variables, a .env file, or defaults.
    Example: `CODESAGE_LLM_MODEL="qwen2.5-coder:7b"`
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
    chroma_persist_dir: Optional[Path] = None
    reports_dir: Optional[Path] = None

    # --- LLM (via Ollama) ---
    llm_model: str = "llama3.2:3b"
    llm_base_url: str = "http://localhost:11434"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_num_ctx: int = Field(default=2048, ge=512, le=32768)
    llm_num_predict: int = Field(default=512, ge=64, le=4096)
    llm_timeout_seconds: int = Field(default=120, ge=5, le=600)
    audit_max_workers: int = Field(default=3, ge=1, le=16)

    # --- Embeddings & Chunking ---
    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_device: str = "auto"  # auto | cpu | cuda | mps
    chunk_size: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap: int = Field(default=200, ge=0, le=2000)
    max_file_size_bytes: int = Field(default=2 * 1024 * 1024, ge=1024)

    # --- Logging ---
    log_level: str = "INFO"

    # --- Project Analysis ---
    code_extensions: List[str] = [
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".cpp", ".c", ".h", ".hpp",
        ".go", ".rs", ".php", ".rb", ".cs", ".swift", ".kt", ".scala",
        ".sql", ".html", ".css", ".json", ".yml", ".yaml", ".toml", ".md",
    ]

    ignore_dirs: List[str] = [
        ".git", "__pycache__", "node_modules", "venv", ".venv", "env",
        "dist", "build", "target", ".idea", ".vscode", ".codesage_data",
    ]

    # --- UI/API ---
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    ui_enabled: bool = True

    @field_validator("code_extensions", "ignore_dirs", mode="before")
    @classmethod
    def _parse_csv_list(cls, value: Any) -> Any:
        """Allow comma-separated env strings in addition to JSON lists."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped.startswith("["):
                return [item.strip() for item in stripped.split(",") if item.strip()]
        return value

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = value.upper()
        if upper not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}")
        return upper

    @model_validator(mode="after")
    def finalize_paths(self) -> "Settings":
        """Resolve default subdirectories without creating folders at import time."""
        if self.chroma_persist_dir is None:
            self.chroma_persist_dir = self.data_dir / "chroma_db"
        if self.reports_dir is None:
            self.reports_dir = self.data_dir / "reports"
        return self

    def ensure_dirs(self) -> None:
        """Create configured data directories on demand."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.chroma_persist_dir:
            self.chroma_persist_dir.mkdir(parents=True, exist_ok=True)
        if self.reports_dir:
            self.reports_dir.mkdir(parents=True, exist_ok=True)


# Global settings instance
settings = Settings()
