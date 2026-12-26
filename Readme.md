
# CodeSage

A privacy-first, AI-powered semantic code auditor designed to revolutionize software quality assurance by bridging the gap between rigid static analysis and insecure cloud-based AI.

## 🛡️ Core Philosophy

CodeSage operates **100% offline** - no sensitive intellectual property ever leaves your machine. It combines local Retrieval-Augmented Generation (RAG) with edge-running LLMs to understand the "semantic intent" of your code, detecting complex logic flaws, hidden security vulnerabilities, and architectural inconsistencies that traditional linters miss.

## ✨ Features

- **100% Offline & Private**: Local Ollama + ChromaDB + zero external CDNs or telemetry
- **AST & Language-Aware Chunking**: Python AST symbol/line extraction + language-specific splitting
- **Hybrid RAG (Dense + BM25 RRF)**: Combines semantic embeddings with Okapi BM25 via Reciprocal Rank Fusion for cross-file context
- **Structured Pydantic Outputs**: Schema-validated findings (`critical`–`info`, confidence, line numbers)
- **Automated AI Eval Suite**: Precision, Recall, F1, False Positive Rate, and Latency benchmarks (`evals/run_eval.py`)
- **Incremental Indexing**: SHA-256 change detection with batched vector updates
- **CLI & Web Dashboard**: Rich terminal UI + FastAPI web app with cached JSON/HTML reports

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      CodeSage Architecture                   │
├─────────────────────────────────────────────────────────────┤
│  ┌─────────────┐  ┌─────────────┐  ┌───────────────────┐   │
│  │   Code      │  │  Document   │  │   Vector Store    │   │
│  │  Loader     │─▶│  Processor  │─▶│   (ChromaDB)     │   │
│  │             │  │             │  │                   │   │
│  └─────────────┘  └─────────────┘  └─────────┬─────────┘   
│                                              │             
│  ┌─────────────┐  ┌─────────────┐  ┌─────────▼─────────┐   │
│  │   Audit     │  │    LLM      │  │   RAG Engine      │   │
│  │  Results    │◀─│  (Ollama)   │◀─│                  │   │
│  │             │  │             │  │                   │   │
│  └─────────────┘  └─────────────┘  └───────────────────┘   │
└─────────────────────────────────────────────────────────────┘
```

## 🚀 Quick Start

### Prerequisites

1. **Python 3.10+**
2. **Ollama** installed and running ([ollama.ai](https://ollama.ai))
3. Pull an LLM model: `ollama pull llama3.1:8b` (or smaller model for testing)

### Installation

```bash
# Clone and install
git clone https://github.com/aakifsaf/codesage.git
cd codesage
python -m venv venv

# Activate virtual environment
# On Windows:
venv\Scripts\activate
# On Linux/Mac:
source venv/bin/activate

# Install CodeSage in development mode
pip install -e .
```

### Basic Usage

```bash
# Index your project (first time)
codesage index ./your-project --project-name myapp

# Run a full project audit
codesage audit project --project-name myapp

# Audit a specific query
codesage audit query "function authenticate(user, password)" --category security

# Audit a specific file
codesage audit file ./your-project/src/auth.py

# View indexing statistics
codesage stats --project-name myapp

# Clear indexed data
codesage clear --project-name myapp --yes
```

## 📖 Command Reference

### `index`
Index a codebase for analysis:
```bash
codesage index <path> [--project-name NAME] [--clear]
```

### `audit`
Perform code audits in different modes:
```bash
# Audit entire project (sampled)
codesage audit project [--project-name NAME] [--sample 20] [--export report.json]

# Audit specific query
codesage audit query "your code query" [--category security|performance|maintainability|best_practices|architecture]

# Audit specific file
codesage audit file <path> [--project-name NAME]
```

### `stats`
Show indexing statistics:
```bash
codesage stats [--project-name NAME]
```

### `clear`
Clear indexed data:
```bash
codesage clear [--project-name NAME] [--yes]
```

### `serve`
Start web UI:
```bash
codesage serve
```

## ⚙️ Configuration

Configure CodeSage via environment variables (prefixed with `CODESAGE_`) or a `.env` file:

```bash
# LLM Settings
CODESAGE_LLM_MODEL="llama3.2:3b"     # Smaller model for testing
CODESAGE_LLM_BASE_URL="http://localhost:11434"
CODESAGE_LLM_TEMPERATURE=0.0

# Embeddings
CODESAGE_EMBEDDING_MODEL="all-MiniLM-L6-v2"

# Paths
CODESAGE_DATA_DIR="./.codesage_data"

# File Filtering
CODESAGE_CODE_EXTENSIONS=".py,.js,.ts,.java,.go,.rs"
CODESAGE_IGNORE_DIRS=".git,node_modules,venv,__pycache__"

# Web UI
CODESAGE_API_HOST="127.0.0.1"
CODESAGE_API_PORT=8000
CODESAGE_UI_ENABLED=true
```

## 🧪 Example: Finding Security Issues

Create a vulnerable Python file:

```python
# vulnerable.py
import sqlite3

