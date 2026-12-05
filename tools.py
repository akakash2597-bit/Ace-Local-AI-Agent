import ast
import operator
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import requests
import ollama
from pypdf import PdfReader
from ddgs import DDGS

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCUMENTS_DIR = os.path.join(BASE_DIR, "documents")
DB_PATH = os.path.join(BASE_DIR, "agent_data.db")

_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_STOP_WORDS = {
    "main", "concepts", "concept", "summary", "summarize", "explain", "about",
    "from", "the", "file", "files", "pdf", "document", "documents", "give",
    "what", "notes", "unit", "tell", "me", "of", "in", "on", "for", "and",
    "or", "is", "are", "this", "that", "please", "can", "you", "show", "read",
}

_PROTECTED_TABLES = ("chat_history", "user_facts", "sessions")


def _pick_arg(primary: str, kwargs: dict, *aliases: str) -> str:
    """Return the primary string argument if non-empty, else the first matching alias in kwargs."""
    if primary is not None and str(primary).strip():
        return str(primary).strip()
    for alias in aliases:
        val = kwargs.get(alias)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def _normalize_name(name: str) -> str:
    """Normalize a filename or query fragment for flexible case-insensitive matching."""
    stem = os.path.splitext(name.strip().lower())[0]
    return re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", stem)).strip()


def _resolve_local_file(
    target_name: str,
    extensions: tuple[str, ...] | None = None,
    include_root: bool = False,
) -> str | None:
    """Resolve an exact, case-insensitive, or partial filename in documents/ (and optionally project root)."""
    raw = (target_name or "").strip()
    if not raw:
        return None

    search_dirs = [DOCUMENTS_DIR] + ([BASE_DIR] if include_root else [])

    # 1. Direct path check
    for folder in search_dirs:
        candidate = os.path.join(folder, raw)
        if os.path.isfile(candidate):
            if not extensions or candidate.lower().endswith(extensions):
                return candidate
    if os.path.isfile(raw):
        if not extensions or raw.lower().endswith(extensions):
            return raw

    # 2. Case-insensitive and partial normalized match
    norm_query = _normalize_name(raw)
    if not norm_query:
        return None

    candidates: list[str] = []
    for folder in search_dirs:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder), key=str.lower):
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath):
                continue
            if extensions and not fname.lower().endswith(extensions):
                continue
            candidates.append(fpath)

    # Exact case-insensitive filename or stem match
    for fpath in candidates:
        fname = os.path.basename(fpath)
        if fname.lower() == raw.lower() or _normalize_name(fname) == norm_query:
            return fpath

    # Partial substring match (either way)
    for fpath in candidates:
        norm_fname = _normalize_name(os.path.basename(fpath))
        if norm_query in norm_fname or norm_fname in norm_query:
            return fpath

    return None


def _eval_ast_node(node: ast.AST) -> float | int:
    """Recursively evaluate a restricted AST arithmetic node."""
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    ):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large (max magnitude 1000).")
        return _BINARY_OPS[type(node.op)](left, right)
    raise ValueError(f"Unsupported syntax in math expression: {type(node).__name__}")


# 1. Calculator (Safe AST Evaluator)
def calculator(expression: str = "", **kwargs) -> str:
    """Evaluate a math expression safely using AST (supports +, -, *, /, //, %, **, unary -, and parentheses)."""
    try:
        expr = _pick_arg(expression, kwargs, "expr", "formula", "math", "query")
        if not expr:
            return "Error: Empty math expression."
        tree = ast.parse(expr, mode="eval")
        result = _eval_ast_node(tree)
        if isinstance(result, float) and result.is_integer():
            formatted = str(int(result))
        else:
            formatted = str(result)
        return f"Result of {expr} = {formatted}"
    except Exception as e:
        return f"Error: {e}"


# 2. Weather
def get_weather(city: str = "", **kwargs) -> str:
    """Get the current weather and temperature for a given city name."""
    target_city = _pick_arg(city, kwargs, "location", "place", "query") or "Chennai"
    try:
        url = f"https://wttr.in/{target_city}?format=%C+%t+(Feels+like+%f),+Humidity:+%h"
        response = requests.get(
            url,
            headers={"User-Agent": "curl/8.0"},
            timeout=10,
        )
        if response.status_code == 200 and response.text.strip():
            return f"Weather in {target_city}: {response.text.strip()}"
        return f"Could not fetch weather for {target_city} (HTTP {response.status_code})."
    except Exception as e:
        return f"Weather error: {e}"


