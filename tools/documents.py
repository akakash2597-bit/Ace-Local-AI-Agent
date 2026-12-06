"""Document opener and BM25 + Exam-Point-of-View RAG over .pdf, .txt, and .docx."""

from __future__ import annotations

import math
import os
import re
import tempfile
import ollama
from docx import Document
from pypdf import PdfReader

from tools.base import (
    DOCUMENTS_DIR,
    UPLOADS_TEMP_DIR,
    _DOC_EXTENSIONS,
    get_dep,
    normalize_name,
    pick_arg,
    resolve_local_file,
)
from tools.web_vision import get_vision_model
from core.execution_timeline import report_real_progress

_STOP_WORDS = {
    "main", "concepts", "concept", "summary", "summarize", "explain", "about",
    "from", "the", "file", "files", "pdf", "docx", "txt", "document", "documents",
    "give", "what", "notes", "unit", "tell", "me", "of", "in", "on", "for", "and",
    "or", "is", "are", "this", "that", "please", "can", "you", "show", "read",
    "use", "using", "attached", "attachment",
}

_EXAM_TRIGGERS = (
    "exam", "important questions", "2 mark", "2-mark", "10 mark", "10-mark",
    "16 mark", "16-mark", "main concepts", "notes", "key points", "definitions",
    "differences",
)


def open_file(filename: str = "", **kwargs) -> str:
    """Open a local file from 'documents/', 'uploads_temp/', or project root."""
    try:
        requested = pick_arg(filename, kwargs, "file_name", "file_path", "path", "name")
        if not requested:
            return "Error: No filename provided to open."
        target = resolve_local_file(requested, include_root=True, include_temp=True)
        if not target:
            return f"File '{requested}' not found in 'documents' or project root."
        os.startfile(os.path.abspath(target))
        return f"Opened '{target}' successfully."
    except Exception as e:
        return f"Error opening file: {e}"


def _chunk_text(text: str, chunk_size: int = 600, overlap: int = 100) -> list[str]:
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
                    out_img = os.path.join(temp_dir, f"page_{idx + 1}.png")
                    bitmap.to_pil().save(out_img)
                    image_paths.append(out_img)
            except ImportError:
                return None

        if not image_paths:
            return None

        vision_model = get_vision_model()
        ol = get_dep("ollama", ollama)
        pages_text: list[tuple[int, str]] = []
        for idx, img_path in enumerate(image_paths, start=1):
            resp = ol.chat(
                model=vision_model,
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


def extract_document_pages(filepath: str) -> tuple[list[tuple[str, str]], bool]:
    """Extract [(page_label, text)] from .txt, .docx, or .pdf with scanned-PDF fallback."""
    lower = filepath.lower()
    if lower.endswith(".txt"):
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read().strip()
        return ([("Page 1", text)] if text else []), False

    if lower.endswith(".docx"):
        doc = Document(filepath)
        blocks: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    blocks.append(" | ".join(cells))
        if not blocks:
            return [], False
        pages: list[tuple[str, str]] = []
        current: list[str] = []
        current_len = 0
        page_idx = 1
        for b in blocks:
            current.append(b)
            current_len += len(b)
            if current_len >= 1800:
                pages.append((f"Page {page_idx}", "\n".join(current)))
                current, current_len, page_idx = [], 0, page_idx + 1
        if current:
            pages.append((f"Page {page_idx}", "\n".join(current)))
        return pages, False

    reader_cls = get_dep("PdfReader", PdfReader)
    reader = reader_cls(filepath)
    pages = []
    for page_num, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append((f"Page {page_num}", txt))
    if pages:
        return pages, False

    ocr_pages = _ocr_scanned_pdf(filepath, max_pages=3)
    if ocr_pages:
        return [(f"Page {num} (OCR)", txt) for num, txt in ocr_pages], False
    return [], True


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _bm25_rank_chunks(
    chunks: list[tuple[str, str, str]],
    query_terms: list[str],
    top_k: int = 6,
) -> list[tuple[float, str, str, str]]:
    if not chunks or not query_terms:
        return []
    doc_tokens = [_tokenize(f"{fname} {chunk}") for fname, _, chunk in chunks]
    num_docs = len(doc_tokens)
    avgdl = sum(len(t) for t in doc_tokens) / max(1, num_docs)
    unique_query = list(dict.fromkeys(query_terms))
    df = {term: sum(1 for toks in doc_tokens if term in toks) for term in unique_query}

    k1, b = 1.5, 0.75
    scored: list[tuple[float, str, str, str]] = []
    for idx, (fname, loc, chunk) in enumerate(chunks):
        toks = doc_tokens[idx]
        dl = len(toks)
        if dl == 0:
            continue
        score = 0.0
        for term in unique_query:
            tf = toks.count(term)
            if tf == 0:
                continue
            n_q = df.get(term, 0)
            idf = math.log((num_docs - n_q + 0.5) / (n_q + 0.5) + 1.0)
            score += idf * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))))
        if score > 0.0:
            scored.append((score, fname, loc, chunk))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[:top_k]


