"""Modular tools package preserving 100% backward compatibility with tools.py imports."""

from __future__ import annotations

import os
import requests
import ollama
from ddgs import DDGS
from pypdf import PdfReader

from tools.base import BASE_DIR, DB_PATH, DOCUMENTS_DIR, GENERATED_DIR, UPLOADS_TEMP_DIR
from tools.code_db import query_database, run_python
from tools.documents import extract_document_pages, open_file, search_documents
from tools.math_weather import calculator, get_currency_rate, get_current_datetime, get_weather
from tools.media_memory import generate_image, generate_video, get_saved_facts, remember_fact
from tools.web_vision import analyze_image, get_vision_model, internet_search

ALL_TOOLS = [
    calculator,
    get_weather,
    get_current_datetime,
    get_currency_rate,
    open_file,
    search_documents,
    run_python,
    query_database,
    internet_search,
    analyze_image,
    remember_fact,
    generate_image,
    generate_video,
]

AVAILABLE_TOOLS = {func.__name__: func for func in ALL_TOOLS}

__all__ = [
    "ALL_TOOLS",
    "AVAILABLE_TOOLS",
    "BASE_DIR",
    "DB_PATH",
    "DDGS",
    "DOCUMENTS_DIR",
    "GENERATED_DIR",
    "PdfReader",
    "UPLOADS_TEMP_DIR",
    "analyze_image",
    "calculator",
    "extract_document_pages",
    "generate_image",
    "generate_video",
    "get_currency_rate",
    "get_current_datetime",
    "get_saved_facts",
    "get_vision_model",
    "get_weather",
    "internet_search",
    "ollama",
    "open_file",
    "os",
    "query_database",
    "remember_fact",
    "requests",
    "run_python",
    "search_documents",
]
