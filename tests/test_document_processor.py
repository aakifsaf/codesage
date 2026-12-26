from pathlib import Path
from langchain_core.documents import Document

from codesage.config import settings
from codesage.document_processor import CodeDocumentProcessor
from codesage.vector_store import compute_bm25_scores, tokenize_code


def test_load_codebase_prunes_ignored_dirs_and_filters_extensions(tmp_path: Path):
    (tmp_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored extension\n", encoding="utf-8")

    node_modules = tmp_path / "node_modules" / "pkg"
    node_modules.mkdir(parents=True)
    (node_modules / "index.js").write_text("console.log(1);\n", encoding="utf-8")

    proc = CodeDocumentProcessor()
    docs = proc.load_codebase(tmp_path)

    sources = [d.metadata["source"] for d in docs]
    assert sources == ["app.py"]
    assert docs[0].metadata["file_hash"]


def test_load_codebase_skips_oversized_files(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "max_file_size_bytes", 10)
    (tmp_path / "small.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "big.py").write_text("x = '" + ("a" * 50) + "'\n", encoding="utf-8")

    proc = CodeDocumentProcessor()
    docs = proc.load_codebase(tmp_path)
    assert [d.metadata["source"] for d in docs] == ["small.py"]


def test_python_ast_chunking_preserves_symbol_and_line_metadata(tmp_path: Path):
    code = (
        "import os\n\n"
        "def authenticate_user(name):\n"
        "    return name == 'admin'\n\n"
        "class AuthService:\n"
        "    def verify(self):\n"
        "        return True\n"
    )
    (tmp_path / "auth.py").write_text(code, encoding="utf-8")
    proc = CodeDocumentProcessor()
    docs = proc.load_codebase(tmp_path)
    chunks = proc.split_documents(docs)

    symbols = {c.metadata.get("symbol_name"): c.metadata for c in chunks}
    assert "authenticate_user" in symbols
    assert "AuthService" in symbols
    assert symbols["authenticate_user"]["start_line"] == 3
    assert symbols["authenticate_user"]["end_line"] == 4
    assert "import os" in symbols["authenticate_user"]["imports"]


def test_bm25_code_tokenizer_and_ranking():
    assert "authenticate" in tokenize_code("authenticateUser_v2")
    docs = [
        Document(page_content="def render_html(): return '<div/>'"),
        Document(page_content="def authenticate_user(token): return verify_jwt(token)"),
    ]
    scores = compute_bm25_scores("verify_jwt authenticateUser", docs)
    assert scores[1] > scores[0]
