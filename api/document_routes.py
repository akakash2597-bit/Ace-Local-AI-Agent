"""Document library listing, upload, and deletion routes."""

from __future__ import annotations

import os
from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename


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
    if ext == ".docx":
        return "docx"
    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        return "image"
    return "file"


def create_document_blueprint(container) -> Blueprint:
    bp = Blueprint("documents", __name__)

    @bp.get("/documents")
    def list_documents():
        docs_dir = container.settings.documents_dir
        os.makedirs(docs_dir, exist_ok=True)
        files = []
        for name in sorted(os.listdir(docs_dir), key=str.lower):
            if name == ".gitkeep":
                continue
            full_path = os.path.join(docs_dir, name)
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

    @bp.delete("/documents/<path:filename>")
    def delete_document(filename: str):
        clean_name = os.path.basename(filename)
        if not clean_name or clean_name != filename or clean_name in (".", ".."):
            return jsonify({"error": "Invalid filename."}), 400

        docs_real = os.path.realpath(container.settings.documents_dir)
        target_real = os.path.realpath(os.path.join(docs_real, clean_name))
        if not target_real.startswith(docs_real + os.sep):
            return jsonify({"error": "Access denied."}), 400
        if not os.path.isfile(target_real):
            return jsonify({"error": f"File '{clean_name}' not found."}), 404

        try:
            os.remove(target_real)
            container.cache.invalidate_documents()
        except Exception as exc:
            return jsonify({"error": f"Could not delete file: {exc}"}), 500
        return jsonify({"status": "deleted", "filename": clean_name})

    @bp.post("/upload")
    def upload_endpoint():
        uploaded_files = request.files.getlist("file") or request.files.getlist("files")
        if not uploaded_files:
            return jsonify({"error": "No file provided."}), 400

        docs_dir = container.settings.documents_dir
        os.makedirs(docs_dir, exist_ok=True)
        saved, rejected = [], []

        for file_storage in uploaded_files:
            original_name = (file_storage.filename or "").strip()
            if not original_name:
                continue
            ext = os.path.splitext(original_name)[1].lower()
            if ext not in container.settings.allowed_extensions:
                rejected.append(original_name)
                continue
            safe_name = secure_filename(original_name) or f"uploaded_file{ext}"
            file_storage.save(os.path.join(docs_dir, safe_name))
            saved.append(safe_name)

        if not saved and rejected:
            return jsonify({"error": f"Unsupported file type: {', '.join(rejected)}"}), 400
        if not saved:
            return jsonify({"error": "No valid files found in upload."}), 400

        container.cache.invalidate_documents()
        return jsonify(
            {
                "status": "ok",
                "uploaded": saved,
                "rejected": rejected,
                "message": f"Saved {', '.join(saved)} to documents/",
            }
        )

    return bp
