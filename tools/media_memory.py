"""Long-term fact memory and zero-VRAM image/video generation tools."""

from __future__ import annotations

import io
import math
import os
import sqlite3
import time
import urllib.parse
import uuid
import requests

from tools.base import DB_PATH, GENERATED_DIR, get_dep, pick_arg
from core.execution_timeline import report_real_progress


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


def remember_fact(fact: str = "", **kwargs) -> str:
    """Permanently save a user preference, personal detail, or important note to long-term SQLite memory."""
    clean_fact = pick_arg(fact, kwargs, "note", "memory", "text", "info")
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


def generate_image(prompt: str = "", **kwargs) -> str:
    """Generate a 1024x1024 PNG image via Pollinations, save to static/generated/, and return Markdown link."""
    text_prompt = pick_arg(prompt, kwargs, "description", "text", "query")
    if not text_prompt:
        return "Error: Image prompt cannot be empty."

    os.makedirs(GENERATED_DIR, exist_ok=True)
    ts = int(time.time())
    filename = f"img_{ts}.png"
    dest_path = os.path.join(GENERATED_DIR, filename)
    if os.path.exists(dest_path):
        filename = f"img_{ts}_{uuid.uuid4().hex[:4]}.png"
        dest_path = os.path.join(GENERATED_DIR, filename)

    from PIL import Image

    req = get_dep("requests", requests)
    encoded = urllib.parse.quote(text_prompt)
    urls = [
        f"https://image.pollinations.ai/prompt/{encoded}?width=1024&height=1024&nologo=true",
        f"https://image.pollinations.ai/prompt/{encoded}?width=768&height=768&nologo=true",
    ]
    headers = {"User-Agent": "Ace-Local-Agent/1.0 (Windows 11)"}

    last_err = "Image service unavailable."
    report_real_progress("generate_image", "Requesting image generation", 1, 2)
    for attempt_url in urls:
        for _ in range(2):
            try:
                resp = req.get(attempt_url, headers=headers, timeout=25)
                if resp.status_code == 200 and resp.content:
                    img = Image.open(io.BytesIO(resp.content)).convert("RGBA")
                    img.save(dest_path, format="PNG")
                    report_real_progress("generate_image", "Saved generated PNG", 2, 2)
                    return f"Prompt: *{text_prompt}*\n\n![Generated Image](/static/generated/{filename})"
                last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = str(exc)

    hf_token = os.environ.get("HF_TOKEN", "").strip()
    if hf_token:
        try:
            hf_resp = req.post(
                "https://api-inference.huggingface.co/models/black-forest-labs/FLUX.1-schnell",
                headers={"Authorization": f"Bearer {hf_token}"},
                json={"inputs": text_prompt},
                timeout=35,
            )
            if hf_resp.status_code == 200 and hf_resp.content:
                img = Image.open(io.BytesIO(hf_resp.content)).convert("RGBA")
                img.save(dest_path, format="PNG")
                return f"Prompt: *{text_prompt}*\n\n![Generated Image](/static/generated/{filename})"
            last_err = f"HF HTTP {hf_resp.status_code}"
        except Exception as exc:
            last_err = str(exc)

    return f"Image generation error ({last_err}). Please verify internet connectivity."