def login(username, password):
    conn = sqlite3.connect('users.db')
    cursor = conn.cursor()
    
    # SQL Injection vulnerability
    query = f"SELECT * FROM users WHERE username = '{username}' AND password = '{password}'"
    cursor.execute(query)
    
    return cursor.fetchone()

def render_comment(user_input):
    # XSS vulnerability
    return f"<div class='comment'>{user_input}</div>"
```

Audit it with CodeSage:
```bash
# Index the project
codesage index . --project-name test

# Audit the vulnerable file
codesage audit file vulnerable.py

# Or search for security issues specifically
codesage audit query "SQL injection in login function" --category security
```

**Example output:**
```
🔥 CRITICAL Issues (2)
──────────────────────────────────────────────────

1. SQL Injection in login function
   Category: Security | Confidence: 95%
   In vulnerable.py:7
   
   String interpolation in SQL query allows SQL injection attacks.
   
   Code:
   query = f"SELECT * FROM users WHERE username = '{username}' AND password = '{password}'"
   
   ✅ Recommendation: Use parameterized queries: cursor.execute("SELECT * FROM users WHERE username = ? AND password = ?", (username, password))
```

## 🏗️ Project Structure

```
codesage/
├── __init__.py              # Lazy package exports
├── __main__.py              # CLI entry point
├── cli.py                   # Rich CLI interface
├── config.py                # Pydantic Settings management
├── document_processor.py    # AST & language-aware code chunking
├── vector_store.py          # ChromaDB + BM25 RRF hybrid retrieval
├── auditor.py               # Structured-output LLM auditor
└── web/
    ├── app.py               # FastAPI backend & cached report exports
    ├── templates/index.html # 100% offline Web UI
    └── static/              # Local CSS & JS
evals/
├── dataset.py               # Curated security/performance/clean benchmark
└── run_eval.py              # Precision, Recall, F1 & latency evaluator
tests/                       # Unit & FastAPI integration tests
```

## 📊 AI Evaluation Benchmark

Run the built-in evaluation suite against your local Ollama model (or `--mock` for CI verification):

```bash
python -m evals.run_eval          # Live Ollama end-to-end evaluation
python -m evals.run_eval --mock   # Deterministic pipeline verification
python -m evals.eval_retrieval    # Fast Dense vs BM25 vs Hybrid RRF ablation (<5s)
```

### Retrieval Ablation (`evals.eval_retrieval`)

| Retriever | Recall@3 | MRR@3 | Avg Latency |
| :--- | :---: | :---: | :---: |
| **Dense Only (`all-MiniLM-L6-v2`)** | 1.00 | 1.0000 | 171.73 ms |
| **BM25 Only (Code-Tokenized)** | 1.00 | 0.9167 | 1.07 ms |
| **Hybrid RRF (Dense + BM25)** | **1.00** | **1.0000** | **80.46 ms** |

### End-to-End Audit Evaluation (`evals.run_eval`, CPU-Only Docker Ollama)

| Model | Precision | Recall | F1 | Avg Latency / File | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`llama3:latest` (8B)** | **0.80** | **1.00** | **0.8889** | 200.4 s | Genuine classification on all 4 defect classes (`SQLi`, `OS Command Injection`, `Path Traversal`, `N+1 Query`); 1 FP on parameterized SQLite query |
| **`qwen2.5-coder:1.5b` (1.5B)** | 0.80* | 1.00* | 0.8889* | **63.3 s** | **3.2× faster** on CPU, but 1.5B model collapsed unfamiliar security classes (`cmd_injection`, `path_traversal`) to `"SQL Injection"` titles |

## 🔧 Troubleshooting

### Common Issues

**"ModuleNotFoundError: No module named 'codesage'"**
```bash
# Ensure you're in the project root and installed properly
pip install -e .
```

**Ollama connection errors**
```bash
# Check if Ollama is running
ollama serve

# Test the connection
curl http://localhost:11434/api/generate -d '{"model": "llama3.1:8b", "prompt": "test"}'
```

**Slow first run**
- The embedding model (~80MB) downloads on first use
- Subsequent runs will be faster

**Out of memory errors**
- Use a smaller LLM model: `ollama pull llama3.2:3b`
- Reduce chunk size in `config.py`
- Increase swap space on your system

### Debug Mode

Enable verbose logging:
```bash
export CODESAGE_LOG_LEVEL=DEBUG
codesage index . --project-name debug
```

## 📊 Performance Tips

1. **For large codebases**: Increase `chunk_size` in `document_processor.py`
2. **For better accuracy**: Use larger LLM models (llama3.1:70b)
3. **For faster indexing**: Exclude binary files and documentation
4. **For GPU acceleration**: Set `model_kwargs={'device': 'cuda'}` in `document_processor.py`

## 🔄 Incremental Updates

CodeSage automatically detects changed files using SHA-256 hashing. To force re-indexing:

```bash
codesage index ./project --clear --project-name myapp
```

## 🎯 Supported Languages

- Python, JavaScript, TypeScript, Java, C, C++, C#
- Go, Rust, PHP, Ruby, Swift, Kotlin
- HTML, CSS, SQL, JSON, YAML, TOML
- And more via text file fallback

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch
3. Add tests for new functionality
4. Submit a pull request

