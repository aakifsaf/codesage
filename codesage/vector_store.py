"""
Manages the ChromaDB vector database for code embeddings.
Handles creation, persistence, and retrieval of code chunks.
"""
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
import hashlib

import chromadb
from chromadb.config import Settings as ChromaSettings
from langchain_chroma import Chroma
from langchain_core.documents import Document

from .config import settings
from .document_processor import processor

logger = logging.getLogger(__name__)


class CodeVectorStore:
    """
    Manages the vector database for code embeddings.
    """
    
    def __init__(self, project_name: Optional[str] = None):
        """
        Initialize the vector store for a specific project.
        
        Args:
            project_name: Name of the project. If None, uses a default.
        """
        self.project_name = self._sanitize_name(project_name or "default_project")

        # Create a unique collection name based on project name
        self.collection_name = f"codesage_{self.project_name}"

        # Initialize ChromaDB client with persistence (safely confined under chroma_persist_dir)
        base_dir = settings.chroma_persist_dir.resolve()
        self.persist_dir = (base_dir / self.project_name).resolve()
        if not self.persist_dir.is_relative_to(base_dir):
            raise ValueError(f"Invalid project name: {project_name}")
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        
        logger.info(f"Initializing ChromaDB at: {self.persist_dir}")
        
        # Initialize embeddings
        self.embeddings = processor.get_embeddings_model()
        
        # Initialize LangChain Chroma wrapper with persistence
        self.vectorstore = Chroma(
            collection_name=self.collection_name,
            embedding_function=self.embeddings,
            persist_directory=str(self.persist_dir)
        )
        
        # Get the underlying ChromaDB client and collection
        self.client = self.vectorstore._client
        self.collection = self.vectorstore._collection
    
    def index_project(self, project_path: Path, clear_existing: bool = False) -> Dict[str, Any]:
        """
        Index a project directory incrementally using SHA-256 file hashes.
        Unchanged files are skipped; modified or deleted files have old chunks replaced.
        """
        project_path = project_path.resolve()

        if not project_path.exists():
            raise ValueError(f"Project path does not exist: {project_path}")

        if clear_existing:
            self.clear_index()

        logger.info(f"Loading codebase from: {project_path}")
        documents = processor.load_codebase(project_path)

        if not documents:
            logger.warning("No documents found to index")
            return {"indexed_chunks": 0, "total_files": 0, "skipped_files": 0}

        # Map existing indexed sources -> {ids, file_hash} for incremental updates
        existing_by_source: Dict[str, Dict[str, Any]] = {}
        if not clear_existing:
            try:
                existing = self.vectorstore.get(include=["metadatas"])
                existing_ids = existing.get("ids") or []
                existing_metas = existing.get("metadatas") or []
                for idx, doc_id in enumerate(existing_ids):
                    meta = existing_metas[idx] if idx < len(existing_metas) and existing_metas[idx] else {}
                    src = meta.get("source")
                    if src:
                        entry = existing_by_source.setdefault(src, {"ids": [], "file_hash": meta.get("file_hash")})
                        entry["ids"].append(doc_id)
            except Exception as e:
                logger.debug(f"Could not inspect existing index for incremental diff: {e}")

        docs_to_index: List[Document] = []
        ids_to_delete: List[str] = []
        seen_sources = set()
        skipped_files = 0

        for doc in documents:
            src = doc.metadata.get("source")
            file_hash = doc.metadata.get("file_hash")
            if src:
                seen_sources.add(src)
                prev = existing_by_source.get(src)
                if prev and file_hash and prev.get("file_hash") == file_hash:
                    skipped_files += 1
                    continue
                if prev:
                    ids_to_delete.extend(prev["ids"])
            docs_to_index.append(doc)

        # Remove chunks belonging to files deleted from disk
        for src, prev in existing_by_source.items():
            if src not in seen_sources:
                ids_to_delete.extend(prev["ids"])

        if ids_to_delete:
            self.vectorstore.delete(ids=ids_to_delete)
            logger.info(f"Removed {len(ids_to_delete)} stale chunks for modified/deleted files")

        if not docs_to_index:
            logger.info(f"All {skipped_files} files unchanged; nothing to re-embed.")
            return {
                "indexed_chunks": 0,
                "total_files": len(documents),
                "skipped_files": skipped_files,
                "project_path": str(project_path),
                "collection_name": self.collection_name,
            }

        logger.info(f"Splitting {len(docs_to_index)} changed/new documents into chunks...")
        split_docs = processor.split_documents(docs_to_index)

        if not split_docs:
            logger.warning("No document chunks created")
            return {"indexed_chunks": 0, "total_files": len(documents), "skipped_files": skipped_files}

        batch_size = 100
        total_added = 0
        for i in range(0, len(split_docs), batch_size):
            batch = split_docs[i:i + batch_size]
            self.vectorstore.add_documents(batch)
            total_added += len(batch)

        logger.info(f"Indexing complete. Added chunks: {total_added}, skipped unchanged files: {skipped_files}")

        return {
            "indexed_chunks": total_added,
            "total_files": len(documents),
            "skipped_files": skipped_files,
            "project_path": str(project_path),
            "collection_name": self.collection_name,
        }
    
    def search_similar_code(self, query: str, k: int = 5, **kwargs) -> List[Document]:
        """
        Search for code similar to the query.
        
        Args:
            query: Natural language query or code snippet
            k: Number of results to return
            
        Returns:
            List of relevant Document objects
        """
        # Use the LangChain vector store for similarity search
        results = self.vectorstore.similarity_search(query, k=k, **kwargs)
        return results
    
    def search_by_metadata(self, metadata_filter: Dict[str, Any], limit: int = 10) -> List[Document]:
        """
        Search documents by metadata filters without computing an embedding.
        """
        try:
            where = metadata_filter if metadata_filter else None
            raw = self.vectorstore.get(where=where, limit=limit)
            ids = raw.get("ids") or []
            docs = raw.get("documents") or []
            metadatas = raw.get("metadatas") or []
            results = []
            for i in range(len(ids)):
                content = docs[i] if i < len(docs) and docs[i] is not None else ""
                meta = metadatas[i] if i < len(metadatas) and metadatas[i] is not None else {}
                results.append(Document(page_content=content, metadata=meta))
            return results
        except Exception as e:
            logger.error(f"Error in metadata search: {e}")
            return []
    
    def get_collection_stats(self) -> Dict[str, Any]:
        """
        Get statistics about the current collection.
        """
        try:
            # Get collection info through the vectorstore
            collection_info = self.vectorstore.get()
            count = len(collection_info['ids']) if collection_info['ids'] else 0
            
            # Get unique file sources
            unique_files = set()
            if collection_info['metadatas']:
                for meta in collection_info['metadatas']:
                    if meta and 'source' in meta:
                        unique_files.add(meta['source'])
            
            return {
                "total_chunks": count,
                "unique_files": len(unique_files),
                "collection_name": self.collection_name,
                "persist_directory": str(self.persist_dir)
            }
        except Exception as e:
            logger.error(f"Error getting collection stats: {e}")
            return {}
    
    def clear_index(self) -> bool:
        """
        Clear all documents from the current collection without deleting open SQLite handles.
        """
        try:
            try:
                self.client.delete_collection(self.collection_name)
            except Exception:
                pass

            self.persist_dir.mkdir(parents=True, exist_ok=True)
            self.vectorstore = Chroma(
                collection_name=self.collection_name,
                embedding_function=self.embeddings,
                persist_directory=str(self.persist_dir)
            )
            self.client = self.vectorstore._client
            self.collection = self.vectorstore._collection

            logger.info(f"Cleared collection: {self.collection_name}")
            return True
        except Exception as e:
            logger.error(f"Error clearing index: {e}")
            return False

    def _sanitize_name(self, name: str) -> str:
        """
        Sanitize project name for use as directory and ChromaDB collection name.
        """
        import re
        sanitized = re.sub(r'[^a-zA-Z0-9_-]', '_', name)
        sanitized = re.sub(r'^[^a-zA-Z0-9]+', '', sanitized)
        return (sanitized or "default_project")[:50]
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        # Cleanup if needed
        pass


# Factory function for easy access
def get_vector_store(project_name: Optional[str] = None) -> CodeVectorStore:
    """Get or create a vector store instance for a project."""
    return CodeVectorStore(project_name)