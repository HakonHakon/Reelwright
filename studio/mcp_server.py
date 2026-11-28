#!/usr/bin/env python3
"""RealWright's local MCP server (stdio) for rendering takes with Higgsfield via Claude chat.

Add it to the Claude desktop app (see STUDIO.md, "Higgsfield via Claude chat"):

    "realwright": {"command": "python3", "args": ["/path/to/Reelwright/studio/mcp_server.py"]}

It is a thin proxy over the running Studio's /api/claude-bridge endpoints, standard
library only, so it runs with any Python 3.10+. Set REALWRIGHT_URL when the Studio
is not on http://127.0.0.1:8020.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("REALWRIGHT_URL", "http://127.0.0.1:8020").rstrip("/")
VERSION = "1.0.0"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = """RealWright is the user's local film studio. Its Takes tab queues image-to-video takes \
for you to render with the user's Higgsfield connector, because Higgsfield's unlimited trial works \
here but not in the RealWright app itself.

When the user asks you to render pending RealWright takes, render EVERY queued take without stopping \
to ask, then report which shots got new takes. Call list_pending_takes, then for each request work \
through these steps, and when you finish one call list_pending_takes again and keep going until it is \
empty. You may run several takes at once, but give each its own request_id throughout.

For one request:
1. claim_take(request_id).
2. Higgsfield media_upload with filename = frame_filename and content_type = frame_content_type.
3. upload_take_frame(request_id, upload_url) with the exact upload_url from step 2. RealWright PUTs \
the frame from the user's disk; do not upload it yourself.
4. Higgsfield media_confirm with that media_id and type "image".
4b. If the request has audio_filename (the shot's audio, so the mouth follows the track): Higgsfield \
media_upload with filename = audio_filename and content_type = audio_content_type; upload_take_audio(\
request_id, that upload_url, content_type = the content_type media_upload returned for that slot); \
Higgsfield media_confirm with that media_id and type "audio". Add it to medias as {"value": \
audio_media_id, "role": audio_role} and set params.mode to the request's "mode" (e.g. "omni_reference") \
and params.generate_audio = false (the studio plays the real song).
5. Higgsfield generate_video with params: model, prompt, duration = duration_seconds, aspect_ratio, \
mode (from step 4b if given), generate_audio (from step 4b if given), medias = [{"value": media_id, \
"role": "start_image"}] plus the audio media from step 4b when present (use the model's image role if \
it differs), use_unlim = true. Never fall back to paid credits unless the user says so. If Higgsfield \
says the model is not in the trial, call fail_take with that reason and move on.
6. record_higgsfield_job(request_id, job_id) right away.
7. Higgsfield jobs_wait; each time it returns, call report_take_progress(request_id, "generating", \
percent) with any progress Higgsfield gives (otherwise omit percent). When it is terminal, call \
complete_take(request_id, video_url, job_id) with the finished video's https URL. On failure call \
fail_take(request_id, reason).
If a request already has higgsfield_job_id, skip to step 7 with that job instead of generating again."""

TOOLS = [
    {
        "name": "list_pending_takes",
        "description": "List RealWright takes queued for Higgsfield via Claude: shot, prompt, model, "
                       "duration, aspect ratio and frame file details. Set include_failed to also see failed ones.",
        "inputSchema": {"type": "object", "properties": {
            "include_failed": {"type": "boolean", "description": "Also list failed requests."}}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "claim_take",
        "description": "Mark a queued take as being rendered by this chat, so another chat does not render it twice.",
        "inputSchema": {"type": "object", "required": ["request_id"], "properties": {
            "request_id": {"type": "string"}}},
    },
    {
        "name": "upload_take_frame",
        "description": "RealWright uploads the take's first frame from the user's disk to a Higgsfield "
                       "presigned upload_url (from Higgsfield media_upload). Pass the upload_url exactly as returned.",
        "inputSchema": {"type": "object", "required": ["request_id", "upload_url"], "properties": {
            "request_id": {"type": "string"},
            "upload_url": {"type": "string", "description": "https://upload.higgsfield.ai/... presigned URL"},
            "content_type": {"type": "string", "description": "Defaults to the frame's own type."}}},
    },
    {
        "name": "upload_take_audio",
        "description": "RealWright uploads the take's driving audio (for audio lip-sync) from disk to a Higgsfield "
                       "presigned upload_url. Only for requests whose list entry has audio_filename.",
        "inputSchema": {"type": "object", "required": ["request_id", "upload_url"], "properties": {
            "request_id": {"type": "string"},
            "upload_url": {"type": "string", "description": "https://upload.higgsfield.ai/... presigned URL"},
            "content_type": {"type": "string", "description": "Defaults to the audio's own type."}}},
    },
    {
        "name": "record_higgsfield_job",
        "description": "Save the Higgsfield job id for a take as soon as generate_video returns it, so a "
                       "later chat can resume waiting instead of generating again.",
        "inputSchema": {"type": "object", "required": ["request_id", "higgsfield_job_id"], "properties": {
            "request_id": {"type": "string"}, "higgsfield_job_id": {"type": "string"}}},
    },
    {
        "name": "report_take_progress",
        "description": "Update a take's progress in RealWright while it renders: stage is preparing, "
                       "uploading, generating or downloading; percent is 0-100 if Higgsfield gives one.",
        "inputSchema": {"type": "object", "required": ["request_id", "stage"], "properties": {
            "request_id": {"type": "string"},
            "stage": {"type": "string", "enum": ["preparing", "uploading", "generating", "downloading"]},
            "percent": {"type": "number", "description": "0-100; omit if unknown."}}},
    },
    {
        "name": "complete_take",
        "description": "Hand the finished Higgsfield video back. RealWright downloads it and adds it to the shot as a new take.",
        "inputSchema": {"type": "object", "required": ["request_id", "video_url"], "properties": {
            "request_id": {"type": "string"},
            "video_url": {"type": "string", "description": "https URL of the finished video from jobs_wait"},
            "higgsfield_job_id": {"type": "string"},
            "model": {"type": "string", "description": "The model actually used, if different."}}},
    },
    {
        "name": "fail_take",
        "description": "Report that a take could not be rendered, with the reason. The user can retry it from the Takes tab.",
        "inputSchema": {"type": "object", "required": ["request_id", "error"], "properties": {
            "request_id": {"type": "string"}, "error": {"type": "string"}}},
    },
]


def _call_studio(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("detail")
        except (ValueError, AttributeError):
            detail = None
        raise RuntimeError(detail or f"RealWright returned HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"RealWright Studio is not reachable at {BASE}. Start it, then try again.") from exc


def _quote(value: str) -> str:
    return urllib.request.quote(str(value or ""), safe="")


def call_tool(name: str, args: dict):
    rid = _quote(args.get("request_id", ""))
    if name == "list_pending_takes":
        query = "?include_failed=true" if args.get("include_failed") else ""
        takes = _call_studio("GET", "/api/claude-bridge/takes" + query)
        return {"pending": takes, "count": len(takes)}
    if name == "claim_take":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/claim", {})
    if name == "upload_take_frame":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/upload_frame",
                            {"upload_url": args.get("upload_url", ""), "content_type": args.get("content_type", "")})
    if name == "upload_take_audio":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/upload_audio",
                            {"upload_url": args.get("upload_url", ""), "content_type": args.get("content_type", "")})
    if name == "record_higgsfield_job":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/job",
                            {"higgsfield_job_id": args.get("higgsfield_job_id", "")})
    if name == "report_take_progress":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/progress",
                            {"stage": args.get("stage", ""), "percent": args.get("percent")})
    if name == "complete_take":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/complete", {
            "video_url": args.get("video_url", ""), "higgsfield_job_id": args.get("higgsfield_job_id", ""),
            "model": args.get("model", "")})
    if name == "fail_take":
        return _call_studio("POST", f"/api/claude-bridge/takes/{rid}/fail", {"error": args.get("error", "")})
    raise KeyError(name)


def handle(message: dict) -> dict | None:
    method, msg_id = message.get("method"), message.get("id")
    if msg_id is None:  # notifications need no answer
        return None

    def reply(result):
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method == "initialize":
        asked = (message.get("params") or {}).get("protocolVersion")
        return reply({
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "realwright", "title": "RealWright Studio", "version": VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return reply({})
    if method == "tools/list":
        return reply({"tools": TOOLS})
    if method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name")
        if name not in {t["name"] for t in TOOLS}:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
        try:
            result = call_tool(name, params.get("arguments") or {})
            if name == "list_pending_takes" and not result["count"]:
                result["note"] = "Nothing is queued. Queue takes in RealWright's Takes tab with a 'via Claude chat' video model."
            text, error = json.dumps(result, indent=1), False
        except Exception as exc:  # report every failure to the model as a tool error
            text, error = str(exc), True
        return reply({"content": [{"type": "text", "text": text}], "isError": error})
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            response = handle(message) if isinstance(message, dict) else None
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
