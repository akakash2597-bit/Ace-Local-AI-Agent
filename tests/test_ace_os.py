"""Comprehensive pytest suite verifying Ace AI OS architecture, accuracy, reliability, and regressions."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest.mock as mock

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
import tools
from planner.reflector import SelfReflector
from tools.base import TOOL_UNAVAILABLE_MESSAGE


@pytest.fixture
def client():
    return server.app.test_client()


def test_startup_under_two_seconds():
    assert server.container.telemetry.startup_duration_ms < 2000.0


def test_all_ui_and_static_routes(client):
    for route in (
        "/",
        "/static/css/line-spiral.css",
        "/static/css/app.css",
        "/static/css/timeline.css",
        "/static/js/line-spiral.js",
        "/static/js/timeline.js",
        "/static/js/task_dashboard.js",
        "/static/js/app.js",
        "/static/js/dashboard.js",
        "/static/img/ak-logo.svg",
    ):
        r = client.get(route)
        assert r.status_code == 200, route
        r.close()


def test_health_monitor_and_metrics(client):
    with mock.patch("core.health.ollama.list", side_effect=ConnectionError("Ollama down")):
        h_off = client.get("/health").get_json()
        assert h_off["overall_status"] == "Offline"
        assert h_off["components"]["ollama"]["status"] == "Offline"

    with mock.patch("core.health.ollama.list", return_value={"models": [{"model": "ace:latest"}, {"model": "qwen2.5:3b"}, {"model": "moondream:latest"}]}):
        h = client.get("/health").get_json()
        assert h["active_model"] == "ace:latest"
        assert h["workers_active"] == 8
        assert h["plugins_loaded"] >= 1
        assert "database" in h["components"]
        assert "weather_tool" in h["components"]
        assert "search_tool" in h["components"]
        assert "workspace_index" in h["components"]
        assert "embedding_db" in h["components"]

    m = client.get("/models").get_json()
    assert m["default"] == "ace:latest"
    assert "coding" in m["routing"] and "vision" in m["routing"]

    met = client.get("/api/metrics").get_json()
    assert "ram_percent" in met and "cpu_percent" in met and "embeddings" in met["caches"]


def test_dynamic_knowledge_router_live_vs_static():
    kr = server.container.knowledge_router
    live_cases = [
        ("Who is the current Chief Minister of Tamil Nadu?", "government", "internet_search"),
        ("What is the weather in Chennai?", "weather", "get_weather"),
        ("Check NIFTY stock price today", "stocks", "internet_search"),
        ("Latest news in world today", "news", "internet_search"),
        ("IPL cricket live score today", "sports", "internet_search"),
        ("India election results", "elections", "internet_search"),
        ("Check flight status AI 102", "flights", "internet_search"),
        ("USD to INR exchange rate", "currency", "get_currency_rate"),
        ("What is the current date and time?", "datetime", "get_current_datetime"),
    ]
    for prompt, cat, tool in live_cases:
        route = kr.classify(prompt)
        assert route.knowledge_mode == "LIVE_KNOWLEDGE", prompt
        assert route.live_category == cat, prompt
        assert route.forced_tool == tool, prompt

    assert kr.classify("Explain binary search algorithm").knowledge_mode == "STATIC_KNOWLEDGE"
    assert kr.classify("25 * 48").knowledge_mode == "STATIC_KNOWLEDGE"


def test_empty_response_prevention_and_tool_fallback():
    c = server.container
    mem = [c.supervisor.build_system_prompt()]

    class FakeDDGS:
        def text(self, q, max_results=4):
            return [{"title": "Chennai Weather", "href": "https://example.org", "body": "Sunny 31C in Chennai."}]

    # Weather failure -> retry once -> fallback to internet_search
    with mock.patch("tools.requests.get", side_effect=ConnectionError("wttr down")), \
         mock.patch("tools.DDGS", FakeDDGS), \
         mock.patch("server.ollama.chat", return_value=types.SimpleNamespace(message=types.SimpleNamespace(content="", tool_calls=None))):
        res = c.supervisor.process_sync(mem, "What is Chennai weather?")
        assert res["reply"] and res["reply"] != "(Empty response)"
        assert "internet_search" in res["tools_used"]

    # Both primary and fallback unavailable -> exact diagnostic string
    with mock.patch("tools.requests.get", side_effect=ConnectionError("wttr down")), \
         mock.patch("tools.DDGS", side_effect=RuntimeError("ddgs down")):
        res2 = c.supervisor.process_sync([mem[0]], "What is Tokyo weather?")
        assert res2["reply"] == TOOL_UNAVAILABLE_MESSAGE


def test_semantic_intent_routing_and_supervisor_isolation():
    c = server.container
    assert len(c.workers) == 8
    assert not c.workers["ResearchAgent"].owns_tool("calculator")
    assert c.workers["PythonAgent"].owns_tool("calculator")

    assert c.classifier.classify("What is Chennai weather?").intent == "weather"
    assert c.classifier.classify("Show project tree").intent == "workspace_intel"
    assert c.classifier.classify("Summarize PDF").intent == "document_rag"
    assert c.classifier.classify("Write Python").intent in ("coding", "python_exec")
    assert c.classifier.classify("What did I ask yesterday?").intent == "memory"

    simple_plan = c.planner.create_plan("25 * 48", c.classifier.classify("25 * 48"))
    assert simple_plan.skipped is True

    complex_msg = "Search the web for Python 3.13 news and then query the database and run python to compare metrics."
    complex_plan = c.planner.create_plan(complex_msg, c.classifier.classify(complex_msg))
    assert complex_plan.skipped is False and len(complex_plan.steps) >= 3


def test_workspace_persistence_tree_and_codebase_rag(client):
    c = server.container
    c.workspace_indexer.scan(force=True)
    assert c.workspace_indexer.has_changes() is False
    c.codebase_rag.index_workspace(force=True)

    tree_ans = c.workspace_indexer.answer_query("Show project structure")
    assert "AI-Agent/" in tree_ans and "server.py" in tree_ans
    assert "memory/store.py" in c.workspace_indexer.answer_query("Which file creates the database?")
    assert "tools/" in c.workspace_indexer.answer_query("What imports requests?")
    assert "Workspace Dependency Graph" in c.workspace_indexer.answer_query("Show dependency graph.")

    chunks = c.codebase_rag.retrieve("Supervisor AgentManager process_sync", top_k=3)
    assert any("agents/supervisor.py" in ch["filepath"] for ch in chunks)

    r_q = client.post("/api/workspace/query", json={"query": "Where is health_check implemented?"})
    assert r_q.status_code == 200 and "api/system_routes.py" in r_q.get_json()["answer"]


def test_memory_yesterday_and_semantic_cache(client):
    c = server.container
    c.store.save_history_row("user", "What is dynamic programming?", model="ace:latest")
    c.semantic_memory.add_memory("coding_style", "User prefers modular Python with type hints.")
    assert len(c.semantic_memory.search("modular Python type hints", top_k=3)) >= 1
    recalled = c.workers["MemoryAgent"].recall_formatted("What did I ask yesterday?")
    assert "dynamic programming" in recalled
    assert client.get("/api/memory/search?q=Python").status_code == 200


def test_self_reflection_and_exception_safety(client):
    sr = SelfReflector()
    dec = sr.evaluate("Who won today's cricket match?", "I'm not sure about current results.", tools_used=[])
    assert dec.should_search is True

    with mock.patch("server.ollama.chat", side_effect=RuntimeError("SECRET_INTERNAL_TRACEBACK_TEST")):
        r = client.post("/chat", json={"message": "Explain recursion"})
        assert r.status_code == 500
        body = r.get_json()
        assert "Traceback" not in json.dumps(body)


def test_sqlite_observability_logs_and_quality_scores(client):
    with mock.patch("server.ollama.chat", return_value=types.SimpleNamespace(message=types.SimpleNamespace(content="25 * 48 = 1200.", tool_calls=None))):
        r = client.post("/chat", json={"message": "25 * 48"})
        assert r.status_code == 200

    logs_resp = client.get("/api/observability/logs?limit=5").get_json()
    assert len(logs_resp["logs"]) >= 1
    assert "quality_score" in logs_resp["logs"][0]
    met = client.get("/api/metrics").get_json()
    assert "avg_quality_score" in met


def test_multi_model_router():
    r = server.container.model_router
    assert r.select_model("vision") in ("moondream:latest", "moondream", "llava:latest", "llava", "ace:latest")
    assert r.select_model("reasoning") in ("ace:latest", "qwen2.5:14b", "qwen2.5:7b", "qwen2.5:3b")
    assert r.select_model("fast_chat") in ("qwen2.5:1.5b", "qwen2.5:3b", "ace:latest")
    assert r.select_model("coding", requested_model="qwen2.5:3b") == "qwen2.5:3b"


def test_background_tasks_plugins_mcp_and_security(client):
    plugs = client.get("/api/plugins").get_json()["plugins"]
    assert any(p["name"] == "system_info" and "plugin_system_summary" in p["tools"] for p in plugs)
    mcp_data = client.get("/api/mcp").get_json()
    assert {"filesystem", "sqlite", "github", "docker", "vscode", "notion"}.issubset({s["name"] for s in mcp_data["servers"]})

    r_sub = client.post("/api/tasks/submit", json={"kind": "python", "payload": "print('bg ok')"})
    assert r_sub.status_code == 202

    sec = server.container.security
    assert sec.evaluate("run_python", {"code": "shutdown /s"}).level.value == "block"
    d_git = sec.evaluate("run_python", {"code": "git push origin main"})
    assert d_git.requires_confirmation is True
    assert client.post("/api/security/confirm", json={"token": d_git.confirmation_token}).status_code == 200


def test_chat_streaming_and_tools_backward_compat(client):
    r_att = client.post("/chat/attach", data={"file": (io.BytesIO(b"Consensus Paxos Raft"), "notes.txt")}, content_type="multipart/form-data")
    assert r_att.status_code == 200
    stored = r_att.get_json()["attached_file"]

    with mock.patch("server.ollama.chat", return_value=iter([types.SimpleNamespace(message=types.SimpleNamespace(content="Paxos & Raft.", tool_calls=None))])):
        r_stream = client.post("/chat/stream", json={"message": "Summarize consensus", "attached_file": stored})
        assert r_stream.status_code == 200
        events = [json.loads(line[6:]) for line in r_stream.data.decode("utf-8").splitlines() if line.startswith("data: ")]
        assert any(e["type"] == "agent" for e in events)
        assert any(e["type"] == "timeline" and e["event"] == "REQUEST_RECEIVED" for e in events)
        assert any(e["type"] == "timeline" and e["event"] == "INTENT_CLASSIFIED" for e in events)
        assert any(e["type"] == "timeline" and e["event"] == "TOOL_STARTED" for e in events)
        assert any(e["type"] == "timeline" and e["event"] == "RESPONSE_COMPLETE" for e in events)
        assert any(e["type"] == "tool" and e["name"] == "search_documents" for e in events)
        done_evt = events[-1]
        assert done_evt["type"] == "done" and done_evt["reply"]
        assert done_evt["request_id"] and done_evt["execution_details"]["confidence_score"] > 0

        # Inspect persisted execution history & SSE replay
        r_hist = client.get("/api/execution/history?limit=100").get_json()
        assert len(r_hist["history"]) >= 1
        assert "average_latency_ms" in r_hist["analytics"]
        assert "success_rate_percent" in r_hist["analytics"]
        assert client.get(f"/api/execution/{done_evt['request_id']}").status_code == 200

        r_sse = client.get(f"/api/status/stream/{done_evt['request_id']}")
        assert r_sse.status_code == 200
        assert b"RESPONSE_COMPLETE" in r_sse.data
        r_sse.close()

    assert "144" in tools.calculator(expr="12*12")
    assert tools.run_python(script="print(7*7)") == "49"
    assert "1" in tools.query_database(sql="SELECT 1")
    assert "Current Date:" in tools.get_current_datetime()

    png_buf = io.BytesIO()
    Image.new("RGB", (64, 64), (37, 99, 235)).save(png_buf, format="PNG")
    with mock.patch("tools.requests.get", return_value=types.SimpleNamespace(status_code=200, content=png_buf.getvalue())):
        out_img = tools.generate_image("blue star")
    img_url = out_img.split("(")[-1].rstrip(")")
    r1 = client.get(img_url)
    assert r1.status_code == 200
    r1.close()
    os.remove(os.path.join(tools.BASE_DIR, img_url.lstrip("/").replace("/", os.sep)))
    assert client.post("/clear").status_code == 200


def test_autonomous_goal_dag_checkpoints_and_undo(client):
    c = server.container
    dag = c.goal_planner.create_dag("Create a Flask Blog Website")
    ordered = dag.topological_order()
    assert len(ordered) == 5
    assert ordered[0].kind == "scaffold" and ordered[-1].kind == "docs"

    tmp_dir = tempfile.mkdtemp(prefix="ace_auto_blog_")
    try:
        r_run = client.post("/api/autonomous/run", json={"goal": "Create a Flask Blog Website", "target_dir": tmp_dir})
        assert r_run.status_code == 200
        body = r_run.get_json()
        assert body["status"] == "completed" and body["completion_percent"] == 100.0
        assert os.path.isfile(os.path.join(tmp_dir, "app.py"))
        assert os.path.isfile(os.path.join(tmp_dir, "README.md"))

        gid = body["goal_id"]
        assert client.get(f"/api/autonomous/goals/{gid}").status_code == 200
        assert len(client.get("/api/autonomous/goals").get_json()["goals"]) >= 1

        # Undo last step (README.md removed), then resume cleanly to 100%
        r_undo = client.post(f"/api/autonomous/goals/{gid}/undo")
        assert r_undo.status_code == 200 and r_undo.get_json()["undone"] is True
        assert not os.path.isfile(os.path.join(tmp_dir, "README.md"))

        r_res = client.post(f"/api/autonomous/goals/{gid}/resume")
        assert r_res.status_code == 200 and r_res.get_json()["status"] == "completed"
        assert os.path.isfile(os.path.join(tmp_dir, "README.md"))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_terminal_permissions_and_autonomous_debugger(client):
    tmp_dir = tempfile.mkdtemp(prefix="ace_auto_dbg_")
    try:
        # 4-tier safe execution permissions
        r_blk = client.post("/api/autonomous/terminal", json={"command": "shutdown /s", "cwd": tmp_dir})
        assert r_blk.status_code == 403 and r_blk.get_json()["permission_tier"] == "Blocked"

        r_conf = client.post("/api/autonomous/terminal", json={"command": "git push origin main", "cwd": tmp_dir})
        assert r_conf.status_code == 202 and r_conf.get_json()["requires_confirmation"] is True
        tok = r_conf.get_json()["confirmation_token"]
        assert client.post("/api/security/confirm", json={"token": tok}).status_code == 200

        # Autonomous debugger heals a buggy ZeroDivisionError file and passes pytest
        buggy = os.path.join(tmp_dir, "calc.py")
        testf = os.path.join(tmp_dir, "test_calc.py")
        with open(buggy, "w", encoding="utf-8") as f:
            f.write("def safe_div(a, b):\n    return a / b\n")
        with open(testf, "w", encoding="utf-8") as f:
            f.write("from calc import safe_div\ndef test_div():\n    assert safe_div(8, 0) == 0\n")

        r_dbg = client.post("/api/autonomous/debug", json={"target_dir": tmp_dir, "traceback": f'File "{buggy}", line 2, in safe_div\nZeroDivisionError: division by zero'})
        assert r_dbg.status_code == 200
        d_json = r_dbg.get_json()
        assert d_json["resolved"] is True and d_json["patch_applied"] is True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
