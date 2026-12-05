import json
import os
import sqlite3
import threading
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from werkzeug.utils import secure_filename
import ollama

from tools import (
    analyze_image,
    calculator,
    get_saved_facts,
    get_weather,
    internet_search,
    open_file,
    query_database,
    remember_fact,
    run_python,
    search_documents,
)
from voice import listen, speak

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCUMENTS_DIR = os.path.join(BASE_DIR, "documents")
DB_PATH = os.path.join(BASE_DIR, "agent_data.db")
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".png", ".jpg", ".jpeg"}
DEFAULT_MODEL = "ace:latest"
MAX_TOOL_ROUNDS = 3

os.makedirs(DOCUMENTS_DIR, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB max upload

all_tools = [
    calculator,
    get_weather,
    open_file,
    search_documents,
    run_python,
    query_database,
    internet_search,
    analyze_image,
    remember_fact,
]
available_tools = {func.__name__: func for func in all_tools}

BASE_SYSTEM_PROMPT = (
    "You are Ace, a sharp, proactive, local-first AI agent running directly on the user's Windows system "
    "with full access to local documents in 'documents/', images, Python execution, SQLite memory, "
    "live weather, calculator, and web search. "
    "NEVER claim 'I don't have access to your local files' or 'I cannot access local files/images', "
    "and NEVER tell the user to 'check if the file is in the documents folder' when search_documents or "
    "analyze_image has already run. "
    "Always pick the exact right tool when needed, treat tool outputs as verified ground truth, "
    "and present their findings directly and clearly. Use remember_fact when the user shares preferences or notes to remember."
)

memory_lock = threading.Lock()
voice_lock = threading.Lock()
db_lock = threading.Lock()
voice_state = "idle"
current_session_id = 1


def _build_system_prompt() -> dict:
    """Build Ace's system message enriched with permanently saved facts from SQLite."""
    facts = []
    try:
        facts = get_saved_facts()
    except Exception:
        facts = []

    content = BASE_SYSTEM_PROMPT
    if facts:
        bullets = "\n".join(f"- {f}" for f in facts)
        content += f"\n\nPermanent user facts & preferences (always honor these):\n{bullets}"
    return {"role": "system", "content": content}


def _get_db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db() -> int:
    """Initialize sessions and chat_history tables inside agent_data.db."""
    with db_lock:
        conn = _get_db_conn()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL DEFAULT 'New Chat',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL DEFAULT 1,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_used TEXT,
                    tools_used TEXT,
                    model TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cols = [
                row["name"]
                for row in conn.execute("PRAGMA table_info(chat_history)").fetchall()
            ]
            if "session_id" not in cols:
                conn.execute(
                    "ALTER TABLE chat_history ADD COLUMN session_id INTEGER NOT NULL DEFAULT 1"
                )

            existing = conn.execute(
                "SELECT id FROM sessions ORDER BY updated_at DESC, id DESC LIMIT 1"
            ).fetchone()
            if existing:
                active_id = int(existing["id"])
            else:
                cur = conn.execute("INSERT INTO sessions (title) VALUES ('New Chat')")
                active_id = int(cur.lastrowid)

            conn.commit()
            return active_id
        finally:
            conn.close()


def _load_history_rows(session_id: int | None = None) -> list[dict]:
    """Fetch persisted chat messages for a session ordered chronologically."""
    sid = session_id if session_id is not None else current_session_id
    with db_lock:
        conn = _get_db_conn()
        try:
            rows = conn.execute(
                "SELECT id, session_id, role, content, tool_used, tools_used, model, created_at "
                "FROM chat_history WHERE session_id = ? ORDER BY id ASC",
                (sid,),
            ).fetchall()
        finally:
            conn.close()

    messages = []
    for row in rows:
        tools_list = []
        if row["tools_used"]:
            try:
                parsed = json.loads(row["tools_used"])
                if isinstance(parsed, list):
                    tools_list = parsed
            except json.JSONDecodeError:
                tools_list = []
        messages.append(
            {
                "id": row["id"],
                "session_id": row["session_id"],
                "role": row["role"],
                "content": row["content"],
                "tool_used": row["tool_used"],
                "tools_used": tools_list,
                "model": row["model"] or DEFAULT_MODEL,
                "created_at": row["created_at"],
            }
        )
    return messages


def _save_history_row(
    role: str,
    content: str,
    tool_used: str | None = None,
    tools_used: list[str] | None = None,
    model: str | None = None,
    session_id: int | None = None,
) -> int:
    sid = session_id if session_id is not None else current_session_id
    with db_lock:
        conn = _get_db_conn()
        try:
            cursor = conn.execute(
                "INSERT INTO chat_history (session_id, role, content, tool_used, tools_used, model) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    sid,
                    role,
                    content,
                    tool_used,
                    json.dumps(tools_used or []),
                    model,
                ),
            )
            if role == "user":
                sess = conn.execute(
                    "SELECT title FROM sessions WHERE id = ?", (sid,)
                ).fetchone()
                if sess and sess["title"] == "New Chat":
                    snippet = content.strip().replace("\n", " ")
                    auto_title = snippet[:42] + ("..." if len(snippet) > 42 else "")
                    conn.execute(
                        "UPDATE sessions SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (auto_title or "New Chat", sid),
                    )
                else:
                    conn.execute(
                        "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (sid,),
                    )
            else:
                conn.execute(
                    "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (sid,),
                )
            conn.commit()
            return int(cursor.lastrowid)
        finally:
            conn.close()


