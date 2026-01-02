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
        self.project_name = project_name or "default_project"
        
        # Create a unique collection name based on project name
        self.collection_name = f"codesage_{self._sanitize_name(self.project_name)}"
        
        # Initialize ChromaDB client with persistence
        self.persist_dir = settings.chroma_persist_dir / self.project_name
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
        Index an entire project directory.
        
        Args:
            project_path: Path to the project root
            clear_existing: Whether to clear existing index first
            
        Returns:
            Dictionary with indexing statistics
        """
        project_path = project_path.resolve()
        
        if not project_path.exists():
            raise ValueError(f"Project path does not exist: {project_path}")
        
        # Clear existing index if requested
        if clear_existing:
            self.clear_index()
        
        # Load and split documents
        logger.info(f"Loading codebase from: {project_path}")
        documents = processor.load_codebase(project_path)
        
        if not documents:
            logger.warning("No documents found to index")
            return {"indexed_chunks": 0, "total_files": 0}
        
        logger.info(f"Splitting {len(documents)} documents into chunks...")
        split_docs = processor.split_documents(documents)
        
        if not split_docs:
            logger.warning("No document chunks created")
            return {"indexed_chunks": 0, "total_files": len(documents)}
        
        # Add to vector store using LangChain's add_documents
        logger.info(f"Adding {len(split_docs)} chunks to vector database...")
        
        # Add documents in batches to avoid memory issues
        batch_size = 100
        total_added = 0
        
        for i in range(0, len(split_docs), batch_size):
            batch = split_docs[i:i + batch_size]
            
            # Add metadata for tracking
            for doc in batch:
                if 'original_content' not in doc.metadata:
                    doc.metadata['original_content'] = doc.page_content
            
            # Add batch to vectorstore
            self.vectorstore.add_documents(batch)
            total_added += len(batch)
            
            if i % 500 == 0:
                logger.info(f"Indexed {min(i + batch_size, len(split_docs))} / {len(split_docs)} chunks")
        
        logger.info(f"Indexing complete. Total chunks: {total_added}")
        
        return {
            "indexed_chunks": total_added,
            "total_files": len(documents),
            "project_path": str(project_path),
            "collection_name": self.collection_name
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
        Search documents by metadata filters.
        
        Args:
            metadata_filter: Dictionary of metadata conditions
            limit: Maximum number of results
            
        Returns:
            List of matching Document objects
        """
        try:
            # Use similarity search with filter
            results = self.vectorstore.similarity_search(
                query="",  # Empty query to get all filtered documents
                k=limit,
                filter=metadata_filter
            )
            return results
        except Exception as e:
            logger.error(f"Error in metadata search: {e}")
            # Fallback: get all and filter manually
            try:
                all_docs = self.vectorstore.get()
                filtered = []
                for i, metadata in enumerate(all_docs['metadatas']):
                    if all(metadata.get(k) == v for k, v in metadata_filter.items()):
                        doc = Document(
                            page_content=all_docs['documents'][i],
                            metadata=metadata
                        )
                        filtered.append(doc)
                return filtered[:limit]
            except:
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
        Clear all documents from the current collection.
        """
        try:
            # Delete the entire collection by deleting the persist directory
            import shutil
            if self.persist_dir.exists():
                shutil.rmtree(self.persist_dir)
                logger.info(f"Deleted persist directory: {self.persist_dir}")
            
            # Recreate the vectorstore
            self.persist_dir.mkdir(parents=True, exist_ok=True)
            self.vectorstore = Chroma(
                collection_name=self.collection_name,
                embedding_function=self.embeddings,
                persist_directory=str(self.persist_dir)
            )
            
            # Reinitialize client and collection references
            self.client = self.vectorstore._client
            self.collection = self.vectorstore._collection
            
            logger.info(f"Cleared collection: {self.collection_name}")
            return True
        except Exception as e:
            logger.error(f"Error clearing index: {e}")
            return False
    
    def _sanitize_name(self, name: str) -> str:
        """
        Sanitize project name for use as collection name.
        """
        # Replace non-alphanumeric characters with underscores
        import re
        sanitized = re.sub(r'[^a-zA-Z0-9_]', '_', name)
        # Ensure it starts with letter and is not too long
        sanitized = re.sub(r'^[^a-zA-Z]*', '', sanitized)
        return sanitized[:50]  # ChromaDB has length limits
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        # Cleanup if needed
        pass


# Factory function for easy access
def get_vector_store(project_name: Optional[str] = None) -> CodeVectorStore:
    """Get or create a vector store instance for a project."""
    return CodeVectorStore(project_name)