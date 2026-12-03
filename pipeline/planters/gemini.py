"""Thin REST client for Gemini: JSON vision judgements and image edits.

Plain HTTP instead of the SDK so every request is visible and easy to log."""
from __future__ import annotations

import base64
import json
import time

import httpx

from . import config

BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiError(RuntimeError):
    """An error response from the Gemini API; status_code lets callers tell fatal from transient."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def _headers() -> dict:
    return {"x-goog-api-key": config.GEMINI_API_KEY, "Content-Type": "application/json"}


def _post(url: str, body: dict, timeout: float = 120) -> dict:
    for attempt in range(3):
        r = httpx.post(url, headers=_headers(), json=body, timeout=timeout)
        if r.status_code in (429, 500, 503) and attempt < 2:
            time.sleep(4 * (attempt + 1))
            continue
        if r.status_code >= 400:
            raise GeminiError(r.status_code, f"Gemini {r.status_code}: {r.text[:400]}")
        return r.json()
    raise RuntimeError("unreachable")


def judge(prompt: str, images: list[tuple[bytes, str]], model: str | None = None) -> dict:
    """Ask a vision model a question about images; return its JSON answer."""
    parts: list[dict] = [{"text": prompt}]
    for data, mime in images:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}})
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    j = _post(f"{BASE}/models/{model or config.GEMINI_VISION_MODEL}:generateContent", body)
    text = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
    text = text.strip().removeprefix("```json").removesuffix("```").strip()
    return json.loads(text)


def _find_image(obj) -> bytes | None:
    """Walk any response shape and return the first base64 image payload."""
    if isinstance(obj, dict):
        mime = obj.get("mime_type") or obj.get("mimeType") or ""
        if mime.startswith("image/") and isinstance(obj.get("data"), str):
            return base64.b64decode(obj["data"])
        for v in obj.values():
            found = _find_image(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_image(v)
            if found:
                return found
    return None


def edit_image(prompt: str, images: list[tuple[bytes, str]], model: str | None = None) -> bytes:
    """Image edit. Tries the Interactions API (current docs), then generateContent."""
    model = model or config.GEMINI_IMAGE_MODEL
    try:
        body = {
            "model": model,
            "input": [{"type": "text", "text": prompt}]
            + [{"type": "image", "mime_type": m, "data": base64.b64encode(d).decode()} for d, m in images],
            "response_format": {"type": "image", "mime_type": "image/png", "aspect_ratio": "1:1"},
        }
        img = _find_image(_post(f"{BASE}/interactions", body, timeout=180))
        if img:
            return img
    except RuntimeError:
        pass
    parts: list[dict] = [{"text": prompt}] + [
        {"inline_data": {"mime_type": m, "data": base64.b64encode(d).decode()}} for d, m in images
    ]
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}}
    img = _find_image(_post(f"{BASE}/models/{model}:generateContent", body, timeout=180))
    if not img:
        raise RuntimeError("image model returned no image")
    return img
