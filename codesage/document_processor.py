"""
Handles loading code files, AST/language-aware chunking, and creating embeddings.
"""
import ast
import hashlib
import logging
import os
import threading
from pathlib import Path
from typing import Dict, List, Optional

from langchain_core.documents import Document
from langchain_text_splitters import Language, RecursiveCharacterTextSplitter

from .config import settings

logger = logging.getLogger(__name__)

_EXTENSION_TO_LANGUAGE: Dict[str, Language] = {
    ".py": Language.PYTHON,
    ".js": Language.JS,
    ".jsx": Language.JS,
    ".ts": Language.TS,
    ".tsx": Language.TS,
    ".java": Language.JAVA,
    ".go": Language.GO,
    ".rs": Language.RUST,
    ".cpp": Language.CPP,
    ".hpp": Language.CPP,
    ".c": Language.C,
    ".h": Language.C,
    ".cs": Language.CSHARP,
    ".php": Language.PHP,
    ".rb": Language.RUBY,
    ".swift": Language.SWIFT,
    ".kt": Language.KOTLIN,
    ".scala": Language.SCALA,
    ".html": Language.HTML,
    ".md": Language.MARKDOWN,
}


class CodeDocumentProcessor:
    """
    Processes code files for the vector database.
    Handles size-bounded loading, AST/language-aware splitting, and thread-safe embeddings.
    """

    def __init__(self):
        # Lazy-loaded so importing codesage / running `--help` stays fast
        self._embeddings = None
        self._embeddings_lock = threading.Lock()
        self._splitters: Dict[Optional[Language], RecursiveCharacterTextSplitter] = {}

    def _get_splitter(self, language: Optional[Language]) -> RecursiveCharacterTextSplitter:
        """Return a cached language-aware splitter (or generic fallback)."""
        if language not in self._splitters:
            if language is not None:
                self._splitters[language] = RecursiveCharacterTextSplitter.from_language(
                    language=language,
                    chunk_size=settings.chunk_size,
                    chunk_overlap=settings.chunk_overlap,
                )
            else:
                self._splitters[None] = RecursiveCharacterTextSplitter(
                    chunk_size=settings.chunk_size,
                    chunk_overlap=settings.chunk_overlap,
                    separators=["\n\n", "\n", " ", ""],
                    length_function=len,
                )
        return self._splitters[language]

    def load_codebase(self, project_path: Path) -> List[Document]:
        """
        Recursively load code files from a project directory, pruning ignored dirs
        and skipping oversized files before reading/decoding.
        """
        documents: List[Document] = []
        project_path = project_path.resolve()
        ignore_set = set(settings.ignore_dirs)
        allowed_exts = {ext.lower() for ext in settings.code_extensions}

        for root, dirs, files in os.walk(project_path):
            dirs[:] = sorted(d for d in dirs if d not in ignore_set)

            root_path = Path(root)
            for filename in sorted(files):
                file_path = root_path / filename
                ext = file_path.suffix.lower()
                if ext not in allowed_exts:
                    continue

                try:
                    stat = file_path.stat()
                    if stat.st_size > settings.max_file_size_bytes:
                        logger.warning(
                            "Skipping oversized file %s (%d bytes)",
                            file_path,
                            stat.st_size,
                        )
                        continue
                    if stat.st_size == 0:
                        continue

                    raw_bytes = file_path.read_bytes()
                    file_hash = hashlib.sha256(raw_bytes).hexdigest()
                    content = raw_bytes.decode("utf-8", errors="replace")
                    rel_path = file_path.relative_to(project_path).as_posix()

                    documents.append(
                        Document(
                            page_content=content,
                            metadata={
                                "source": rel_path,
                                "absolute_path": str(file_path),
                                "file_hash": file_hash,
                                "file_extension": ext,
                                "file_size": stat.st_size,
                                "last_modified": stat.st_mtime,
                            },
                        )
                    )
                    logger.debug("Loaded: %s", rel_path)
                except Exception as e:
                    logger.error("Error loading %s: %s", file_path, e)
                    continue

        logger.info("Total files loaded: %d", len(documents))
        return documents

    def split_documents(self, documents: List[Document]) -> List[Document]:
        """
        Split documents into AST/language-aware chunks with line-range and symbol metadata.
        """
        if not documents:
            return []

        chunks: List[Document] = []
        for doc in documents:
            ext = (doc.metadata.get("file_extension") or "").lower()
            if ext == ".py":
                chunks.extend(self._split_python_ast(doc))
            else:
                chunks.extend(self._split_with_language(doc, _EXTENSION_TO_LANGUAGE.get(ext)))

        logger.info("Split %d documents into %d chunks", len(documents), len(chunks))
        return chunks

    def _split_python_ast(self, doc: Document) -> List[Document]:
        """Extract top-level Python functions/classes via AST, preserving line numbers."""
        source_text = doc.page_content
        try:
            tree = ast.parse(source_text)
        except SyntaxError:
            return self._split_with_language(doc, Language.PYTHON)

        lines = source_text.splitlines(keepends=True)
        imports: List[str] = []
        symbol_nodes: List[ast.AST] = []

        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                seg = ast.get_source_segment(source_text, node)
                if seg:
                    imports.append(seg.strip())
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbol_nodes.append(node)

        if not symbol_nodes:
            return self._split_with_language(doc, Language.PYTHON)

        import_header = "; ".join(imports[:15])
        chunks: List[Document] = []
        covered_lines = set()

        for node in symbol_nodes:
            start_line = getattr(node, "lineno", 1)
            end_line = getattr(node, "end_lineno", start_line)
            symbol_name = getattr(node, "name", "unknown")
            for ln in range(start_line, end_line + 1):
                covered_lines.add(ln)

            snippet = "".join(lines[start_line - 1 : end_line])
            base_meta = {
                **doc.metadata,
                "symbol_name": symbol_name,
                "symbol_type": type(node).__name__,
                "start_line": start_line,
                "end_line": end_line,
                "imports": import_header,
            }

            if len(snippet) <= settings.chunk_size:
                chunks.append(Document(page_content=snippet, metadata=base_meta))
            else:
                sub_docs = self._get_splitter(Language.PYTHON).create_documents(
                    [snippet], metadatas=[base_meta]
                )
                chunks.extend(sub_docs)

        # Capture module-level code outside functions/classes (e.g. routes, globals)
        top_level_lines = [
            line for idx, line in enumerate(lines, start=1) if idx not in covered_lines
        ]
        top_level_text = "".join(top_level_lines).strip()
        if top_level_text:
            mod_meta = {
                **doc.metadata,
                "symbol_name": "<module>",
                "symbol_type": "Module",
                "start_line": 1,
                "end_line": len(lines),
                "imports": import_header,
            }
            chunks.extend(
                self._get_splitter(Language.PYTHON).create_documents(
                    [top_level_text], metadatas=[mod_meta]
                )
            )

        return chunks

    def _split_with_language(
        self, doc: Document, language: Optional[Language]
    ) -> List[Document]:
        """Split non-Python (or unparseable) files using language-aware separators."""
        splitter = self._get_splitter(language)
        sub_docs = splitter.split_documents([doc])
        full_text = doc.page_content
        search_from = 0

        for sub in sub_docs:
            idx = full_text.find(sub.page_content[:80], search_from)
            if idx == -1:
                idx = full_text.find(sub.page_content[:80])
            if idx != -1:
                start_line = full_text[:idx].count("\n") + 1
                end_line = start_line + sub.page_content.count("\n")
                search_from = idx + 1
            else:
                start_line = 1
                end_line = sub.page_content.count("\n") + 1
            sub.metadata.setdefault("symbol_name", "<block>")
            sub.metadata["start_line"] = start_line
            sub.metadata["end_line"] = end_line

        return sub_docs

    def _calculate_file_hash(self, file_path: Path) -> str:
        """Calculate SHA-256 hash of file content for change detection."""
        hasher = hashlib.sha256()
        try:
            with open(file_path, "rb") as f:
                while buf := f.read(65536):
                    hasher.update(buf)
            return hasher.hexdigest()
        except Exception as e:
            logger.error("Error calculating hash for %s: %s", file_path, e)
            return ""

    @staticmethod
    def _resolve_device() -> str:
        """Select configured compute device, or auto-detect CUDA/MPS/CPU."""
        configured = settings.embedding_device.lower()
        if configured != "auto":
            return configured
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
            if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                return "mps"
        except Exception:
            pass
        return "cpu"

    def get_embeddings_model(self):
        """Thread-safely lazily initialize and return the embeddings model."""
        if self._embeddings is None:
            with self._embeddings_lock:
                if self._embeddings is None:
                    from langchain_huggingface import HuggingFaceEmbeddings

                    device = self._resolve_device()
                    logger.info(
                        "Loading embedding model '%s' on device '%s'",
                        settings.embedding_model,
                        device,
                    )
                    self._embeddings = HuggingFaceEmbeddings(
                        model_name=settings.embedding_model,
                        model_kwargs={"device": device},
                        encode_kwargs={"normalize_embeddings": True},
                    )
        return self._embeddings


# Singleton instance
processor = CodeDocumentProcessor()