def generate_video(prompt: str = "", **kwargs) -> str:
    """Generate a laptop-safe animated MP4/GIF from 5 sequential frames with motion panning and captions."""
    text_prompt = pick_arg(prompt, kwargs, "topic", "description", "query")
    if not text_prompt:
        return "Error: Video prompt cannot be empty."

    os.makedirs(GENERATED_DIR, exist_ok=True)
    try:
        import imageio.v2 as imageio  # type: ignore
        import numpy as np  # type: ignore
        from PIL import Image, ImageDraw
    except Exception as exc:
        return f"Video generation error: missing imageio/Pillow ({exc})."

    width, height = 512, 288
    fps = 12
    scene_count = 5
    frames_per_scene = 8
    seed = sum(ord(ch) for ch in text_prompt)

    lower = text_prompt.lower()
    if any(w in lower for w in ("sunset", "fire", "lava", "warm", "gold", "sun", "desert")):
        c1, c2, accent = (28, 16, 46), (194, 65, 48), (251, 191, 36)
    elif any(w in lower for w in ("forest", "nature", "green", "aurora", "emerald", "jungle")):
        c1, c2, accent = (8, 28, 36), (16, 120, 96), (110, 231, 183)
    else:
        c1, c2, accent = (11, 17, 32), (37, 99, 235), (147, 197, 253)

    req = get_dep("requests", requests)
    base_scenes: list[Image.Image] = []
    encoded = urllib.parse.quote(text_prompt)
    headers = {"User-Agent": "Ace-Local-Agent/1.0 (Windows 11)"}
    for scene_idx in range(scene_count):
        try:
            scene_url = f"https://image.pollinations.ai/prompt/{encoded}%20scene%20{scene_idx + 1}?width=640&height=360&nologo=true&seed={seed + scene_idx}"
            resp = req.get(scene_url, headers=headers, timeout=6)
            if resp.status_code == 200 and resp.content:
                im = Image.open(io.BytesIO(resp.content)).convert("RGB")
                base_scenes.append(im.resize((640, 360), Image.Resampling.LANCZOS))
                continue
        except Exception:
            pass
        break

    while len(base_scenes) < scene_count:
        idx = len(base_scenes)
        canvas = Image.new("RGB", (640, 360), c1)
        draw = ImageDraw.Draw(canvas, "RGBA")
        shift = idx / max(1, scene_count - 1)
        for y in range(0, 360, 4):
            ratio = y / 360
            r = int(c1[0] * (1 - ratio) + c2[0] * ratio * (0.75 + 0.25 * shift))
            g = int(c1[1] * (1 - ratio) + c2[1] * ratio * (0.75 + 0.25 * shift))
            b = int(c1[2] * (1 - ratio) + c2[2] * ratio * (0.75 + 0.25 * shift))
            draw.rectangle([(0, y), (640, y + 4)], fill=(min(255, r), min(255, g), min(255, b), 255))

        for layer in range(3):
            pts = []
            for x in range(0, 656, 16):
                ang = (x / 640) * 4.0 * math.pi + shift * 2.4 + layer * 1.1 + (seed % 7)
                yy = int(155 + layer * 42 + math.sin(ang) * (26 + layer * 10))
                pts.append((x, yy))
            draw.line(pts, fill=(accent[0], accent[1], accent[2], 165 - layer * 35), width=5 - layer)

        for p in range(18):
            px = int((p * 53 + seed * 11 + idx * 38) % 640)
            py = int(45 + ((p * 31 + seed + idx * 17) % 250))
            rad = 2 + (p % 5)
            draw.ellipse([(px - rad, py - rad), (px + rad, py + rad)], fill=(255, 255, 255, 170))
        base_scenes.append(canvas)

    frames = []
    caption = text_prompt[:52] + ("..." if len(text_prompt) > 52 else "")
    for s_idx in range(scene_count):
        report_real_progress("generate_video", f"Rendering video scene {s_idx + 1}/{scene_count}", s_idx + 1, scene_count + 1)
        cur_im = base_scenes[s_idx]
        nxt_im = base_scenes[(s_idx + 1) % scene_count]
        for f_idx in range(frames_per_scene):
            alpha = f_idx / frames_per_scene
            pan_x = int(alpha * 64) if s_idx % 2 == 0 else int((1 - alpha) * 64)
            pan_y = int(math.sin(alpha * math.pi) * 24)
            crop_a = cur_im.crop((pan_x, pan_y, pan_x + width, pan_y + height))
            crop_b = nxt_im.crop((64 - pan_x, pan_y, 64 - pan_x + width, pan_y + height))
            blend_amt = max(0.0, (alpha - 0.65) / 0.35) if alpha > 0.65 else 0.0
            frame_im = Image.blend(crop_a, crop_b, blend_amt).convert("RGBA")

            overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            odraw = ImageDraw.Draw(overlay)
            odraw.rectangle([(14, height - 38), (width - 14, height - 12)], fill=(15, 23, 42, 175))
            odraw.text((24, height - 31), f"Ace Motion: {caption}", fill=(241, 245, 249, 240))
            composed = Image.alpha_composite(frame_im, overlay).convert("RGB")
            frames.append(np.array(composed))

    ts = int(time.time())
    mp4_name = f"vid_{ts}.mp4"
    mp4_path = os.path.join(GENERATED_DIR, mp4_name)
    if os.path.exists(mp4_path):
        mp4_name = f"vid_{ts}_{uuid.uuid4().hex[:4]}.mp4"
        mp4_path = os.path.join(GENERATED_DIR, mp4_name)

    try:
        report_real_progress("generate_video", "Encoding MP4 frames", scene_count + 1, scene_count + 1)
        with imageio.get_writer(mp4_path, fps=fps, codec="libx264", macro_block_size=1) as writer:
            for fr in frames:
                writer.append_data(fr)
        return (
            f"Prompt: *{text_prompt}*\n\n"
            f'<video src="/static/generated/{mp4_name}" controls autoplay loop muted style="max-width:100%; border-radius:12px;"></video>'
        )
    except Exception:
        gif_name = f"vid_{ts}_{uuid.uuid4().hex[:4]}.gif"
        gif_path = os.path.join(GENERATED_DIR, gif_name)
        imageio.mimsave(gif_path, frames, fps=fps, loop=0)
        return (
            f"Prompt: *{text_prompt}*\n\n"
            f'<img src="/static/generated/{gif_name}" alt="Generated Video" style="max-width:100%; border-radius:12px;" />'
        )
