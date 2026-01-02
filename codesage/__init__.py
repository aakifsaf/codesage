"""
CodeSage: A privacy-first, AI-powered semantic code auditor.
"""
__version__ = "0.1.0"
__author__ = "Aakif"

from .config import settings
from .document_processor import processor
from .vector_store import get_vector_store
from .auditor import get_auditor

__all__ = [
    "settings",
    "processor", 
    "get_vector_store",
    "get_auditor",
]