def _extract_exam_highlights(file_pages: list[tuple[str, list[tuple[str, str]]]], max_chars: int = 2400) -> str:
    highlights: list[str] = []
    used = 0
    pattern = re.compile(
        r"(definition|theorem|principle|law|formula|example|proof|difference|vs\.|steps|algorithm|unit|^[A-Z0-9\s\-–:]{5,60}$)",
        re.IGNORECASE,
    )
    for fname, pages in file_pages:
        for page_label, txt in pages:
            for raw_line in txt.splitlines():
                line = re.sub(r"\s+", " ", raw_line).strip()
                if len(line) < 8 or len(line) > 260:
                    continue
                if ":" in line or "=" in line or pattern.search(line):
                    entry = f"[{fname} | {page_label}] {line}"
                    if used + len(entry) > max_chars:
                        return "\n".join(highlights)
                    highlights.append(entry)
                    used += len(entry) + 1
    return "\n".join(highlights)


def search_documents(query: str = "", **kwargs) -> str:
    """Search .pdf, .txt, and .docx files in uploads_temp/ and documents/ using BM25 and exam mode."""
    primary_q = pick_arg(query, kwargs, "topic", "search")
    file_hint = pick_arg("", kwargs, "filename", "file_name", "file_path", "path", "attached_file")
    combined_raw = f"{file_hint} {primary_q}".strip()

    target_paths: list[str] = []
    matched_stem_tokens: set[str] = set()
    if file_hint:
        resolved = resolve_local_file(file_hint, extensions=_DOC_EXTENSIONS, include_temp=True)
        if resolved:
            target_paths.append(resolved)
            matched_stem_tokens.update(_tokenize(normalize_name(os.path.basename(resolved))))

    available_doc_files = (
        [
            os.path.join(DOCUMENTS_DIR, f)
            for f in sorted(os.listdir(DOCUMENTS_DIR), key=str.lower)
            if os.path.isfile(os.path.join(DOCUMENTS_DIR, f)) and f.lower().endswith(_DOC_EXTENSIONS)
        ]
        if os.path.isdir(DOCUMENTS_DIR)
        else []
    )
    available_temp_files = (
        [
            os.path.join(UPLOADS_TEMP_DIR, f)
            for f in sorted(os.listdir(UPLOADS_TEMP_DIR), key=str.lower)
            if os.path.isfile(os.path.join(UPLOADS_TEMP_DIR, f)) and f.lower().endswith(_DOC_EXTENSIONS)
        ]
        if os.path.isdir(UPLOADS_TEMP_DIR)
        else []
    )
    all_candidate_paths = available_temp_files + available_doc_files
    if not all_candidate_paths:
        return "No .pdf, .txt, or .docx files found in 'documents/' or inline attachments."

    norm_combined = normalize_name(combined_raw)
    combined_tokens = set(_tokenize(norm_combined))

    if not target_paths and norm_combined:
        for fpath in all_candidate_paths:
            fname = os.path.basename(fpath)
            norm_fname = normalize_name(fname)
            fname_tokens = [t for t in _tokenize(norm_fname) if t not in _STOP_WORDS]
            if norm_fname and norm_fname in norm_combined:
                target_paths.append(fpath)
                matched_stem_tokens.update(fname_tokens)
                continue
            non_trivial = [t for t in fname_tokens if len(t) >= 2]
            if non_trivial and sum(1 for t in non_trivial if t in combined_tokens) >= max(1, len(non_trivial) - 1):
                if any(t in combined_tokens for t in non_trivial) and (
                    len(non_trivial) == 1 or sum(1 for t in non_trivial if t in combined_tokens) >= 2
                ):
                    target_paths.append(fpath)
                    matched_stem_tokens.update(fname_tokens)

    if not target_paths:
        target_paths = all_candidate_paths

    exam_mode = any(trig in combined_raw.lower() for trig in _EXAM_TRIGGERS)
    topic_keywords = [
        tok for tok in _tokenize(norm_combined)
        if tok not in _STOP_WORDS and tok not in matched_stem_tokens and len(tok) > 1
    ]

    file_pages: list[tuple[str, list[tuple[str, str]]]] = []
    scanned_notices: list[str] = []
    total_files = max(1, len(target_paths))
    for f_idx, fpath in enumerate(target_paths, start=1):
        fname = os.path.basename(fpath)
        report_real_progress("search_documents", f"Indexing {fname}", f_idx, total_files)
        try:
            pages, is_scanned = extract_document_pages(fpath)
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
        names = ", ".join(os.path.basename(p) for p in target_paths)
        return f"No extractable text found in documents ({names})."

    all_chunks: list[tuple[str, str, str]] = []
    for fname, pages in file_pages:
        for page_label, txt in pages:
            for part_idx, chunk in enumerate(_chunk_text(txt, chunk_size=600, overlap=100), start=1):
                loc = page_label if part_idx == 1 else f"{page_label} (Part {part_idx})"
                all_chunks.append((fname, loc, chunk))

    exam_directive = (
        "[EXAM POINT-OF-VIEW DIRECTIVE: Structure your answer specifically for university exam preparation using these sections:\n"
        "1. Core Definitions & Key Terms\n"
        "2. Detailed Concept Breakdown (Bullet Points)\n"
        "3. Important Formulas / Comparisons / Diagrams (if present)\n"
        "4. Likely Exam Questions (Short 2-Mark & Long Essay Questions) with exact [Page X] citations.]\n\n"
        if exam_mode
        else ""
    )

    if not topic_keywords:
        sections: list[str] = []
        if exam_directive:
            sections.append(exam_directive)
            highlights = _extract_exam_highlights(file_pages, max_chars=2400)
            if highlights:
                sections.append("=== Key Structured Definitions, Formulas & Headings ===\n" + highlights + "\n\n")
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

    top_ranked = _bm25_rank_chunks(all_chunks, topic_keywords, top_k=6)
    if top_ranked:
        parts = [exam_directive] if exam_directive else []
        if exam_mode:
            highlights = _extract_exam_highlights(file_pages, max_chars=1800)
            if highlights:
                parts.append("=== Multi-Page Exam Highlights ===\n" + highlights)
        parts.extend(
            f"--- [{fname} | {loc} | bm25={score:.2f}] ---\n{chunk}"
            for score, fname, loc, chunk in top_ranked
        )
        if scanned_notices:
            parts.append("\n".join(scanned_notices))
        return "\n\n".join(parts).strip()

    if len(target_paths) < len(all_candidate_paths) or exam_mode:
        preview_parts = [exam_directive] if exam_directive else []
        budget = 4500
        for fname, pages in file_pages:
            for page_label, txt in pages:
                if budget <= 0:
                    break
                piece = f"[{fname} | {page_label}]\n{txt[:budget]}\n\n"
                preview_parts.append(piece)
                budget -= len(piece)
        return "".join(preview_parts).strip()

    avail_names = ", ".join(os.path.basename(p) for p in all_candidate_paths)
    return f"No matching chunks found in documents for '{combined_raw}'. Available readable files: {avail_names}."
