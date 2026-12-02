"""Small, secret-safe ElevenLabs API client for character casting and speech synthesis."""
import os
from urllib.parse import quote

import requests

from . import cloud

BASE = "https://api.elevenlabs.io"


class ElevenLabsError(RuntimeError):
    pass


def key() -> tuple[str, str]:
    env = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if env:
        return env, "env"
    saved = cloud._read_secrets().get("elevenlabs", "")
    return (saved.strip(), "saved" if saved else "")


def status() -> dict:
    _key, source = key()
    return {"ready": bool(source), "source": source}


def request(method: str, path: str, **kwargs):
    token, _source = key()
    if not token:
        raise ElevenLabsError("Add an ElevenLabs API key on the AI models page first.")
    try:
        response = requests.request(method, BASE + path, headers={"xi-api-key": token}, timeout=90, **kwargs)
    except requests.RequestException as exc:
        raise ElevenLabsError(f"Could not reach ElevenLabs: {exc}") from None
    if not response.ok:
        try:
            detail = response.json().get("detail") or {}
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
        except (ValueError, AttributeError):
            message = ""
        raise ElevenLabsError(f"ElevenLabs returned HTTP {response.status_code}"
                              + (f": {message[:280]}" if message else ". Check the key, account access, and voice/model."))
    return response


def voices(search: str = "", voice_ids: list[str] | None = None) -> list[dict]:
    params = {"page_size": 100, "include_total_count": False}
    if search.strip():
        params["search"] = search.strip()[:100]
    if voice_ids:
        params["voice_ids"] = voice_ids[:100]
    found = []
    for _page in range(10 if search.strip() or voice_ids else 1):
        data = request("GET", "/v2/voices", params=params).json()
        for voice in data.get("voices") or []:
            found.append({k: voice.get(k) for k in ("voice_id", "name", "category", "description", "labels", "preview_url")})
        token = data.get("next_page_token")
        if voice_ids or not data.get("has_more") or not token:
            break
        params["next_page_token"] = token
    return found


def speech(voice_id: str, body: dict):
    return request("POST", f"/v1/text-to-speech/{quote(voice_id, safe='')}",
                   params={"output_format": "mp3_44100_128"}, json=body)
