"""Python subprocess execution and protected SQLite query tools."""

from __future__ import annotations

import re
import sqlite3
import subprocess
import sys

from tools.base import DB_PATH, pick_arg

_PROTECTED_TABLES = ("chat_history", "user_facts", "sessions", "semantic_memories", "code_chunks")


def run_python(code: str = "", **kwargs) -> str:
    """Execute Python code safely in a subprocess and return stdout and stderr clearly."""
    try:
        source = pick_arg(code, kwargs, "script", "python_code", "command")
        if not source:
            return "Error: No Python code provided."

        result = subprocess.run(
            [sys.executable, "-c", source],
            capture_output=True,
            text=True,
            timeout=10,
        )
        stdout = result.stdout.strip()
        stderr = result.stderr.strip()

        if stdout and stderr:
            return f"stdout:\n{stdout}\n\nstderr:\n{stderr}"
        if stderr:
            return f"Python Error (stderr):\n{stderr}"
        if stdout:
            return stdout
        return "Code executed successfully (no output printed)."
    except Exception as e:
        return f"Execution failed: {e}"


def query_database(sql_query: str = "", **kwargs) -> str:
    """Run a SQL query on 'agent_data.db' while protecting internal system tables."""
    try:
        sql = pick_arg(sql_query, kwargs, "sql", "query", "statement")
        if not sql:
            return "Error: Empty SQL query."

        lower_sql = sql.lower()
        mutating_cmd = re.search(
            r"\b(drop|delete|update|insert|alter|truncate|replace)\b", lower_sql
        )
        touches_protected = any(
            re.search(rf"\b{tbl}\b", lower_sql) for tbl in _PROTECTED_TABLES
        )
        if mutating_cmd and touches_protected:
            return (
                "Database protection error: Modifying or dropping internal tables "
                "(chat_history, sessions, user_facts, semantic_memories, code_chunks) is not allowed."
            )

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute(sql)

        upper_sql = sql.lstrip().upper()
        if upper_sql.startswith(("SELECT", "PRAGMA", "WITH", "EXPLAIN")):
            rows = cursor.fetchall()
            headers = [desc[0] for desc in cursor.description] if cursor.description else []
            conn.close()
            if not rows:
                return "Query returned 0 rows."
            if headers:
                formatted_rows = [str(dict(zip(headers, r))) for r in rows]
                return f"Returned {len(rows)} row(s):\n" + "\n".join(formatted_rows)
            return f"Returned {len(rows)} row(s): {rows}"

        affected = cursor.rowcount
        conn.commit()
        conn.close()
        return f"Database updated successfully ({affected if affected >= 0 else 0} row(s) affected)."
    except Exception as e:
        return f"Database error: {e}"