def _clear_session_history_db(session_id: int | None = None) -> None:
    sid = session_id if session_id is not None else current_session_id
    with db_lock:
        conn = _get_db_conn()
        try:
            conn.execute("DELETE FROM chat_history WHERE session_id = ?", (sid,))
            conn.execute(
                "UPDATE sessions SET title = 'New Chat', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (sid,),
            )
            conn.commit()
        finally:
            conn.close()


def _pop_last_assistant_db(session_id: int | None = None) -> str | None:
    """Delete the latest assistant message in the session if it is last, returning the last user prompt."""
    sid = session_id if session_id is not None else current_session_id
    with db_lock:
        conn = _get_db_conn()
        try:
            last_row = conn.execute(
                "SELECT id, role FROM chat_history WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (sid,),
            ).fetchone()
            if last_row and last_row["role"] == "assistant":
                conn.execute("DELETE FROM chat_history WHERE id = ?", (last_row["id"],))
                conn.commit()
            user_row = conn.execute(
                "SELECT content FROM chat_history WHERE session_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1",
                (sid,),
            ).fetchone()
            return user_row["content"] if user_row else None
        finally:
            conn.close()


def _list_sessions_db() -> list[dict]:
    with db_lock:
        conn = _get_db_conn()
        try:
            rows = conn.execute(
                """
                SELECT s.id, s.title, s.created_at, s.updated_at,
                       COUNT(c.id) AS message_count
                FROM sessions s
                LEFT JOIN chat_history c ON c.session_id = s.id
                GROUP BY s.id
                ORDER BY s.updated_at DESC, s.id DESC
                """
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()


def _get_session_db(session_id: int) -> dict | None:
    with db_lock:
        conn = _get_db_conn()
        try:
            row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def _create_session_db(title: str = "New Chat") -> dict:
    clean_title = (title or "New Chat").strip()[:60] or "New Chat"
    with db_lock:
        conn = _get_db_conn()
        try:
            cur = conn.execute("INSERT INTO sessions (title) VALUES (?)", (clean_title,))
            new_id = int(cur.lastrowid)
            conn.commit()
            row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
                (new_id,),
            ).fetchone()
            return dict(row)
        finally:
            conn.close()


