"""
Manages the ChromaDB vector database and Hybrid (Dense + BM25 RRF) retrieval.
"""
from collections import Counter
import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from langchain_chroma import Chroma
from langchain_core.documents import Document

from .config import settings
from .document_processor import processor

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CAMEL_RE = re.compile(r"([a-z])([A-Z])")


def tokenize_code(text: str) -> List[str]:
    """Tokenize source code into lowercase identifiers (splitting snake_case & camelCase)."""
    tokens: List[str] = []
    for raw in _TOKEN_RE.findall(text):
        split_camel = _CAMEL_RE.sub(r"\1 \2", raw)
        for part in split_camel.replace("_", " ").split():
            lowered = part.lower()
            if len(lowered) > 1:
                tokens.append(lowered)
    return tokens


def compute_bm25_scores(
    query: str, documents: List[Document], k1: float = 1.5, b: float = 0.75
) -> List[float]:
    """Compute Okapi BM25 relevance scores for a query across candidate Documents."""
    if not documents:
        return []
    query_tokens = tokenize_code(query)
    if not query_tokens:
        return [0.0] * len(documents)

    tokenized_docs = [tokenize_code(doc.page_content) for doc in documents]
    doc_lens = [len(t) for t in tokenized_docs]
    avg_dl = sum(doc_lens) / max(len(doc_lens), 1)
    n_docs = len(documents)

    df: Counter[str] = Counter()
    tfs: List[Counter[str]] = []
    for toks in tokenized_docs:
        tf = Counter(toks)
        tfs.append(tf)
        for term in tf:
            df[term] += 1

    scores: List[float] = []
    for idx, tf in enumerate(tfs):
        dl = doc_lens[idx]
        score = 0.0
        for term in query_tokens:
            if term not in tf:
                continue
            n_q = df[term]
            idf = math.log((n_docs - n_q + 0.5) / (n_q + 0.5) + 1.0)
            freq = tf[term]
            denom = freq + k1 * (1.0 - b + b * (dl / max(avg_dl, 1e-6)))
            score += idf * ((freq * (k1 + 1.0)) / max(denom, 1e-6))
        scores.append(score)
    return scores


