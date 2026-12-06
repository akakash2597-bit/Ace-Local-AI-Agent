"""System health, models, observability metrics, tasks, workspace graph, plugins, MCP, and security routes."""

from __future__ import annotations

import os
from flask import Blueprint, jsonify, request

from core.status_stream import stream_request_status

from tools import (
    ALL_TOOLS,
    extract_document_pages,
    generate_image,
    generate_video,
    get_saved_facts,
    internet_search,
    run_python,
)


def create_system_blueprint(container) -> Blueprint:
    bp = Blueprint("system", __name__)

    @bp.get("/health")
    def health_check():
        health_snap = container.health_monitor.run_check_now()
        ol_comp = health_snap.get("components", {}).get("ollama", {})
        installed: list[str] = list(ol_comp.get("installed_models", []))
        ollama_connected = ol_comp.get("status", "Offline") != "Offline"
        error_detail = ol_comp.get("error")

        try:
            facts_count = len(get_saved_facts())
        except Exception:
            facts_count = 0

        ace_ready = any(m in ("ace", "ace:latest") for m in installed)
        base_ready = any(m.startswith("qwen2.5:3b") for m in installed)
        moondream_ready = any(m.startswith("moondream") for m in installed)
        llava_ready = any(m.startswith("llava") for m in installed)
        active_vision = "moondream" if moondream_ready or not llava_ready else "llava"

        payload = {
            "ollama_connected": ollama_connected,
            "status": "connected" if ollama_connected else "offline",
            "overall_status": health_snap.get("overall_status", "Healthy" if ollama_connected else "Offline"),
            "active_model": container.settings.default_model,
            "base_model": container.settings.base_model,
            "base_ready": base_ready,
            "ace_ready": ace_ready,
            "vision_model": active_vision,
            "vision_ready": moondream_ready or llava_ready,
            "tools_loaded": len(ALL_TOOLS) + len(container.plugins.all_tools()),
            "saved_facts_count": facts_count,
            "workers_active": len(container.workers),
            "plugins_loaded": len(container.plugins.list_plugins()),
            "loaded_models": health_snap.get("loaded_models", []),
            "components": health_snap.get("components", {}),
        }
        if error_detail:
            payload["error"] = error_detail
        return jsonify(payload)

    @bp.get("/api/health/detailed")
    def health_detailed():
        return jsonify(container.health_monitor.run_check_now())

    @bp.get("/api/observability/logs")
    def observability_logs():
        limit = request.args.get("limit", default=50, type=int)
        return jsonify({"logs": container.store.get_recent_logs(limit=limit), "db_stats": container.store.get_db_stats()})

    @bp.get("/api/status/stream/<request_id>")
    def status_stream_endpoint(request_id: str):
        return stream_request_status(container.event_bus, request_id)

    @bp.get("/api/execution/history")
    def execution_history():
        limit = request.args.get("limit", default=100, type=int)
        history = container.execution_logger.get_history(limit=limit)
        analytics = container.execution_logger.get_analytics(limit=limit)
        return jsonify({"history": history, "analytics": analytics})

    @bp.get("/api/execution/<request_id>")
    def execution_detail(request_id: str):
        rec = container.execution_logger.get_by_request_id(request_id)
        if not rec:
            return jsonify({"error": "Execution record not found."}), 404
        return jsonify({"execution": rec})

    @bp.get("/models")
    def list_models():
        models = container.model_router.get_installed_models(force_refresh=True)
        default = container.settings.default_model
        if default in models:
            models.remove(default)
        models.insert(0, default)
        model_options = [
            {"id": m, "label": "Ace (Custom)" if m in ("ace", "ace:latest") else m}
            for m in models
        ]
        return jsonify(
            {
                "models": models,
                "model_options": model_options,
                "default": default,
                "routing": container.model_router.describe_routing(),
            }
        )

    @bp.get("/api/metrics")
    def get_metrics():
        snap = container.telemetry.snapshot(
            queue_length=container.tasks.active_count(),
            cache_stats=container.cache.summary(),
        )
        snap["memory_counts"] = container.semantic_memory.counts_by_type()
        snap["workers"] = list(container.workers.keys())
        snap["plugins"] = container.plugins.list_plugins()
        snap["mcp_servers"] = container.mcp.list_servers()
        return jsonify(snap)

    @bp.get("/api/tasks")
    def list_tasks():
        return jsonify({"tasks": container.tasks.list_tasks(), "active": container.tasks.active_count()})

    @bp.post("/api/tasks/submit")
    def submit_task():
        payload = request.get_json(silent=True) or {}
        kind = (payload.get("kind") or "").strip().lower()
        target = (payload.get("payload") or "").strip()

        if kind == "pdf_index":
            def job_pdf(progress, is_cancelled):
                progress(15, "Scanning documents...")
                files = [
                    os.path.join(container.settings.documents_dir, f)
                    for f in os.listdir(container.settings.documents_dir)
                    if f.lower().endswith((".pdf", ".txt", ".docx"))
                ]
                indexed = 0
                for idx, fp in enumerate(files):
                    if is_cancelled():
                        return {"indexed": indexed, "cancelled": True}
                    extract_document_pages(fp)
                    indexed += 1
                    progress(int(20 + 80 * ((idx + 1) / max(1, len(files)))), f"Indexed {os.path.basename(fp)}")
                return {"indexed": indexed}

            rec = container.tasks.submit("pdf_index", "Index local PDFs & Documents", job_pdf)
        elif kind == "image_gen":
            rec = container.tasks.submit("image_gen", f"Generate image: {target[:40]}", lambda p, c: (p(30, "Generating image..."), generate_image(target))[1])
        elif kind == "video_gen":
            rec = container.tasks.submit("video_gen", f"Generate video: {target[:40]}", lambda p, c: (p(30, "Rendering motion frames..."), generate_video(target))[1])
        elif kind == "web_search":
            rec = container.tasks.submit("web_search", f"Deep web search: {target[:40]}", lambda p, c: (p(25, "Fetching sources..."), internet_search(target))[1])
        elif kind == "python":
            rec = container.tasks.submit("python", "Execute Python job", lambda p, c: (p(30, "Running script..."), run_python(target))[1])
        else:
            return jsonify({"error": f"Unknown task kind '{kind}'."}), 400

        return jsonify({"task": rec.to_dict()}), 202

    @bp.get("/api/tasks/<task_id>")
    def get_task(task_id: str):
        rec = container.tasks.get(task_id)
        if not rec:
            return jsonify({"error": "Task not found."}), 404
        return jsonify({"task": rec})

    @bp.post("/api/tasks/<task_id>/cancel")
    def cancel_task(task_id: str):
        ok = container.tasks.cancel(task_id)
        return jsonify({"cancelled": ok, "task": container.tasks.get(task_id)})

    @bp.get("/api/workspace/graph")
    def workspace_graph():
        return jsonify(container.workspace_indexer.get_graph())

    @bp.post("/api/workspace/refresh")
    def workspace_refresh():
        graph = container.workspace_indexer.scan(force=True)
        chunks = container.codebase_rag.index_workspace(force=True)
        return jsonify({"status": "refreshed", "files": graph["total_files"], "edges": graph["total_edges"], "chunks": chunks})

    @bp.post("/api/workspace/query")
    def workspace_query():
        payload = request.get_json(silent=True) or {}
        q = (payload.get("query") or "").strip()
        if not q:
            return jsonify({"error": "Query cannot be empty."}), 400
        return jsonify({"answer": container.workspace_indexer.answer_query(q)})

    @bp.get("/api/memory/search")
    def memory_search():
        q = (request.args.get("q") or "").strip()
        results = container.semantic_memory.search(q, top_k=8) if q else []
        return jsonify({"results": results, "counts": container.semantic_memory.counts_by_type()})

    @bp.get("/api/plugins")
    def list_plugins():
        return jsonify({"plugins": container.plugins.list_plugins()})

    @bp.post("/api/plugins/reload")
    def reload_plugins():
        return jsonify({"plugins": container.plugins.discover()})

    @bp.get("/api/mcp")
    def list_mcp():
        return jsonify({"servers": container.mcp.list_servers(), "tools": container.mcp.list_tools()})

    @bp.post("/api/mcp/register")
    def register_mcp():
        payload = request.get_json(silent=True) or {}
        name = (payload.get("name") or "").strip()
        if not name:
            return jsonify({"error": "Server name is required."}), 400
        srv = container.mcp.register_server(
            name=name,
            transport=(payload.get("transport") or "http-mcp").strip(),
            description=(payload.get("description") or "External MCP server").strip(),
            status="configured",
            endpoint=(payload.get("endpoint") or "").strip(),
        )
        return jsonify({"server": srv.to_dict()}), 201

    @bp.post("/api/security/confirm")
    def confirm_security():
        payload = request.get_json(silent=True) or {}
        token = (payload.get("token") or "").strip()
        approved = container.security.approve_token(token)
        if not approved:
            return jsonify({"approved": False, "error": "Invalid or expired confirmation token."}), 404
        return jsonify({"approved": True, "token": token})

    return bp