# 3. Open Files
def open_file(filename: str = "", **kwargs) -> str:
    """Open a local file from the 'documents' folder or project root on the user's computer."""
    try:
        requested = _pick_arg(filename, kwargs, "file_name", "file_path", "path", "name")
        if not requested:
            return "Error: No filename provided to open."

        target = _resolve_local_file(requested, include_root=True)
        if not target:
            return f"File '{requested}' not found in 'documents' or project root."

        os.startfile(os.path.abspath(target))
        return f"Opened '{target}' successfully."
    except Exception as e:
        return f"Error opening file: {e}"


def _chunk_text(text: str, chunk_size: int = 600, overlap: int = 100) -> list[str]:
    """Split text into overlapping character chunks."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks = []
    step = max(1, chunk_size - overlap)
    start = 0
    while start < len(cleaned):
        end = start + chunk_size
        chunks.append(cleaned[start:end])
        if end >= len(cleaned):
            break
        start += step
    return chunks


def _ocr_scanned_pdf(filepath: str, max_pages: int = 3) -> list[tuple[int, str]] | None:
    """Attempt to render scanned PDF pages to images (via fitz or pypdfium2) and OCR via llava."""
    image_paths: list[str] = []
    temp_dir = tempfile.mkdtemp(prefix="ace_pdf_ocr_")

    try:
        try:
            import fitz  # type: ignore

            doc = fitz.open(filepath)
            for idx in range(min(max_pages, len(doc))):
                pix = doc[idx].get_pixmap(dpi=150)
                out_img = os.path.join(temp_dir, f"page_{idx + 1}.png")
                pix.save(out_img)
                image_paths.append(out_img)
            doc.close()
        except ImportError:
            try:
                import pypdfium2 as pdfium  # type: ignore

                pdf = pdfium.PdfDocument(filepath)
                for idx in range(min(max_pages, len(pdf))):
                    bitmap = pdf[idx].render(scale=2.0)
                    pil_img = bitmap.to_pil()
                    out_img = os.path.join(temp_dir, f"page_{idx + 1}.png")
                    pil_img.save(out_img)
                    image_paths.append(out_img)
            except ImportError:
                return None

        if not image_paths:
            return None

        pages_text: list[tuple[int, str]] = []
        for idx, img_path in enumerate(image_paths, start=1):
            resp = ollama.chat(
                model="llava",
                messages=[
                    {
                        "role": "user",
                        "content": "Extract and transcribe all readable text, headings, and key diagrams from this document page.",
                        "images": [os.path.abspath(img_path)],
                    }
                ],
            )
            extracted = (resp["message"]["content"] or "").strip()
            if extracted:
                pages_text.append((idx, extracted))
        return pages_text
    except Exception:
        return None
    finally:
        for img_path in image_paths:
            try:
                os.remove(img_path)
            except Exception:
                pass
        try:
            os.rmdir(temp_dir)
        except Exception:
            pass


def _extract_document_pages(filepath: str) -> tuple[list[tuple[str, str]], bool]:
    """Return list of (page_label, text) pairs and a flag indicating scanned-PDF failure."""
    fname = os.path.basename(filepath)
    if fname.lower().endswith(".txt"):
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read().strip()
        return ([("Section 1", text)] if text else []), False

    reader = PdfReader(filepath)
    pages: list[tuple[str, str]] = []
    for page_num, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append((f"Page {page_num}", txt))

    if pages:
        return pages, False

    # 0 extractable characters -> attempt Vision OCR fallback
    ocr_pages = _ocr_scanned_pdf(filepath, max_pages=3)
    if ocr_pages:
        return [(f"Page {num} (OCR)", txt) for num, txt in ocr_pages], False

    return [], True


# 4. Search Documents (Smart Direct File Match + Stop-Word Filtering + Chunked RAG + Scanned Fallback)
def search_documents(query: str = "", **kwargs) -> str:
    """Search local PDF and TXT files inside 'documents/' with filename matching, summary mode, and chunked RAG."""
    if not os.path.isdir(DOCUMENTS_DIR):
        return "The 'documents' folder does not exist."

    all_files = sorted(
        f for f in os.listdir(DOCUMENTS_DIR)
        if os.path.isfile(os.path.join(DOCUMENTS_DIR, f)) and f.lower().endswith((".txt", ".pdf"))
    )
    if not all_files:
        return "No .pdf or .txt files found in the 'documents' folder."

    primary_q = _pick_arg(query, kwargs, "topic", "search")
    file_hint = _pick_arg("", kwargs, "filename", "file_name")
    combined_raw = f"{file_hint} {primary_q}".strip()

    # 1. Direct Filename Matching (ignoring extensions, underscores, hyphens, case)
    norm_combined = _normalize_name(combined_raw)
    combined_tokens = set(re.findall(r"[a-z0-9]+", norm_combined))

    matched_files: list[str] = []
    matched_stem_tokens: set[str] = set()

    if file_hint:
        resolved = _resolve_local_file(file_hint, extensions=(".pdf", ".txt"))
        if resolved:
            bname = os.path.basename(resolved)
            matched_files.append(bname)
            matched_stem_tokens.update(re.findall(r"[a-z0-9]+", _normalize_name(bname)))

    if not matched_files and norm_combined:
        for fname in all_files:
            norm_fname = _normalize_name(fname)
            fname_tokens = [t for t in re.findall(r"[a-z0-9]+", norm_fname) if t not in _STOP_WORDS]
            if norm_fname and norm_fname in norm_combined:
                matched_files.append(fname)
                matched_stem_tokens.update(fname_tokens)
                continue
            # Also match if significant filename tokens appear in query (e.g. "DM UNIT 2" -> DM_UNIT_2.pdf)
            non_trivial = [t for t in fname_tokens if len(t) >= 2]
            if non_trivial and sum(1 for t in non_trivial if t in combined_tokens) >= max(1, len(non_trivial) - 1):
                if any(t in combined_tokens for t in non_trivial) and (
                    len(non_trivial) == 1 or sum(1 for t in non_trivial if t in combined_tokens) >= 2
                ):
                    matched_files.append(fname)
                    matched_stem_tokens.update(fname_tokens)

    target_files = matched_files if matched_files else all_files

    # 2. Stop-Word Filtering to isolate true topic keywords
    raw_tokens = re.findall(r"[a-z0-9]+", norm_combined)
    topic_keywords = [
        tok for tok in raw_tokens
        if tok not in _STOP_WORDS and tok not in matched_stem_tokens and len(tok) > 1
    ]

    # 3. Extract pages (with Scanned PDF fallback)
    file_pages: list[tuple[str, list[tuple[str, str]]]] = []
    scanned_notices: list[str] = []

    for fname in target_files:
        fpath = os.path.join(DOCUMENTS_DIR, fname)
        try:
            pages, is_scanned = _extract_document_pages(fpath)
            if is_scanned:
                scanned_notices.append(
                    f"[Scanned PDF detected: '{fname}' has no selectable text. "
                    "Inform the user it is a scanned image PDF and offer to analyze a screenshot of any page.]"
                )
            elif pages:
                file_pages.append((fname, pages))
        except Exception as exc:
            scanned_notices.append(f"[Error reading '{fname}': {exc}]")

    if not file_pages and scanned_notices:
        return "\n".join(scanned_notices)
    if not file_pages:
        return f"No extractable text found in documents ({', '.join(target_files)})."

    # 4. Smart Retrieval Mode
    # Summary / Overview mode when no specific topic keywords remain
    if not topic_keywords:
        sections: list[str] = []
        remaining = 4500
        for fname, pages in file_pages:
            if remaining <= 0:
                break
            header = f"=== Document: {fname} ===\n"
            sections.append(header)
            remaining -= len(header)
            for page_label, txt in pages:
                if remaining <= 0:
                    break
                block = f"[{page_label}]\n{txt}\n\n"
                if len(block) > remaining:
                    sections.append(block[:remaining] + "...")
                    remaining = 0
                else:
                    sections.append(block)
                    remaining -= len(block)
        if scanned_notices:
            sections.append("\n" + "\n".join(scanned_notices))
        return "".join(sections).strip()

    # Keyword RAG mode: 600-char chunks with 100-char overlap -> top 4 chunks
    scored: list[tuple[int, int, str, str, str]] = []
    for fname, pages in file_pages:
        for page_label, txt in pages:
            for part_idx, chunk in enumerate(_chunk_text(txt, chunk_size=600, overlap=100), start=1):
                loc = page_label if part_idx == 1 else f"{page_label} (Part {part_idx})"
                haystack = f"{fname} {chunk}".lower()
                freq = sum(haystack.count(kw) for kw in topic_keywords)
                if freq > 0:
                    distinct = sum(1 for kw in set(topic_keywords) if kw in haystack)
                    scored.append((freq, distinct, fname, loc, chunk))

    if scored:
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        top_matches = scored[:4]
        output = "\n\n".join(
            f"--- [{fname} | {loc} | score={freq}] ---\n{chunk}"
            for freq, _, fname, loc, chunk in top_matches
        )
        if scanned_notices:
            output += "\n\n" + "\n".join(scanned_notices)
        return output

    # If a specific file was matched but exact topic keywords had 0 hits, return opening 4,500 chars
    if matched_files:
        preview_parts = []
        budget = 4500
        for fname, pages in file_pages:
            for page_label, txt in pages:
                if budget <= 0:
                    break
                piece = f"[{fname} | {page_label}]\n{txt[:budget]}\n\n"
                preview_parts.append(piece)
                budget -= len(piece)
        return (
            f"No exact keyword matches for '{' '.join(topic_keywords)}' in {', '.join(matched_files)}. "
            f"Here is the opening content of {', '.join(matched_files)}:\n\n" + "".join(preview_parts).strip()
        )

    return (
        f"No matching chunks found in documents for '{combined_raw}'. "
        f"Available readable files: {', '.join(all_files)}."
    )


# 5. Python Execution
def run_python(code: str = "", **kwargs) -> str:
    """Execute Python code safely in a subprocess and return stdout and stderr clearly."""
    try:
        source = _pick_arg(code, kwargs, "script", "python_code", "command")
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


# 6. Database
def query_database(sql_query: str = "", **kwargs) -> str:
    """Run a SQL query on the local SQLite database 'agent_data.db' while protecting internal app tables."""
    try:
        sql = _pick_arg(sql_query, kwargs, "sql", "query", "statement")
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
                "(chat_history, sessions, user_facts) is not allowed."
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


# 7. Internet Search
def internet_search(query: str = "", **kwargs) -> str:
    """Search the internet via DuckDuckGo and return top 4 titles, snippets, and URLs."""
    try:
        q = _pick_arg(query, kwargs, "q", "search_query", "topic")
        if not q:
            return "Error: Empty search query."

        results = list(DDGS().text(q, max_results=4))
        if not results:
            return f"No search results found for '{q}'."
        formatted = [
            f"- {r.get('title', 'No title')}: {r.get('body', '')} ({r.get('href', '')})"
            for r in results[:4]
        ]
        return "\n".join(formatted)
    except Exception as e:
        return f"Search error: {e}"


# 8. Vision (Analyze Image)
def analyze_image(
    image_path: str = "",
    question: str = "Describe this image in detail.",
    **kwargs,
) -> str:
    """Analyze, read text from, or describe an image file located in 'documents' or a given path."""
    try:
        img_name = _pick_arg(image_path, kwargs, "filename", "file_path", "path", "image")
        user_q = _pick_arg(question, kwargs, "prompt", "query") or "Describe this image in detail."

        image_exts = (".png", ".jpg", ".jpeg", ".webp")
        target = _resolve_local_file(img_name, extensions=image_exts, include_root=True) if img_name else None

        if not target and os.path.isdir(DOCUMENTS_DIR):
            images = [
                os.path.join(DOCUMENTS_DIR, f)
                for f in os.listdir(DOCUMENTS_DIR)
                if f.lower().endswith(image_exts)
            ]
            if images:
                target = max(images, key=os.path.getmtime)

        if not target:
            return "No image files (.png, .jpg, .jpeg) were found in the 'documents' folder."

        response = ollama.chat(
            model="llava",
            messages=[
                {
                    "role": "user",
                    "content": user_q,
                    "images": [os.path.abspath(target)],
                }
            ],
        )
        return f"[Analyzed {os.path.basename(target)}]:\n" + response["message"]["content"]
    except Exception as e:
        return f"Vision error: {e}"


def _ensure_facts_table() -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact TEXT NOT NULL UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def get_saved_facts() -> list[str]:
    """Return all permanently remembered facts from user_facts in agent_data.db."""
    _ensure_facts_table()
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute("SELECT fact FROM user_facts ORDER BY id ASC").fetchall()
        return [row[0] for row in rows if row[0]]
    finally:
        conn.close()


# 9. Long-Term Memory (Remember Fact)
def remember_fact(fact: str = "", **kwargs) -> str:
    """Permanently save a user preference, personal detail, or important note to long-term SQLite memory."""
    clean_fact = _pick_arg(fact, kwargs, "note", "memory", "text", "info")
    if not clean_fact:
        return "Error: Fact cannot be empty."
    try:
        _ensure_facts_table()
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute("INSERT OR IGNORE INTO user_facts (fact) VALUES (?)", (clean_fact,))
            conn.commit()
        finally:
            conn.close()
        return f"Permanently remembered: {clean_fact}"
    except Exception as e:
        return f"Memory error: {e}"
