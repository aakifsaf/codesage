from pathlib import Path
from codesage.document_processor import CodeDocumentProcessor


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
