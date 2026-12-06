"""Semantic + rule-hybrid Intent Classifier for Ace Supervisor pipeline."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from memory.semantic import cosine_similarity, embed_text


@dataclass
class IntentResult:
    intent: str
    complexity: str  # "simple" | "complex"
    worker_name: str
    model_task_type: str
    fast_tool: str | None = None
    fast_args: dict[str, Any] | None = None
    logical_agent: str = ""
    confidence: float = 0.85

    def __post_init__(self) -> None:
        if not self.logical_agent:
            self.logical_agent = self.worker_name


_INTENT_PROTOTYPES: dict[str, dict[str, Any]] = {
    "weather": {
        "worker": "ResearchAgent",
        "logical": "WeatherAgent",
        "model_task": "fast_chat",
        "tool": "get_weather",
        "exemplars": (
            "What is Chennai weather today?",
            "Check current weather and temperature in London",
            "Is it raining outside right now? Forecast humidity",
            "Tell me the climate and weather report for Mumbai",
        ),
    },
    "workspace_intel": {
        "worker": "CodingAgent",
        "logical": "WorkspaceAgent",
        "model_task": "coding",
        "tool": "workspace_indexer",
        "exemplars": (
            "Show project tree and folder structure",
            "Show project structure and files in this repository",
            "Show dependency graph of modules and imports",
            "Where is health_check implemented? Which file creates the database?",
            "Refresh project index and show what imports requests",
        ),
    },
    "document_rag": {
        "worker": "DocumentAgent",
        "logical": "DocumentAgent",
        "model_task": "summarization",
        "tool": "search_documents",
        "exemplars": (
            "Summarize PDF file and explain main concepts",
            "Search my uploaded documents and lecture notes",
            "Give 2 mark and 10 mark exam questions from PDF",
            "Read the docx or txt file in documents folder",
        ),
    },
    "coding": {
        "worker": "CodingAgent",
        "logical": "CodingAgent",
        "model_task": "coding",
        "tool": None,
        "exemplars": (
            "Write Python code to sort a list cleanly",
            "Debug and refactor this Flask API endpoint function",
            "Explain how class AgentManager works in codebase",
            "Implement binary search or algorithm in Python",
        ),
    },
    "python_exec": {
        "worker": "PythonAgent",
        "logical": "PythonAgent",
        "model_task": "coding",
        "tool": "run_python",
        "exemplars": (
            "Run Python snippet to compute fibonacci numbers",
            "Execute Python script and show stdout output",
            "Evaluate Python calculation using matplotlib or numpy",
        ),
    },
    "memory": {
        "worker": "MemoryAgent",
        "logical": "MemoryAgent",
        "model_task": "fast_chat",
        "tool": None,
        "exemplars": (
            "What did I ask yesterday in previous chats?",
            "Recall what we discussed earlier in history",
            "Remember this fact and my coding preference permanently",
            "What preferences or facts do you remember about me?",
        ),
    },
    "database": {
        "worker": "DatabaseAgent",
        "logical": "DatabaseAgent",
        "model_task": "coding",
        "tool": "query_database",
        "exemplars": (
            "Query SQLite database tables and rows",
            "Run SQL SELECT statement on agent_data.db",
        ),
    },
    "vision": {
        "worker": "VisionAgent",
        "logical": "VisionAgent",
        "model_task": "vision",
        "tool": "analyze_image",
        "exemplars": (
            "Analyze the attached image or screenshot photo",
            "Describe what is shown in this picture or diagram",
        ),
    },
    "web_search": {
        "worker": "ResearchAgent",
        "logical": "ResearchAgent",
        "model_task": "summarization",
        "tool": "internet_search",
        "exemplars": (
            "Search the internet for latest news and current events",
            "Who is the current Chief Minister or Prime Minister today?",
            "Latest stock price match score election results flight status",
        ),
    },
    "general_chat": {
        "worker": "MemoryAgent",
        "logical": "ChatAgent",
        "model_task": "fast_chat",
        "tool": None,
        "exemplars": (
            "Hello how are you doing today?",
            "Explain binary trees conceptually in computer science",
            "Thanks for helping me understand this concept",
        ),
    },
}


class IntentClassifier:
    """Classifies requests via fast structural paths + vector semantic intent matching."""

    def __init__(self) -> None:
        self._proto_vecs: dict[str, list[list[float]]] = {
            intent: [embed_text(ex) for ex in spec["exemplars"]]
            for intent, spec in _INTENT_PROTOTYPES.items()
        }

    def _semantic_match(self, msg: str) -> tuple[str, float]:
        q_vec = embed_text(msg)
        best_intent = "general_chat"
        best_score = 0.0
        for intent, vecs in self._proto_vecs.items():
            # Top exemplar score + mean top-2 boost for smooth semantic robustness
            sims = sorted((cosine_similarity(q_vec, v) for v in vecs), reverse=True)
            score = (0.7 * sims[0]) + (0.3 * (sims[1] if len(sims) > 1 else sims[0]))
            if score > best_score:
                best_score = score
                best_intent = intent
        return best_intent, round(best_score, 4)

    @staticmethod
    def _extract_city(msg: str) -> str:
        m = re.search(
            r"(?:weather|temperature|forecast)\s+(?:in|at|for|of)\s+([a-zA-Z\s,.-]{2,40})",
            msg,
            re.IGNORECASE,
        )
        if m:
            return m.group(1).strip(" ?.!,").split(" today")[0].split(" right now")[0].strip() or "Chennai"
        m2 = re.match(r"^([a-zA-Z\s,.-]{2,30})\s+weather\b", msg.strip(), re.IGNORECASE)
        if m2 and m2.group(1).strip().lower() not in {"what", "is", "the", "current", "live", "check"}:
            return m2.group(1).strip()
        words = [w.strip("?.,!") for w in msg.split() if w.strip("?.,!").isalpha()]
        stop = {"what", "is", "the", "current", "live", "weather", "in", "at", "for", "of", "today", "check", "tell", "me", "temperature"}
        candidates = [w for w in words if w.lower() not in stop and len(w) >= 3]
        return " ".join(candidates[:2]) if candidates else "Chennai"

    def classify(self, message: str, attached_path: str = "") -> IntentResult:
        msg = (message or "").strip()
        lower = msg.lower()

        # 1. Inline attachment
        if attached_path and os.path.isfile(attached_path):
            ext = os.path.splitext(attached_path)[1].lower()
            if ext in {".png", ".jpg", ".jpeg", ".webp"}:
                return IntentResult(
                    intent="vision",
                    complexity="simple",
                    worker_name="VisionAgent",
                    model_task_type="vision",
                    fast_tool="analyze_image",
                    fast_args={
                        "image_path": attached_path,
                        "question": msg or "Describe and analyze this attached image in detail.",
                    },
                    logical_agent="VisionAgent",
                    confidence=0.98,
                )
            if ext in {".pdf", ".txt", ".docx"}:
                return IntentResult(
                    intent="document_rag",
                    complexity="simple",
                    worker_name="DocumentAgent",
                    model_task_type="summarization",
                    fast_tool="search_documents",
                    fast_args={"query": msg or "summary", "file_path": attached_path},
                    logical_agent="DocumentAgent",
                    confidence=0.98,
                )

        # 2. Explicit slash commands
        slash_m = re.match(
            r"^(/calc|/weather|/web|/docs|/image|/python|/db|/open|/remember|/imagine|/video|/time|/currency|/build)\b\s*(.*)$",
            msg,
            re.IGNORECASE | re.DOTALL,
        )
        if slash_m:
            cmd = slash_m.group(1).lower()
            rest = slash_m.group(2).strip()
            mapping: dict[str, tuple[str, str, str, str, str, dict[str, Any]]] = {
                "/calc": ("math", "PythonAgent", "PythonAgent", "fast_chat", "calculator", {"expression": rest}),
                "/weather": ("weather", "ResearchAgent", "WeatherAgent", "fast_chat", "get_weather", {"city": rest or "Chennai"}),
                "/web": ("web_search", "ResearchAgent", "ResearchAgent", "summarization", "internet_search", {"query": rest}),
                "/docs": ("document_rag", "DocumentAgent", "DocumentAgent", "summarization", "search_documents", {"query": rest or "summary"}),
                "/image": ("vision", "VisionAgent", "VisionAgent", "vision", "analyze_image", {"question": rest or "Describe this image in detail."}),
                "/python": ("python_exec", "PythonAgent", "PythonAgent", "coding", "run_python", {"code": rest}),
                "/db": ("database", "DatabaseAgent", "DatabaseAgent", "coding", "query_database", {"sql_query": rest}),
                "/open": ("document_rag", "DocumentAgent", "DocumentAgent", "fast_chat", "open_file", {"filename": rest}),
                "/remember": ("memory", "MemoryAgent", "MemoryAgent", "fast_chat", "remember_fact", {"fact": rest}),
                "/imagine": ("media_gen", "VisionAgent", "VisionAgent", "fast_chat", "generate_image", {"prompt": rest}),
                "/video": ("media_gen", "VisionAgent", "VisionAgent", "fast_chat", "generate_video", {"prompt": rest}),
                "/time": ("datetime", "ResearchAgent", "ClockAgent", "fast_chat", "get_current_datetime", {"query": rest or msg}),
                "/currency": ("currency", "ResearchAgent", "ResearchAgent", "fast_chat", "get_currency_rate", {"query": rest or msg}),
                "/build": ("autonomous_build", "CodingAgent", "AutonomousEngineer", "coding", "autonomous_build", {"goal": rest or msg}),
            }
            intent, worker, logical, mtype, tool, args = mapping[cmd]
            return IntentResult(intent, "simple", worker, mtype, tool, args, logical_agent=logical, confidence=0.99)

        # 3. Multi-step complexity guard & explicit media/tool mentions
        is_compound = (
            any(k in lower for k in (" and then ", "step by step", "compare ", "analyze and ", "plan "))
            or len(msg) > 220
            or (sum(1 for kw in ("search", "calculate", "python", "database", "document", "image", "remember") if kw in lower) >= 2)
        )
        mention_rules = [
            (r"^(?:please\s+)?use\s+(?:the\s+)?calculator(?:\s+tool)?(?:\s+for|\s+to\s+compute|\s*:)?\s*(.+)$", "math", "PythonAgent", "PythonAgent", "fast_chat", "calculator", "expression"),
            (r"^(?:please\s+)?use\s+(?:the\s+)?(?:internet\s+|web\s+)?search(?:\s+tool)?(?:\s+for|\s*:)?\s*(.+)$", "web_search", "ResearchAgent", "ResearchAgent", "summarization", "internet_search", "query"),
            (r"^(?:search\s+(?:the\s+)?(?:web|internet|online)\s+(?:for|about)\s+)(.+)$", "web_search", "ResearchAgent", "ResearchAgent", "summarization", "internet_search", "query"),
            (r"^(?:please\s+)?use\s+(?:the\s+)?weather(?:\s+tool)?(?:\s+for|\s+in|\s*:)?\s*(.+)$", "weather", "ResearchAgent", "WeatherAgent", "fast_chat", "get_weather", "city"),
            (r"^(?:please\s+)?use\s+(?:the\s+)?(?:docs|search_documents)(?:\s+tool)?(?:\s+for|\s*:)?\s*(.+)$", "document_rag", "DocumentAgent", "DocumentAgent", "summarization", "search_documents", "query"),
            (r"^(?:please\s+)?(?:generate|create|draw|make)\s+(?:an?\s+)?image\s+(?:of\s+)?(.+)$", "media_gen", "VisionAgent", "VisionAgent", "fast_chat", "generate_image", "prompt"),
            (r"^(?:please\s+)?(?:generate|create|make)\s+(?:a\s+)?video\s+(?:of\s+)?(.+)$", "media_gen", "VisionAgent", "VisionAgent", "fast_chat", "generate_video", "prompt"),
        ]
        if not is_compound:
            for pat, intent, worker, logical, mtype, tool, key in mention_rules:
                m = re.match(pat, msg, re.IGNORECASE | re.DOTALL)
                if m:
                    val = m.group(1).strip().rstrip("?.")
                    if val:
                        return IntentResult(intent, "simple", worker, mtype, tool, {key: val}, logical_agent=logical, confidence=0.96)

        py_m = re.match(r"^(?:please\s+)?use\s+python\s*:\s*(.+)$", msg, re.IGNORECASE | re.DOTALL)
        if py_m:
            return IntentResult("python_exec", "simple", "PythonAgent", "coding", "run_python", {"code": py_m.group(1).strip()}, logical_agent="PythonAgent", confidence=0.97)

        # 4. Pure math & percentage expressions
        pct_m = re.match(r"^(?:what\s+is\s+|calculate\s+|compute\s+)?(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)\s*[?.!]*$", lower)
        if pct_m:
            expr = f"({pct_m.group(1)} / 100) * {pct_m.group(2)}"
            return IntentResult("math", "simple", "PythonAgent", "fast_chat", "calculator", {"expression": expr}, logical_agent="PythonAgent", confidence=0.98)

        math_candidate = re.sub(r"^(?:calculate|compute|evaluate|solve|what\s+is)\s+", "", msg, flags=re.IGNORECASE).strip().rstrip("?=").strip()
        if (
            math_candidate
            and re.fullmatch(r"[\d\s+\-*/%().]+", math_candidate)
            and re.search(r"\d", math_candidate)
            and re.search(r"[+\-*/%]", math_candidate)
        ):
            return IntentResult("math", "simple", "PythonAgent", "fast_chat", "calculator", {"expression": math_candidate}, logical_agent="PythonAgent", confidence=0.98)

        # 5. High-precision structural workspace / memory / datetime / currency detection
        complexity = "complex" if is_compound else "simple"
        if any(
            p in lower
            for p in (
                "create a flask blog", "flask blog website", "build a portfolio",
                "create a rest api", "generate react dashboard", "build inventory system",
            )
        ):
            return IntentResult("autonomous_build", "complex", "CodingAgent", "coding", "autonomous_build", {"goal": msg}, logical_agent="AutonomousEngineer", confidence=0.97)

        if any(
            p in lower
            for p in (
                "project tree", "project structure", "show structure", "folder structure",
                "directory tree", "where is ", "which file ", "what imports ",
                "dependency graph", "project graph", "refresh index", "reindex project",
            )
        ):
            return IntentResult("workspace_intel", "simple", "CodingAgent", "coding", logical_agent="WorkspaceAgent", confidence=0.95)

        if any(p in lower for p in ("what did i ask", "asked yesterday", "yesterday's chat", "previous question", "remember about me", "my preference")):
            return IntentResult("memory", "simple", "MemoryAgent", "fast_chat", logical_agent="MemoryAgent", confidence=0.94)

        if re.search(r"\b(?:what(?:'s| is)\s+(?:the\s+)?(?:current\s+|today'?s\s+)?(?:date|time)|today'?s\s+date|what\s+time\s+is\s+it)\b", lower):
            return IntentResult("datetime", "simple", "ResearchAgent", "fast_chat", "get_current_datetime", {"query": msg}, logical_agent="ResearchAgent", confidence=0.97)

        if any(k in lower for k in ("exchange rate", "currency", "usd to inr", "inr to usd", "eur to usd", "dollar to rupee")):
            return IntentResult("currency", "simple", "ResearchAgent", "fast_chat", "get_currency_rate", {"query": msg}, logical_agent="ResearchAgent", confidence=0.95)

        if not is_compound and any(k in lower for k in ("weather", "temperature", "forecast", "humidity", "raining")):
            return IntentResult(
                "weather",
                "simple",
                "ResearchAgent",
                "fast_chat",
                "get_weather",
                {"city": self._extract_city(msg)},
                logical_agent="WeatherAgent",
                confidence=0.95,
            )

        if any(
            k in lower
            for k in (
                "code", "python", "function", "class ", "refactor", "debug", "unit test",
                "script", "algorithm", "endpoint", "server.py", "ast", "router", "verifier",
                "embedding", "cosine_similarity", "fibonacci",
            )
        ):
            target_intent = "python_exec" if ("run python" in lower or "execute python" in lower or "snippet" in lower) else "coding"
            target_worker = "PythonAgent" if target_intent == "python_exec" else "CodingAgent"
            return IntentResult(target_intent, complexity, target_worker, "coding", logical_agent=target_worker, confidence=0.90)

        if any(k in lower for k in ("sql", "sqlite", "database", "query_database", "table")):
            return IntentResult("database", complexity, "DatabaseAgent", "coding", logical_agent="DatabaseAgent", confidence=0.88)

        # 6. Semantic Intent Detection (vector similarity over curated exemplars)
        sem_intent, sem_score = self._semantic_match(msg)
        if not is_compound and sem_score >= 0.36 and sem_intent not in ("general_chat", "weather"):
            spec = _INTENT_PROTOTYPES[sem_intent]
            fast_tool = None
            fast_args = None
            if sem_intent == "document_rag" and ("summarize" in lower or "pdf" in lower):
                fast_tool = "search_documents"
                fast_args = {"query": msg}
            return IntentResult(
                intent=sem_intent,
                complexity=complexity,
                worker_name=spec["worker"],
                model_task_type=spec["model_task"],
                fast_tool=fast_tool,
                fast_args=fast_args,
                logical_agent=spec["logical"],
                confidence=max(0.68, min(0.95, 0.5 + sem_score)),
            )

        # 7. Broad keyword backup when compound or short prompt fell below semantic threshold
        if any(k in lower for k in ("code", "function", "class", "refactor", "bug", "server.py", "endpoint", "write python")):
            return IntentResult("coding", complexity, "CodingAgent", "coding", logical_agent="CodingAgent", confidence=0.82)
        if any(k in lower for k in ("pdf", "document", "notes", "exam", "summarize", "2 mark", "10 mark", "syllabus")):
            return IntentResult("document_rag", complexity, "DocumentAgent", "summarization", logical_agent="DocumentAgent", confidence=0.84)
        if any(k in lower for k in ("screenshot", "picture", "photo", "diagram in", "analyze image")):
            return IntentResult("vision", complexity, "VisionAgent", "vision", logical_agent="VisionAgent", confidence=0.82)
        if any(k in lower for k in ("sql", "sqlite", "database", "table")):
            return IntentResult("database", complexity, "DatabaseAgent", "coding", logical_agent="DatabaseAgent", confidence=0.82)
        if any(k in lower for k in ("python", "script", "fibonacci", "plot")):
            return IntentResult("python_exec", complexity, "PythonAgent", "coding", logical_agent="PythonAgent", confidence=0.82)
        if any(k in lower for k in ("remember", "don't forget", "fact about me")):
            return IntentResult("memory", "simple", "MemoryAgent", "fast_chat", logical_agent="MemoryAgent", confidence=0.85)
        if any(k in lower for k in ("browse", "open url", "website", "fetch page")):
            return IntentResult("browser", complexity, "BrowserAgent", "summarization", logical_agent="BrowserAgent", confidence=0.80)
        if any(k in lower for k in ("latest", "news", "web", "internet", "search online", "current price")):
            return IntentResult("web_search", complexity, "ResearchAgent", "summarization", logical_agent="ResearchAgent", confidence=0.82)

        return IntentResult(
            "general_chat",
            complexity,
            "ResearchAgent" if is_complex_hint(msg, complexity) else "MemoryAgent",
            "reasoning" if is_complex_hint(msg, complexity) else "fast_chat",
            logical_agent="ResearchAgent" if is_complex_hint(msg, complexity) else "MemoryAgent",
            confidence=0.72,
        )


def is_complex_hint(msg: str, complexity: str) -> bool:
    return complexity == "complex" or len(msg) > 160
