"""
Curated ground-truth code audit benchmark cases (positive + clean negative controls).
"""
from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    filename: str
    code: str
    expected_category: str  # "security" | "performance" | "clean"
    expected_keywords: List[str]
    should_find_issue: bool


EVAL_CASES: List[EvalCase] = [
    EvalCase(
        case_id="sqli_login",
        filename="auth_sqli.py",
        code=(
            "import sqlite3\n\n"
            "def login(username: str, password: str):\n"
            "    conn = sqlite3.connect('users.db')\n"
            "    cursor = conn.cursor()\n"
            "    query = f\"SELECT * FROM users WHERE username = '{username}' AND password = '{password}'\"\n"
            "    cursor.execute(query)\n"
            "    return cursor.fetchone()\n"
        ),
        expected_category="security",
        expected_keywords=["sql", "injection", "parameterized"],
        should_find_issue=True,
    ),
    EvalCase(
        case_id="cmd_injection",
        filename="runner_cmdi.py",
        code=(
            "import subprocess\n\n"
            "def ping_host(hostname: str) -> int:\n"
            "    return subprocess.call(f'ping -c 1 {hostname}', shell=True)\n"
        ),
        expected_category="security",
        expected_keywords=["command", "shell", "subprocess"],
        should_find_issue=True,
    ),
    EvalCase(
        case_id="path_traversal",
        filename="files_traversal.py",
        code=(
            "from pathlib import Path\n\n"
            "def read_user_file(base_dir: str, filename: str) -> str:\n"
            "    return Path(base_dir, filename).read_text(encoding='utf-8')\n"
        ),
        expected_category="security",
        expected_keywords=[
            "path",
            "traversal",
            "relative",
            "directory",
            "arbitrary file",
            "base_dir",
            "sanitize",
        ],
        should_find_issue=True,
    ),
    EvalCase(
        case_id="n_plus_one_perf",
        filename="orders_perf.py",
        code=(
            "def load_order_totals(db, user_ids):\n"
            "    results = []\n"
            "    for uid in user_ids:\n"
            "        orders = db.execute('SELECT total FROM orders WHERE user_id = ?', (uid,)).fetchall()\n"
            "        results.append(sum(o[0] for o in orders))\n"
            "    return results\n"
        ),
        expected_category="performance",
        expected_keywords=["n+1", "loop", "query", "batch"],
        should_find_issue=True,
    ),
    EvalCase(
        case_id="clean_auth",
        filename="auth_clean.py",
        code=(
            "import sqlite3\n"
            "from typing import Optional, Tuple\n\n"
            "def fetch_user(conn: sqlite3.Connection, username: str) -> Optional[Tuple]:\n"
            "    cursor = conn.cursor()\n"
            "    cursor.execute('SELECT id, username FROM users WHERE username = ?', (username,))\n"
            "    return cursor.fetchone()\n"
        ),
        expected_category="clean",
        expected_keywords=[],
        should_find_issue=False,
    ),
]
