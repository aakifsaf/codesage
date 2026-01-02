"""
Handles loading code files, splitting them into chunks, and creating embeddings.
"""
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional
import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings

from .config import settings

logger = logging.getLogger(__name__)


class CodeDocumentProcessor:
    """
    Processes code files for the vector database.
    Handles loading, splitting, and generating metadata.
    """
    
    def __init__(self):
        # Initialize the embedding model
        self.embeddings = HuggingFaceEmbeddings(
            model_name=settings.embedding_model,
            model_kwargs={'device': 'cpu'},  # Use 'cuda' if you have GPU
            encode_kwargs={'normalize_embeddings': True}
        )
        
        # Create a text splitter optimized for code
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,  # Smaller chunks for code context
            chunk_overlap=200,
            separators=["\n\n", "\n", " ", ""],  # Split on natural code boundaries
            length_function=len,
        )
    
    def load_codebase(self, project_path: Path) -> List[Document]:
        """
        Recursively load all code files from a project directory.
        Returns a list of LangChain Documents with metadata.
        """
        documents = []
        project_path = project_path.resolve()
        
        # Convert ignore_dirs to Path objects for easier comparison
        ignore_paths = [project_path / dir_pattern for dir_pattern in settings.ignore_dirs]
        
        for file_path in project_path.rglob("*"):
            # Skip directories
            if not file_path.is_file():
                continue
            
            # Check if file is in ignored directory
            if any(ignore_path in file_path.parents for ignore_path in ignore_paths):
                continue
            
            # Check file extension
            if file_path.suffix.lower() not in settings.code_extensions:
                continue
            
            try:
                # Load file content
                loader = TextLoader(str(file_path), encoding='utf-8', autodetect_encoding=True)
                file_docs = loader.load()
                
                # Add metadata to each document
                for doc in file_docs:
                    # Calculate file hash for change detection
                    file_hash = self._calculate_file_hash(file_path)
                    
                    # Store relative path for display
                    rel_path = file_path.relative_to(project_path)
                    
                    # Enhanced metadata
                    doc.metadata.update({
                        "source": str(rel_path),
                        "absolute_path": str(file_path),
                        "file_hash": file_hash,
                        "file_extension": file_path.suffix.lower(),
                        "file_size": file_path.stat().st_size,
                        "last_modified": file_path.stat().st_mtime,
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
        """Get the embeddings model instance."""
        return self.embeddings


# Singleton instance
processor = CodeDocumentProcessor()