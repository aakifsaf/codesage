"""
CodeSage: A privacy-first, AI-powered semantic code auditor.
"""
__version__ = "0.2.0"
__author__ = "Aakif"

__all__ = [
    "settings",
    "processor",
    "get_vector_store",
    "get_auditor",
]


def __getattr__(name: str):
    """Lazily expose package-level symbols so CLI startup stays fast."""
    if name == "settings":
        from .config import settings
        return settings
    if name == "processor":
        from .document_processor import processor
        return processor
    if name == "get_vector_store":
        from .vector_store import get_vector_store
        return get_vector_store
    if name == "get_auditor":
        from .auditor import get_auditor
        return get_auditor
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
