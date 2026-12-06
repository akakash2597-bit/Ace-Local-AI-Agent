"""Autonomous AI Engineer Flask Blueprint (Phase 3)."""

from __future__ import annotations

from flask import Blueprint, jsonify, request


def create_autonomous_blueprint(container) -> Blueprint:
    bp = Blueprint("autonomous", __name__)

    @bp.post("/api/autonomous/run")
    def run_goal():
        payload = request.get_json(silent=True) or {}
        goal = (payload.get("goal") or "").strip()
        target_dir = (payload.get("target_dir") or "").strip() or None
        traceback_text = (payload.get("traceback") or "").strip()
        confirm_token = (payload.get("confirm_token") or "").strip() or None
        is_async = bool(payload.get("async", False))
        if not goal:
            return jsonify({"error": "Goal cannot be empty."}), 400

        if is_async:
            rec = container.tasks.submit(
                "autonomous_goal",
                f"Goal: {goal[:48]}",
                lambda p, c: (
                    p(20, "Running autonomous DAG..."),
                    container.autonomous_engine.execute_goal(
                        goal, target_dir=target_dir, traceback_text=traceback_text, confirm_token=confirm_token
                    ),
                )[1],
            )
            return jsonify({"task": rec.to_dict()}), 202

        res = container.autonomous_engine.execute_goal(
            goal, target_dir=target_dir, traceback_text=traceback_text, confirm_token=confirm_token
        )
        return jsonify(res)

    @bp.get("/api/autonomous/goals")
    def list_goals():
        return jsonify({"goals": container.autonomous_engine.list_goals(limit=30)})

    @bp.get("/api/autonomous/goals/<goal_id>")
    def get_goal(goal_id: str):
        state = container.autonomous_engine.get_status(goal_id)
        if not state:
            return jsonify({"error": "Goal not found."}), 404
        return jsonify({"goal": state})

    @bp.post("/api/autonomous/goals/<goal_id>/resume")
    def resume_goal(goal_id: str):
        payload = request.get_json(silent=True) or {}
        res = container.autonomous_engine.resume_goal(
            goal_id, confirm_token=(payload.get("confirm_token") or "").strip() or None
        )
        if res.get("status") == "failed" and "not found" in str(res.get("error", "")):
            return jsonify(res), 404
        return jsonify(res)

    @bp.post("/api/autonomous/goals/<goal_id>/undo")
    def undo_goal(goal_id: str):
        res = container.autonomous_engine.undo_last_step(goal_id)
        if not res.get("undone"):
            return jsonify(res), 400
        return jsonify(res)

    @bp.post("/api/autonomous/debug")
    def debug_goal():
        payload = request.get_json(silent=True) or {}
        target_dir = (payload.get("target_dir") or "").strip() or container.projects_dir
        trace = (payload.get("traceback") or "").strip()
        max_attempts = int(payload.get("max_attempts") or 3)
        res = container.autonomous_debugger.debug_and_fix(
            project_dir=target_dir, traceback_text=trace, max_attempts=max_attempts
        )
        return jsonify(res.to_dict())

    @bp.post("/api/autonomous/terminal")
    def run_terminal():
        payload = request.get_json(silent=True) or {}
        cmd = (payload.get("command") or "").strip()
        cwd = (payload.get("cwd") or "").strip() or container.projects_dir
        confirm_token = (payload.get("confirm_token") or "").strip() or None
        if not cmd:
            return jsonify({"error": "Command cannot be empty."}), 400
        res = container.terminal_agent.run_command(cmd, cwd=cwd, confirm_token=confirm_token)
        status_code = 202 if res.requires_confirmation else (403 if not res.allowed else 200)
        return jsonify(res.to_dict()), status_code

    return bp
