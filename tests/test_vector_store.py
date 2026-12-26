from pathlib import Path
from typing import List

from langchain_core.embeddings import Embeddings

from codesage.config import settings
from codesage.document_processor import processor
from codesage.vector_store import CodeVectorStore


class _FakeEmbeddings(Embeddings):
    """Fast deterministic 8-dim embeddings so vector store tests run in <1s."""

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, text: str) -> List[float]:
        vec = [0.0] * 8
        for idx, ch in enumerate(text.encode("utf-8")[:64]):
            vec[idx % 8] += (ch % 31) / 31.0
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        return [x / norm for x in vec]


def test_incremental_indexing_skips_unchanged_and_deletes_removed(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "chroma_persist_dir", tmp_path / "chroma")
    monkeypatch.setattr(processor, "get_embeddings_model", lambda: _FakeEmbeddings())

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (repo / "b.py").write_text("def beta():\n    return 2\n", encoding="utf-8")

    store = CodeVectorStore("inc-test")
    first = store.index_project(repo)
    assert first["total_files"] == 2
    assert first["skipped_files"] == 0
    assert first["indexed_chunks"] >= 2

    # Second run without edits skips both files
    second = store.index_project(repo)
    assert second["skipped_files"] == 2
    assert second["indexed_chunks"] == 0

    # Delete b.py and modify a.py -> stale chunks removed, only a.py re-indexed
    (repo / "b.py").unlink()
    (repo / "a.py").write_text("def alpha():\n    return 99\n", encoding="utf-8")
    third = store.index_project(repo)
    assert third["total_files"] == 1
    assert third["skipped_files"] == 0

    stats = store.get_collection_stats()
    assert stats["unique_files"] == 1
    store.clear_index()


def test_hybrid_search_paginates_beyond_200_chunks(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "chroma_persist_dir", tmp_path / "chroma")
    monkeypatch.setattr(processor, "get_embeddings_model", lambda: _FakeEmbeddings())

    repo = tmp_path / "big_repo"
    repo.mkdir()
    # Create 210 small distinct Python files so total chunks > 200
    for i in range(210):
        (repo / f"mod_{i:03d}.py").write_text(
            f"def func_{i:03d}():\n    return {i}\n", encoding="utf-8"
        )
    (repo / "needle.py").write_text(
        "def zzz_unique_sentinel_symbol():\n    return 'found'\n", encoding="utf-8"
    )

    store = CodeVectorStore("paginate-test")
    store.index_project(repo)
    results = store.search_hybrid("zzz_unique_sentinel_symbol", k=3)
    sources = [doc.metadata.get("source") for doc, _ in results]
    assert "needle.py" in sources
    store.clear_index()
