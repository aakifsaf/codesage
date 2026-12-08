"""
Handles loading code files, splitting them into chunks, and creating embeddings.
"""
import logging
import os
from pathlib import Path
from typing import List, Optional
import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document

from .config import settings

logger = logging.getLogger(__name__)


class CodeDocumentProcessor:
    """
    Processes code files for the vector database.
    Handles loading, splitting, and generating metadata.
    """

    def __init__(self):
        # Lazy-loaded so importing codesage / running `--help` stays fast
        self._embeddings = None

        # Create a text splitter optimized for code
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=200,
            separators=["\n\n", "\n", " ", ""],
            length_function=len,
        )

    def load_codebase(self, project_path: Path) -> List[Document]:
        """
        Recursively load all code files from a project directory, pruning ignored dirs.
        """
        documents = []
        project_path = project_path.resolve()
        ignore_set = set(settings.ignore_dirs)
        allowed_exts = set(ext.lower() for ext in settings.code_extensions)

        for root, dirs, files in os.walk(project_path):
            # Prune ignored directories in-place so os.walk does not descend into them
            dirs[:] = [d for d in dirs if d not in ignore_set]

            root_path = Path(root)
            for filename in files:
                file_path = root_path / filename
                if file_path.suffix.lower() not in allowed_exts:
                    continue

                try:
                    loader = TextLoader(str(file_path), encoding='utf-8', autodetect_encoding=True)
                    file_docs = loader.load()
                    file_hash = self._calculate_file_hash(file_path)
                    rel_path = file_path.relative_to(project_path)
                    stat = file_path.stat()

                    for doc in file_docs:
                        doc.metadata.update({
                            "source": str(rel_path),
                            "absolute_path": str(file_path),
                            "file_hash": file_hash,
                            "file_extension": file_path.suffix.lower(),
                            "file_size": stat.st_size,
                            "last_modified": stat.st_mtime,
                        })

                    documents.extend(file_docs)
                    logger.info(f"Loaded: {rel_path}")
                except Exception as e:
                    logger.error(f"Error loading {file_path}: {e}")
                    continue

        logger.info(f"Total files loaded: {len(documents)}")
        return documents
    
    def split_documents(self, documents: List[Document]) -> List[Document]:
        """
        Split documents into smaller chunks for embedding.
        """
        if not documents:
            return []
        
        split_docs = self.text_splitter.split_documents(documents)
        logger.info(f"Split {len(documents)} documents into {len(split_docs)} chunks")
        return split_docs
    
    def _calculate_file_hash(self, file_path: Path) -> str:
        """Calculate SHA-256 hash of file content for change detection."""
        hasher = hashlib.sha256()
        try:
            with open(file_path, 'rb') as f:
                buf = f.read(65536)  # Read in 64kb chunks
                while len(buf) > 0:
                    hasher.update(buf)
                    buf = f.read(65536)
            return hasher.hexdigest()
        except Exception as e:
            logger.error(f"Error calculating hash for {file_path}: {e}")
            return ""
    
    def get_embeddings_model(self):
        """Lazily initialize and return the embeddings model instance."""
        if self._embeddings is None:
            from langchain_huggingface import HuggingFaceEmbeddings
            self._embeddings = HuggingFaceEmbeddings(
                model_name=settings.embedding_model,
                model_kwargs={'device': 'cpu'},
                encode_kwargs={'normalize_embeddings': True}
            )
        return self._embeddings


# Singleton instance
processor = CodeDocumentProcessor()