class CodeVectorStore:
    """Manages ChromaDB persistence, incremental indexing, and hybrid retrieval."""

    DELETE_BATCH_SIZE = 500

    def __init__(self, project_name: Optional[str] = None):
        settings.ensure_dirs()
        self.project_name = self._sanitize_name(project_name or "default_project")
        self.collection_name = f"codesage_{self.project_name}"

        base_dir = settings.chroma_persist_dir.resolve()
        self.persist_dir = (base_dir / self.project_name).resolve()
        if not self.persist_dir.is_relative_to(base_dir):
            raise ValueError(f"Invalid project name: {project_name}")
        self.persist_dir.mkdir(parents=True, exist_ok=True)

        logger.info("Initializing ChromaDB at: %s", self.persist_dir)
        self.embeddings = processor.get_embeddings_model()
        self.vectorstore = Chroma(
            collection_name=self.collection_name,
            embedding_function=self.embeddings,
            persist_directory=str(self.persist_dir),
        )

    def _batched_delete(self, ids: List[str]) -> None:
        """Delete document IDs in SQLite-safe batches."""
        for i in range(0, len(ids), self.DELETE_BATCH_SIZE):
            self.vectorstore.delete(ids=ids[i : i + self.DELETE_BATCH_SIZE])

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

        logger.info("Loading codebase from: %s", project_path)
        documents = processor.load_codebase(project_path)

        if not documents:
            logger.warning("No documents found to index")
            return {"indexed_chunks": 0, "total_files": 0, "skipped_files": 0}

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
                        entry = existing_by_source.setdefault(
                            src, {"ids": [], "file_hash": meta.get("file_hash")}
                        )
                        entry["ids"].append(doc_id)
            except Exception as e:
                logger.debug("Could not inspect existing index for incremental diff: %s", e)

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

        for src, prev in existing_by_source.items():
            if src not in seen_sources:
                ids_to_delete.extend(prev["ids"])

        if ids_to_delete:
            self._batched_delete(ids_to_delete)
            logger.info("Removed %d stale chunks for modified/deleted files", len(ids_to_delete))

        if not docs_to_index:
            logger.info("All %d files unchanged; nothing to re-embed.", skipped_files)
            return {
                "indexed_chunks": 0,
                "total_files": len(documents),
                "skipped_files": skipped_files,
                "project_path": str(project_path),
                "collection_name": self.collection_name,
            }

        split_docs = processor.split_documents(docs_to_index)
        if not split_docs:
            return {"indexed_chunks": 0, "total_files": len(documents), "skipped_files": skipped_files}

        batch_size = 100
        total_added = 0
        for i in range(0, len(split_docs), batch_size):
            batch = split_docs[i : i + batch_size]
            self.vectorstore.add_documents(batch)
            total_added += len(batch)

        logger.info(
            "Indexing complete. Added chunks: %d, skipped unchanged files: %d",
            total_added,
            skipped_files,
        )
        return {
            "indexed_chunks": total_added,
            "total_files": len(documents),
            "skipped_files": skipped_files,
            "project_path": str(project_path),
            "collection_name": self.collection_name,
        }

    def search_similar_code(self, query: str, k: int = 5, **kwargs) -> List[Document]:
        """Search for code similar to the query using dense vector similarity."""
        return self.vectorstore.similarity_search(query, k=k, **kwargs)

    def search_hybrid(
        self,
        query: str,
        k: int = 8,
        exclude_source: Optional[str] = None,
        rrf_k: int = 60,
    ) -> List[Tuple[Document, float]]:
        """
        Hybrid retrieval combining dense Chroma similarity and Okapi BM25 lexical
        ranking via Reciprocal Rank Fusion (RRF).
        """
        where = {"source": {"$ne": exclude_source}} if exclude_source else None
        fetch_k = max(k * 3, 15)

        try:
            dense_results = self.vectorstore.similarity_search_with_score(
                query, k=fetch_k, filter=where
            )
        except Exception:
            docs = self.vectorstore.similarity_search(query, k=fetch_k, filter=where)
            dense_results = [(doc, float(idx)) for idx, doc in enumerate(docs)]

        # Paginate full collection for BM25 lexical matching (critical for exact symbol/API names)
        lexical_pool = self._get_all_documents(where=where)
        if not dense_results and not lexical_pool:
            return []

        doc_map: Dict[str, Document] = {}
        dense_ranks: Dict[str, int] = {}
        for rank, (doc, _) in enumerate(dense_results, start=1):
            key = self._doc_key(doc)
            doc_map[key] = doc
            dense_ranks[key] = rank

        for doc in lexical_pool:
            key = self._doc_key(doc)
            doc_map.setdefault(key, doc)

        all_docs = list(doc_map.values())
        bm25_scores = compute_bm25_scores(query, all_docs)
        bm25_ordered = sorted(
            zip(all_docs, bm25_scores), key=lambda pair: pair[1], reverse=True
        )
        bm25_ranks: Dict[str, int] = {}
        for rank, (doc, score) in enumerate(bm25_ordered, start=1):
            if score > 0:
                bm25_ranks[self._doc_key(doc)] = rank

        fused: List[Tuple[Document, float]] = []
        for key, doc in doc_map.items():
            rrf_score = 0.0
            if key in dense_ranks:
                rrf_score += 1.0 / (rrf_k + dense_ranks[key])
            if key in bm25_ranks:
                rrf_score += 1.0 / (rrf_k + bm25_ranks[key])
            fused.append((doc, rrf_score))

        fused.sort(key=lambda pair: pair[1], reverse=True)
        return fused[:k]

    @staticmethod
    def _doc_key(doc: Document) -> str:
        meta = doc.metadata or {}
        return f"{meta.get('source', '')}:{meta.get('start_line', '')}:{hash(doc.page_content)}"

    def search_by_metadata(
        self, metadata_filter: Dict[str, Any], limit: int = 10
    ) -> List[Document]:
        """Search documents by metadata filters without computing an embedding."""
        try:
            where = metadata_filter if metadata_filter else None
            raw = self.vectorstore.get(where=where, limit=limit)
            ids = raw.get("ids") or []
            docs = raw.get("documents") or []
            metadatas = raw.get("metadatas") or []
            results: List[Document] = []
            for i in range(len(ids)):
                content = docs[i] if i < len(docs) and docs[i] is not None else ""
                meta = metadatas[i] if i < len(metadatas) and metadatas[i] is not None else {}
                results.append(Document(page_content=content, metadata=meta))
            return results
        except Exception as e:
            logger.error("Error in metadata search: %s", e)
            return []

    def _get_all_documents(
        self, where: Optional[Dict[str, Any]] = None, page_size: int = 500
    ) -> List[Document]:
        """Paginate through all matching documents in the collection."""
        results: List[Document] = []
        offset = 0
        try:
            while True:
                raw = self.vectorstore.get(where=where, limit=page_size, offset=offset)
                ids = raw.get("ids") or []
                docs = raw.get("documents") or []
                metadatas = raw.get("metadatas") or []
                for i in range(len(ids)):
                    content = docs[i] if i < len(docs) and docs[i] is not None else ""
                    meta = metadatas[i] if i < len(metadatas) and metadatas[i] is not None else {}
                    results.append(Document(page_content=content, metadata=meta))
                if len(ids) < page_size:
                    break
                offset += page_size
        except Exception as e:
            logger.error("Error paginating documents: %s", e)
        return results

    def get_collection_stats(self) -> Dict[str, Any]:
        """Get statistics about the current collection using paginated metadata fetches."""
        try:
            total_chunks = 0
            unique_files = set()
            page_size = 1000
            offset = 0
            while True:
                page = self.vectorstore.get(
                    include=["metadatas"], limit=page_size, offset=offset
                )
                ids = page.get("ids") or []
                total_chunks += len(ids)
                for meta in page.get("metadatas") or []:
                    if meta and "source" in meta:
                        unique_files.add(meta["source"])
                if len(ids) < page_size:
                    break
                offset += page_size

            return {
                "total_chunks": total_chunks,
                "unique_files": len(unique_files),
                "collection_name": self.collection_name,
                "persist_directory": str(self.persist_dir),
            }
        except Exception as e:
            logger.error("Error getting collection stats: %s", e)
            return {}

    def clear_index(self) -> bool:
        """Clear all documents from the current collection."""
        try:
            try:
                self.vectorstore.delete_collection()
            except Exception:
                pass

            self.persist_dir.mkdir(parents=True, exist_ok=True)
            self.vectorstore = Chroma(
                collection_name=self.collection_name,
                embedding_function=self.embeddings,
                persist_directory=str(self.persist_dir),
            )
            logger.info("Cleared collection: %s", self.collection_name)
            return True
        except Exception as e:
            logger.error("Error clearing index: %s", e)
            return False

    def _sanitize_name(self, name: str) -> str:
        """Sanitize project name for use as directory and ChromaDB collection name."""
        sanitized = re.sub(r"[^a-zA-Z0-9_-]", "_", name)
        sanitized = re.sub(r"^[^a-zA-Z0-9]+", "", sanitized)
        return (sanitized or "default_project")[:50]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


def get_vector_store(project_name: Optional[str] = None) -> CodeVectorStore:
    """Get or create a vector store instance for a project."""
    return CodeVectorStore(project_name)