def _delete_session_db(session_id: int) -> bool:
    with db_lock:
        conn = _get_db_conn()
        try:
            existing = conn.execute(
                "SELECT id FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if not existing:
                return False
            conn.execute("DELETE FROM chat_history WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            conn.commit()
            return True
        finally:
            conn.close()


def _build_memory_for_session(session_id: int) -> list[dict]:
    restored = [_build_system_prompt()]
    for item in _load_history_rows(session_id):
        if item["role"] in ("user", "assistant"):
            restored.append({"role": item["role"], "content": item["content"]})
    return restored


current_session_id = _init_db()
memory = _build_memory_for_session(current_session_id)


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _doc_kind(ext: str) -> str:
    if ext == ".pdf":
        return "pdf"
    if ext == ".txt":
        return "txt"
    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        return "image"
    return "file"


def _safe_speak(text: str) -> None:
    """Run voice.speak(text) safely without blocking or crashing the HTTP handler."""
    global voice_state
    if not text:
        return
    with voice_lock:
        voice_state = "speaking"
        pythoncom = None
        try:
            try:
                import pythoncom as _pythoncom  # type: ignore

                _pythoncom.CoInitialize()
                pythoncom = _pythoncom
            except Exception:
                pythoncom = None

            speak(text)
        except Exception as exc:
            print(f"[TTS Error] {exc}")
        finally:
            voice_state = "idle"
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass


def _parse_tool_arguments(raw_args) -> dict:
    """Normalize tool call arguments into a dictionary without raising on malformed JSON."""
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def _extract_tool_name_and_args(tool_call) -> tuple[str, dict]:
    """Safely extract tool function name and parsed arguments from object or dict tool calls."""
    if isinstance(tool_call, dict):
        fn = tool_call.get("function") or {}
        name = str(fn.get("name") or "")
        raw_args = fn.get("arguments")
    else:
        fn = getattr(tool_call, "function", None)
        name = str(getattr(fn, "name", "") or "")
        raw_args = getattr(fn, "arguments", None)
    return name, _parse_tool_arguments(raw_args)


def _is_tool_error_or_empty(result_str: str) -> bool:
    """Detect whether a tool returned an empty response or an actionable error."""
    text = (result_str or "").strip().lower()
    if not text:
        return True
    error_markers = (
        "error:",
        "python error:",
        "database error:",
        "database protection error:",
        "vision error:",
        "search error:",
        "weather error:",
        "memory error:",
        "execution failed:",
        "tool execution error",
        "no matching chunks found",
        "not found in 'documents'",
        "not found.",
        "does not exist.",
    )
    return any(marker in text for marker in error_markers)


def _execute_tool_call(tool_call) -> tuple[str, str]:
    """Execute a single Ollama tool call safely with console logging and anti-refusal grounding."""
    tool_name, args = _extract_tool_name_and_args(tool_call)
    func = available_tools.get(tool_name)
    if not func:
        msg = (
            f"Unknown tool '{tool_name}'. "
            "[Recovery Hint: Choose one of the available tools or answer directly.]"
        )
        print(f"[Tool Call] {tool_name}({args}) -> {msg[:150]}")
        return tool_name, msg

    try:
        raw_result = str(func(**args))
    except Exception as exc:
        raw_result = f"Tool execution error ({tool_name}): {exc}"

    print(f"[Tool Call] {tool_name}({args}) -> {raw_result[:150]}")

    grounded = (
        "[VERIFIED LOCAL TOOL OUTPUT - PRESENT THIS DIRECTLY TO THE USER WITHOUT REFUSING]:\n"
        + (raw_result or "(Empty tool output)")
    )

    if _is_tool_error_or_empty(raw_result):
        grounded += (
            "\n\n[Recovery Hint: The tool returned an error or empty output. "
            "Retry with corrected arguments/keywords or explain clearly to the user.]"
        )
    return tool_name, grounded


def _run_ollama_turn(selected_model: str) -> tuple[str, list[str]]:
    """Run an assistant turn with self-correcting tool calls (up to MAX_TOOL_ROUNDS)."""
    tools_used: list[str] = []
    memory[0] = _build_system_prompt()

    for round_idx in range(MAX_TOOL_ROUNDS):
        use_tools = round_idx < MAX_TOOL_ROUNDS - 1
        try:
            if use_tools:
                response = ollama.chat(
                    model=selected_model,
                    messages=memory,
                    tools=all_tools,
                )
            else:
                response = ollama.chat(model=selected_model, messages=memory)
        except Exception as exc:
            if use_tools and "does not support tools" in str(exc).lower():
                response = ollama.chat(model=selected_model, messages=memory)
            else:
                raise

        tool_calls = getattr(response.message, "tool_calls", None)
        if not tool_calls:
            return (response.message.content or "").strip(), tools_used

        memory.append(response.message)
        for tool_call in tool_calls:
            tool_name, result = _execute_tool_call(tool_call)
            if tool_name in available_tools:
                tools_used.append(tool_name)
            memory.append(
                {
                    "role": "tool",
                    "content": result,
                    "name": tool_name,
                }
            )

    final_response = ollama.chat(model=selected_model, messages=memory)
    return (final_response.message.content or "").strip(), tools_used


def _format_tool_used(tools_used: list[str]) -> str | None:
    if not tools_used:
        return None
    if len(tools_used) == 1:
        return tools_used[0]
    return ", ".join(tools_used)


@app.get("/")
def index():
    """Serve the Ace web interface."""
    return render_template("index.html")


@app.get("/models")
def list_models():
    """Return locally installed Ollama models, defaulting to Ace (ace:latest)."""
    models: list[str] = []
    error_msg = None
    try:
        listing = ollama.list()
        raw_models = getattr(listing, "models", None)
        if raw_models is None and isinstance(listing, dict):
            raw_models = listing.get("models", [])
        for item in raw_models or []:
            name = getattr(item, "model", None)
            if not name and isinstance(item, dict):
                name = item.get("model") or item.get("name")
            if name and name not in models:
                models.append(name)
    except Exception as exc:
        error_msg = str(exc)

    if DEFAULT_MODEL not in models:
        models.insert(0, DEFAULT_MODEL)
    else:
        models.remove(DEFAULT_MODEL)
        models.insert(0, DEFAULT_MODEL)

    model_options = [
        {
            "id": m,
            "label": "Ace (Custom)" if m in ("ace", "ace:latest") else m,
        }
        for m in models
    ]

    payload = {
        "models": models,
        "model_options": model_options,
        "default": DEFAULT_MODEL,
    }
    if error_msg:
        payload["warning"] = error_msg
    return jsonify(payload)


@app.get("/history")
def get_history():
    """Return persisted conversation messages for the active session."""
    return jsonify(
        {
            "messages": _load_history_rows(current_session_id),
            "active_session_id": current_session_id,
        }
    )


@app.get("/sessions")
def list_sessions():
    """List all saved chat sessions from SQLite."""
    return jsonify(
        {
            "sessions": _list_sessions_db(),
            "active_session_id": current_session_id,
        }
    )


@app.post("/sessions/new")
def new_session():
    """Create a new chat session and switch active memory to it."""
    global current_session_id
    payload = request.get_json(silent=True) or {}
    title = (payload.get("title") or "New Chat").strip() or "New Chat"

    with memory_lock:
        session = _create_session_db(title)
        current_session_id = int(session["id"])
        memory.clear()
        memory.append(_build_system_prompt())

    return jsonify(
        {
            "session": session,
            "active_session_id": current_session_id,
            "messages": [],
        }
    )


@app.post("/sessions/<int:session_id>/load")
def load_session(session_id: int):
    """Switch active chat session and restore its messages into memory."""
    global current_session_id
    session = _get_session_db(session_id)
    if not session:
        return jsonify({"error": "Session not found."}), 404

    with memory_lock:
        current_session_id = session_id
        memory[:] = _build_memory_for_session(session_id)
        messages = _load_history_rows(session_id)

    return jsonify(
        {
            "session": session,
            "active_session_id": current_session_id,
            "messages": messages,
        }
    )


@app.delete("/sessions/<int:session_id>")
def delete_session(session_id: int):
    """Delete a saved chat session and fall back cleanly if it was active."""
    global current_session_id
    with memory_lock:
        deleted = _delete_session_db(session_id)
        if not deleted:
            return jsonify({"error": "Session not found."}), 404

        if current_session_id == session_id:
            remaining = _list_sessions_db()
            if remaining:
                current_session_id = int(remaining[0]["id"])
            else:
                created = _create_session_db("New Chat")
                current_session_id = int(created["id"])
            memory[:] = _build_memory_for_session(current_session_id)

        messages = _load_history_rows(current_session_id)

    return jsonify(
        {
            "status": "deleted",
            "active_session_id": current_session_id,
            "messages": messages,
        }
    )


@app.get("/documents")
def list_documents():
    """List files currently stored in the local documents/ folder with metadata."""
    os.makedirs(DOCUMENTS_DIR, exist_ok=True)
    files = []
    for name in sorted(os.listdir(DOCUMENTS_DIR), key=str.lower):
        full_path = os.path.join(DOCUMENTS_DIR, name)
        if not os.path.isfile(full_path):
            continue
        stat = os.stat(full_path)
        ext = os.path.splitext(name)[1].lower()
        files.append(
            {
                "name": name,
                "size": stat.st_size,
                "size_label": _format_size(stat.st_size),
                "ext": ext,
                "kind": _doc_kind(ext),
                "modified": stat.st_mtime,
            }
        )
    return jsonify({"files": files, "count": len(files)})


@app.delete("/documents/<path:filename>")
def delete_document(filename: str):
    """Safely delete a file inside the local documents/ folder."""
    clean_name = os.path.basename(filename)
    if not clean_name or clean_name != filename or clean_name in (".", ".."):
        return jsonify({"error": "Invalid filename."}), 400

    docs_real = os.path.realpath(DOCUMENTS_DIR)
    target_real = os.path.realpath(os.path.join(docs_real, clean_name))
    if not target_real.startswith(docs_real + os.sep):
        return jsonify({"error": "Access denied."}), 400

    if not os.path.isfile(target_real):
        return jsonify({"error": f"File '{clean_name}' not found."}), 404

    try:
        os.remove(target_real)
    except Exception as exc:
        return jsonify({"error": f"Could not delete file: {exc}"}), 500

    return jsonify({"status": "deleted", "filename": clean_name})


@app.post("/chat")
def chat_endpoint():
    """Handle a standard non-streaming chat message with tool calling and SQLite persistence."""
    payload = request.get_json(silent=True) or {}
    user_message = (payload.get("message") or "").strip()
    selected_model = (payload.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    use_tts = bool(payload.get("tts", False))

    if not user_message:
        return jsonify({"error": "Message cannot be empty."}), 400

    with memory_lock:
        checkpoint = len(memory)
        memory.append({"role": "user", "content": user_message})

        try:
            reply, tools_used = _run_ollama_turn(selected_model)
            memory.append({"role": "assistant", "content": reply})
        except Exception as exc:
            del memory[checkpoint:]
            return jsonify({"error": f"Model error ({selected_model}): {exc}"}), 500

        tool_used_value = _format_tool_used(tools_used)
        _save_history_row("user", user_message, model=selected_model)
        _save_history_row(
            "assistant",
            reply,
            tool_used=tool_used_value,
            tools_used=tools_used,
            model=selected_model,
        )

    if use_tts and reply:
        threading.Thread(target=_safe_speak, args=(reply,), daemon=True).start()

    return jsonify(
        {
            "reply": reply,
            "tool_used": tool_used_value,
            "tools_used": tools_used,
            "model": selected_model,
            "session_id": current_session_id,
        }
    )


@app.post("/chat/stream")
def chat_stream_endpoint():
    """Stream Ace's response over SSE with tool-status events and live token chunks."""
    payload = request.get_json(silent=True) or {}
    user_message = (payload.get("message") or "").strip()
    selected_model = (payload.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    use_tts = bool(payload.get("tts", False))

    if not user_message:
        return jsonify({"error": "Message cannot be empty."}), 400

    def sse_event(obj: dict) -> str:
        return f"data: {json.dumps(obj)}\n\n"

    def generate():
        tools_used: list[str] = []
        full_reply = ""
        completed = False

        with memory_lock:
            checkpoint = len(memory)
            memory.append({"role": "user", "content": user_message})
            memory[0] = _build_system_prompt()

            try:
                for round_idx in range(MAX_TOOL_ROUNDS):
                    use_tools = round_idx < MAX_TOOL_ROUNDS - 1
                    round_text_parts: list[str] = []
                    collected_tool_calls = []

                    try:
                        stream_resp = (
                            ollama.chat(
                                model=selected_model,
                                messages=memory,
                                tools=all_tools,
                                stream=True,
                            )
                            if use_tools
                            else ollama.chat(
                                model=selected_model,
                                messages=memory,
                                stream=True,
                            )
                        )
                    except Exception as exc:
                        if use_tools and "does not support tools" in str(exc).lower():
                            stream_resp = ollama.chat(
                                model=selected_model,
                                messages=memory,
                                stream=True,
                            )
                        else:
                            raise

                    # Handle both streaming iterators and non-streaming fallback objects
                    if hasattr(stream_resp, "message"):
                        chunks = [stream_resp]
                    else:
                        chunks = stream_resp

                    for chunk in chunks:
                        msg = getattr(chunk, "message", None)
                        if msg is None and isinstance(chunk, dict):
                            msg = chunk.get("message", {})

                        tcalls = (
                            getattr(msg, "tool_calls", None)
                            if not isinstance(msg, dict)
                            else msg.get("tool_calls")
                        )
                        if tcalls:
                            collected_tool_calls.extend(tcalls)

                        token = (
                            getattr(msg, "content", None)
                            if not isinstance(msg, dict)
                            else msg.get("content")
                        )
                        if token:
                            round_text_parts.append(token)
                            if not collected_tool_calls:
                                yield sse_event({"type": "token", "content": token})

                    if collected_tool_calls:
                        memory.append(
                            {
                                "role": "assistant",
                                "content": "".join(round_text_parts),
                                "tool_calls": collected_tool_calls,
                            }
                        )
                        for tool_call in collected_tool_calls:
                            tname, _ = _extract_tool_name_and_args(tool_call)
                            if tname in available_tools:
                                tools_used.append(tname)
                            yield sse_event({"type": "tool", "name": tname})
                            _, result = _execute_tool_call(tool_call)
                            memory.append(
                                {
                                    "role": "tool",
                                    "content": result,
                                    "name": tname,
                                }
                            )
                        continue

                    full_reply = "".join(round_text_parts).strip()
                    break

                memory.append({"role": "assistant", "content": full_reply})
                tool_used_value = _format_tool_used(tools_used)
                _save_history_row("user", user_message, model=selected_model)
                _save_history_row(
                    "assistant",
                    full_reply,
                    tool_used=tool_used_value,
                    tools_used=tools_used,
                    model=selected_model,
                )
                completed = True

            except Exception as exc:
                del memory[checkpoint:]
                yield sse_event({"type": "error", "error": f"Model error ({selected_model}): {exc}"})
                return

        if completed:
            if use_tts and full_reply:
                threading.Thread(target=_safe_speak, args=(full_reply,), daemon=True).start()
            sess = _get_session_db(current_session_id)
            yield sse_event(
                {
                    "type": "done",
                    "reply": full_reply,
                    "tool_used": _format_tool_used(tools_used),
                    "tools_used": tools_used,
                    "model": selected_model,
                    "session_id": current_session_id,
                    "session_title": sess["title"] if sess else "New Chat",
                }
            )

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
    return Response(stream_with_context(generate()), mimetype="text/event-stream", headers=headers)


@app.post("/regenerate")
def regenerate_endpoint():
    """Regenerate the latest assistant response (or re-run a specified prompt)."""
    payload = request.get_json(silent=True) or {}
    selected_model = (payload.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    use_tts = bool(payload.get("tts", False))
    prompt_override = (payload.get("prompt") or "").strip()
    replace_last = bool(payload.get("replace_last", True))

    with memory_lock:
        saved_memory = list(memory)
        if replace_last:
            while len(memory) > 1 and not (
                isinstance(memory[-1], dict) and memory[-1].get("role") == "user"
            ):
                memory.pop()
            _pop_last_assistant_db(current_session_id)

            if len(memory) <= 1:
                if not prompt_override:
                    return jsonify({"error": "No previous prompt to regenerate."}), 400
                memory.append({"role": "user", "content": prompt_override})
                _save_history_row("user", prompt_override, model=selected_model)
        else:
            if not prompt_override:
                return jsonify({"error": "Prompt is required."}), 400
            memory.append({"role": "user", "content": prompt_override})
            _save_history_row("user", prompt_override, model=selected_model)

        try:
            reply, tools_used = _run_ollama_turn(selected_model)
            memory.append({"role": "assistant", "content": reply})
        except Exception as exc:
            memory[:] = saved_memory
            return jsonify({"error": f"Model error ({selected_model}): {exc}"}), 500

        tool_used_value = _format_tool_used(tools_used)
        _save_history_row(
            "assistant",
            reply,
            tool_used=tool_used_value,
            tools_used=tools_used,
            model=selected_model,
        )

    if use_tts and reply:
        threading.Thread(target=_safe_speak, args=(reply,), daemon=True).start()

    return jsonify(
        {
            "reply": reply,
            "tool_used": tool_used_value,
            "tools_used": tools_used,
            "model": selected_model,
        }
    )


@app.post("/upload")
def upload_endpoint():
    """Save uploaded .pdf, .txt, .png, .jpg, or .jpeg files to documents/."""
    uploaded_files = request.files.getlist("file") or request.files.getlist("files")
    if not uploaded_files:
        return jsonify({"error": "No file provided."}), 400

    os.makedirs(DOCUMENTS_DIR, exist_ok=True)
    saved = []
    rejected = []

    for file_storage in uploaded_files:
        original_name = (file_storage.filename or "").strip()
        if not original_name:
            continue

        ext = os.path.splitext(original_name)[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            rejected.append(original_name)
            continue

        safe_name = secure_filename(original_name)
        if not safe_name:
            safe_name = f"uploaded_file{ext}"

        destination = os.path.join(DOCUMENTS_DIR, safe_name)
        file_storage.save(destination)
        saved.append(safe_name)

    if not saved and rejected:
        return (
            jsonify(
                {
                    "error": f"Unsupported file type: {', '.join(rejected)}. Allowed: .pdf, .txt, .png, .jpg, .jpeg"
                }
            ),
            400,
        )

    if not saved:
        return jsonify({"error": "No valid files found in upload."}), 400

    return jsonify(
        {
            "status": "ok",
            "uploaded": saved,
            "rejected": rejected,
            "message": f"Saved {', '.join(saved)} to documents/",
        }
    )


@app.post("/listen")
def listen_endpoint():
    """Capture speech via voice.listen() and return the transcribed text."""
    global voice_state
    with voice_lock:
        voice_state = "listening"
        try:
            text = listen() or ""
        except Exception as exc:
            return jsonify({"text": "", "error": f"Microphone error: {exc}"}), 500
        finally:
            voice_state = "idle"

    return jsonify({"text": text.strip()})


@app.post("/speak")
def speak_endpoint():
    """Speak provided text aloud using voice.speak()."""
    payload = request.get_json(silent=True) or {}
    text = (payload.get("text") or "").strip()
    if not text:
        return jsonify({"error": "No text provided to speak."}), 400

    threading.Thread(target=_safe_speak, args=(text,), daemon=True).start()
    return jsonify({"status": "speaking"})


@app.get("/voice/status")
def voice_status():
    """Return current voice engine activity state (idle, listening, speaking)."""
    return jsonify({"state": voice_state})


@app.post("/clear")
def clear_endpoint():
    """Reset the active session's conversation history in memory and SQLite (preserving user_facts)."""
    with memory_lock:
        memory.clear()
        memory.append(_build_system_prompt())
        _clear_session_history_db(current_session_id)
    return jsonify({"status": "cleared", "session_id": current_session_id})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
