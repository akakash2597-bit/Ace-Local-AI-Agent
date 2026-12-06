"""Deep web search with HTML extraction and Moondream/LLaVA vision analysis."""

from __future__ import annotations

import os
import re
import requests
import ollama
from bs4 import BeautifulSoup
from ddgs import DDGS

from tools.base import DOCUMENTS_DIR, UPLOADS_TEMP_DIR, get_dep, pick_arg, resolve_local_file


def get_vision_model() -> str:
    """Return 'moondream' by default, falling back to 'llava' only if moondream is missing."""
    try:
        ol = get_dep("ollama", ollama)
        listing = ol.list()
        raw_models = getattr(listing, "models", None)
        if raw_models is None and isinstance(listing, dict):
            raw_models = listing.get("models", [])
        names = []
        for item in raw_models or []:
            name = getattr(item, "model", None) or (
                item.get("model") or item.get("name") if isinstance(item, dict) else None
            )
            if name:
                names.append(name.lower())
        if any(n.startswith("moondream") for n in names):
            return "moondream"
        if any(n.startswith("llava") for n in names):
            return "llava"
    except Exception:
        pass
    return "moondream"


def _fetch_clean_page_text(url: str, max_chars: int = 1500) -> str:
    """Fetch a webpage with a 4s timeout and extract clean readable text."""
    if not url or not url.startswith(("http://", "https://")):
        return ""
    if url.lower().endswith((".pdf", ".zip", ".png", ".jpg", ".jpeg", ".mp4")):
        return ""
    try:
        req = get_dep("requests", requests)
        resp = req.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=4,
        )
        if resp.status_code != 200:
            return ""
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "html" not in ctype and "text" not in ctype:
            return ""

        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "svg"]):
            tag.decompose()

        raw_text = soup.get_text(separator=" ", strip=True)
        cleaned = re.sub(r"<[^>]+>", " ", raw_text)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:max_chars] if len(cleaned) >= 60 else ""
    except Exception:
        return ""


def internet_search(query: str = "", **kwargs) -> str:
    """Search DuckDuckGo, fetch clean body text from top 2-3 URLs, and return structured factual sources."""
    try:
        q = pick_arg(query, kwargs, "q", "search_query", "topic")
        if not q:
            return "Error: Empty search query."

        ddgs_cls = get_dep("DDGS", DDGS)
        results = list(ddgs_cls().text(q, max_results=4))
        if not results:
            return f"No search results found for '{q}'."

        blocks: list[str] = [
            "[Web Search Directive: Synthesize accurate, cross-verified facts from the extracted sources below "
            "and cite sources clearly with titles/URLs.]"
        ]
        fetched_count = 0

        for idx, item in enumerate(results[:4], start=1):
            title = item.get("title", "Untitled Source")
            url = item.get("href", "")
            snippet = (item.get("body") or "").strip()

            extracted = ""
            if fetched_count < 3 and url:
                extracted = _fetch_clean_page_text(url, max_chars=1500)
                if extracted:
                    fetched_count += 1

            body = extracted if extracted else (snippet or "No preview available.")
            blocks.append(f"[Source {idx}: {title} | {url}]\n{body}")

        return "\n\n".join(blocks)
    except Exception as e:
        return f"Search error: {e}"


def analyze_image(
    image_path: str = "",
    question: str = "Describe this image in detail.",
    **kwargs,
) -> str:
    """Analyze, read text from, or describe an image file using Moondream (or LLaVA fallback)."""
    try:
        img_name = pick_arg(image_path, kwargs, "filename", "file_path", "path", "image", "attached_file")
        user_q = pick_arg(question, kwargs, "prompt", "query") or "Describe this image in detail."

        image_exts = (".png", ".jpg", ".jpeg", ".webp")
        target = (
            resolve_local_file(img_name, extensions=image_exts, include_root=True, include_temp=True)
            if img_name
            else None
        )

        if not target:
            for folder in (UPLOADS_TEMP_DIR, DOCUMENTS_DIR):
                if os.path.isdir(folder):
                    images = [
                        os.path.join(folder, f)
                        for f in os.listdir(folder)
                        if f.lower().endswith(image_exts)
                    ]
                    if images:
                        target = max(images, key=os.path.getmtime)
                        break

        if not target:
            return "No image files (.png, .jpg, .jpeg) were found in 'documents' or attachments."

        vision_model = get_vision_model()
        ol = get_dep("ollama", ollama)
        response = ol.chat(
            model=vision_model,
            messages=[
                {
                    "role": "user",
                    "content": user_q,
                    "images": [os.path.abspath(target)],
                }
            ],
            keep_alive="15m",
        )
        return f"[Analyzed {os.path.basename(target)} with {vision_model}]:\n" + response["message"]["content"]
    except Exception as e:
        return f"Vision error: {e}"
