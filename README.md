# Ace — Local-First Multimodal AI Agent

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.1.0-000000?style=for-the-badge&logo=flask&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-ace%3Alatest%20%2B%20llava-2563EB?style=for-the-badge)
![WebGL2](https://img.shields.io/badge/WebGL2-GLSL%20Shaders-990000?style=for-the-badge&logo=webgl&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Persistent%20Memory-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![RAG](https://img.shields.io/badge/RAG-Chunked%20PDF%20Search-059669?style=for-the-badge)

**Ace** is a private, local-first multimodal AI assistant built on **Python Flask**, **Ollama** (`ace:latest` custom `Modelfile` + `llava` vision), **SQLite**, and a zero-dependency **HTML5 / CSS3 / Vanilla JS + WebGL2** glassmorphic web interface. It brings together document RAG, local vision analysis, sandboxed Python execution, SQLite persistence, and voice I/O in a fast, distraction-free workspace—without requiring cloud LLM API keys.

---

## Key Highlights

- **100% Local-First Privacy**: Inference, document indexing, image analysis, long-term memory, and offline TTS (`pyttsx3`) run directly on your machine.
- **Zero Mandatory Cloud API Keys**: Chat, vision, RAG, code execution, calculator, and database tools operate without paid external LLM APIs.
- **Custom Ollama `Modelfile` (`ace:latest`)**: Built from `llama3.2` with tuned decoding (`temperature 0.4`, `top_p 0.9`, `num_ctx 8192`) and a Windows-aware, tool-grounded system persona.
- **Hardened LLM Tool Calling**: Every tool accepts flexible `**kwargs` aliases (preventing small-model `TypeError` failures), executes inside a multi-round self-correcting loop with `[Recovery Hint]` retries, and wraps results in anti-refusal grounding headers.
- **Custom WebGL2 Glassmorphic UI**: Features a full-screen multi-pass bloom `LineSpiral` GLSL shader background (`static/js/line-spiral.js`) behind translucent `backdrop-filter: blur(12px)` surfaces, with real-time SSE token streaming.

---

## System Architecture

```text
+-------------------------------------------------------------------+
|  Browser UI (templates/index.html)                                |
|  - WebGL2 LineSpiral Shader (static/js/line-spiral.js)            |
|  - SSE Streaming Client, Slash Commands (/), Chats & Docs Drawers |
+---------------------------------+---------------------------------+
                                  | HTTP / SSE / Multipart Upload
                                  v
+-------------------------------------------------------------------+
|  Flask Backend (server.py)                                        |
|  - POST /chat/stream & /chat  (Self-correcting tool loop <=3 rnds)|
|  - GET/POST/DELETE /sessions  (Multi-session chat management)     |
|  - GET/POST/DELETE /documents (Knowledge base upload & cleanup)   |
|  - POST /listen, /speak, GET /voice/status                        |
+--------+------------------------+-----------------------+---------+
         |                        |                       |
         v                        v                       v
+-----------------+    +--------------------+    +------------------+
| Ollama Local    |    | 9 Hardened Tools   |    | SQLite           |
| - ace:latest    |    | (tools.py)         |    | (agent_data.db)  |
| - llava:latest  |    | - Chunked PDF RAG  |    | - sessions       |
| - any installed |    | - AST Math, Python |    | - chat_history   |
|   local model   |    | - Vision OCR/LLaVA |    | - user_facts     |
+-----------------+    +--------------------+    +------------------+
```

### How the Components Interact
1. **Flask Backend (`server.py`)**: Serves the UI, streams responses word-by-word via Server-Sent Events (`POST /chat/stream`), manages model switching (`GET /models`), handles document uploads/deletions, and coordinates `voice.py` (`listen()` and `speak()`) safely across threads with Windows COM initialization.
2. **SQLite Persistence (`agent_data.db`)**:
   - `sessions`: Tracks named conversation threads (`GET /sessions`, `POST /sessions/new`, `POST /sessions/<id>/load`, `DELETE /sessions/<id>`).
   - `chat_history`: Stores per-session user/assistant messages, invoked tool badges, and model names so sessions restore cleanly across browser refreshes and server restarts.
   - `user_facts`: Stores permanent user notes and preferences saved by `remember_fact()`, automatically injected into Ace's dynamic system prompt even after clearing chat history.
3. **Self-Correcting Tool-Calling Loop**: Supports up to 3 tool-calling rounds per turn. Arguments are safely normalized (`dict` or JSON string), tool outputs are logged (`[Tool Call]`) and wrapped in `[VERIFIED LOCAL TOOL OUTPUT - PRESENT THIS DIRECTLY TO THE USER WITHOUT REFUSING]`, and empty/error outputs append a `[Recovery Hint]` so Ace can retry with corrected arguments.
4. **Chunked PDF RAG & LLaVA Vision Pipeline (`tools.py`)**: `search_documents()` resolves partial/case-insensitive filenames, filters generic stop-words, switches automatically between 4,500-character document overview mode and 600-character overlapping (100-char overlap) keyword-scored chunk retrieval, and falls back to Vision OCR (`fitz`/`pypdfium2` + `llava`) or an explicit scanned-PDF diagnostic if a PDF has zero selectable text.
5. **Voice I/O (`voice.py`)**: Provides `listen()` (microphone speech-to-text via `SpeechRecognition` + `pyaudio`) and `speak()` (offline text-to-speech via `pyttsx3`), synchronized with a live audio-waveform status indicator in the UI.

---

## All 9 Built-In Tools (`tools.py`)

| # | Tool Name | Capability & Hardening |
|---|-----------|------------------------|
| 1 | `calculator` | **Safe AST Calculator** — Evaluates `+`, `-`, `*`, `/`, `//`, `%`, `**`, unary `+`/`-`, and parentheses without `eval()`; accepts `expression`, `expr`, `formula`, `math`, or `query`. |
| 2 | `search_documents` | **Chunked & Summary PDF/TXT RAG** — Direct/fuzzy filename matching, stop-word filtering, 4,500-char summary mode, 600-char overlapping (100-char) top-4 chunk scoring, and scanned-PDF fallback. |
| 3 | `analyze_image` | **LLaVA Vision Analyzer** — Inspects `.png`, `.jpg`, `.jpeg`, and `.webp` images in `documents/` via local `llava`, with partial filename resolution and automatic fallback to the latest image. |
| 4 | `get_weather` | **Live Weather** — Fetches current conditions, temperature, feels-like, and humidity from `wttr.in` with proper `User-Agent` headers and timeout handling (defaults to `Chennai`). |
| 5 | `open_file` | **Fuzzy File Opener** — Resolves exact, case-insensitive, or partial filenames inside `documents/` or the project root and opens them natively on Windows (`os.startfile`). |
| 6 | `run_python` | **Subprocess Python Executor** — Executes Python snippets in an isolated `sys.executable` subprocess with a 10-second timeout, returning `stdout` and `stderr` cleanly. |
| 7 | `query_database` | **Protected SQLite Query Engine** — Runs SQL queries against `agent_data.db` with formatted row/column output while blocking mutating operations on internal `chat_history`, `sessions`, and `user_facts` tables. |
| 8 | `internet_search` | **DuckDuckGo Web Search** — Queries DuckDuckGo (`ddgs`) and returns the top 4 titles, snippets, and source URLs. |
| 9 | `remember_fact` | **Persistent Fact Memory** — Permanently saves user preferences and important notes into the `user_facts` SQLite table so Ace recalls them across sessions and `/clear`. |

---

## UI & UX Features

- **WebGL2 `LineSpiral` Background (`static/js/line-spiral.js`, `static/css/line-spiral.css`)**: Full-screen multi-pass bloom GLSL shader reacting to pointer movement and window clicks, pausing automatically when `document.hidden` is true and respecting `prefers-reduced-motion`.
- **Bright & Dark Theme Persistence**: Crisp `#f8fafc` / `#2563eb` light mode and deep `#0b1120` / `#3b82f6` dark mode saved in `localStorage`, dynamically updating both CSS tokens and `LineSpiral` shader palettes.
- **Real-Time SSE Streaming & Tool Pills**: Live token-by-token rendering with smooth auto-scroll, inline `Used tool: <name>` badges, fenced code blocks with one-click Copy, and hover message actions (`Copy`, `Read Aloud`, `Regenerate`).
- **Power-User Drawers**:
  - `💬 Chats` slide-over drawer to create, switch, and delete persistent SQLite chat sessions.
  - `📁 Docs` slide-over drawer showing uploaded files, size badges, one-click `Summarize` / `Analyze Image` actions, and file deletion.
- **Slash (`/`) Command Palette**: Type `/` in the composer to autocomplete `/calc`, `/weather`, `/docs`, `/image`, `/python`, `/db`, `/web`, `/open`, and `/remember` with keyboard navigation.
- **Drag-and-Drop Uploads, Voice & Export**: Drop `.pdf`, `.txt`, `.png`, `.jpg`, `.jpeg` files anywhere to save into `documents/`, trigger mic input or TTS playback with a live blue audio-wave pill, and download conversations via `⬇️ Export .md`.

---

## Local Installation & Setup Guide

### Prerequisites
- **Python 3.10+** (tested on Windows with Python 3.10–3.13)
- **[Ollama](https://ollama.com/)** installed and running locally

### 1. Pull Required Ollama Models
```powershell
ollama pull llama3.2
ollama pull llava
```

### 2. Build the Custom `ace:latest` Model
From the project root:
```powershell
ollama create ace -f Modelfile
```
Verify both `ace:latest` and `llava:latest` are listed:
```powershell
ollama list
```

### 3. Install Python Dependencies
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
*(Note: On Windows, if `pyaudio` requires prebuilt wheels for your Python version, install `pipwin` or use Python 3.10–3.12.)*

### 4. Launch Ace
```powershell
python server.py
```
Open **[http://127.0.0.1:5000](http://127.0.0.1:5000)** in your browser.

---

## Project Structure

```text
AI-Agent/
├── Modelfile                   # Custom Ollama configuration for ace:latest
├── server.py                   # Flask app, SSE streaming, SQLite sessions, tool loop
├── tools.py                    # 9 hardened local tools (RAG, AST math, vision, SQL, etc.)
├── voice.py                    # SpeechRecognition listen() and pyttsx3 offline speak()
├── app.py                      # Legacy CLI text/voice entrypoint
├── memory.py                   # Minimal Ollama chat memory reference script
├── requirements.txt            # Pinned Python dependencies
├── .gitignore                  # Ignores venv, caches, SQLite DB, and personal documents
├── documents/
│   └── .gitkeep                # Preserves local documents/ directory in Git
├── static/
│   ├── css/line-spiral.css     # Fixed full-screen WebGL2 background layering
│   └── js/line-spiral.js       # Vanilla JS WebGL2 LineSpiral multi-pass bloom shader
└── templates/
    └── index.html              # Responsive glassmorphic UI with SSE streaming & drawers
```

---

## Portfolio & Resume Bullet Points

Copy and adapt these directly for your resume or portfolio showcase:

- **Architected Ace, a 100% local-first multimodal AI assistant** using Python Flask, SQLite, and a custom Ollama `Modelfile` (`llama3.2` + `llava`), delivering SSE token streaming, multi-session persistence, and permanent long-term user fact memory with zero external LLM API dependencies.
- **Engineered a hardened 9-tool agent runtime** featuring an AST-based math evaluator, isolated Python subprocess execution, table-protected SQLite querying, flexible `**kwargs` alias resolution, and a 3-round self-correcting tool loop with anti-refusal output grounding.
- **Built an adaptive local RAG & Vision pipeline** combining normalized filename matching, stop-word filtering, 600-character overlapping PDF/TXT chunk scoring, and Vision OCR fallback (`llava`) for scanned documents.
- **Designed a zero-build, glassmorphic frontend** in vanilla HTML5/CSS3/JS featuring a custom multi-pass WebGL2 GLSL shader background (`LineSpiral`), light/dark theme persistence, slash-command autocomplete, drag-and-drop document management, and live voice I/O indicators.
