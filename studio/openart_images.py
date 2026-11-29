"""OpenArt image-model discovery and routing for the Frames page."""
from __future__ import annotations

import os
from io import BytesIO

from PIL import Image

from . import openart, openart_mcp

CLI_PREFIX = "openart_cli_image:"
MCP_PREFIX = "openart_mcp_image:"
MCP_PROMPT_LIMIT = 2500


def validate_prompt(prompt: str) -> None:
    length = len(str(prompt or ""))
    if length > MCP_PROMPT_LIMIT:
        raise ValueError(
            f"This OpenArt model accepts prompts up to {MCP_PROMPT_LIMIT} characters; this shot is {length}. "
            "Shorten the shot description or project style before requesting approval."
        )


def resolve_refs(refs: list[str] | None) -> list[str]:
    """Absolute paths of the reference images. Callers pass project media paths ("series/..."); they used to be
    checked relative to the server's working directory, so every reference was silently dropped and OpenArt ran
    the paid generation as text-to-image. A missing reference is now an error before anything is submitted."""
    from . import store
    out, missing = [], []
    for ref in refs or []:
        path = ref if os.path.isabs(ref) else store.abs_media(ref)
        (out if os.path.isfile(path) else missing).append(path)
    if missing:
        raise ValueError(f"Reference image(s) missing on disk: {', '.join(os.path.basename(m) for m in missing)}. "
                         "Nothing was submitted.")
    return out


def fit(prompt: str, removable: list | None = None) -> str:
    """The prompt shortened to OpenArt's limit, least important parts first (see prompts.fit_prompt)."""
    from . import prompts
    return prompts.fit_prompt(prompt, MCP_PROMPT_LIMIT, removable)


def parse_source(source: str) -> tuple[str, str] | None:
    source = str(source or "")
    for prefix, engine in ((CLI_PREFIX, "openart_cli_image"), (MCP_PREFIX, "openart_mcp_image")):
        if source.startswith(prefix) and source[len(prefix):].strip():
            return engine, source[len(prefix):].strip()
    return None


def is_source(source: str) -> bool:
    return parse_source(source) is not None


def choices(force: bool = False) -> list[dict]:
    """Expose image models only from the one active OpenArt connection."""
    active = openart_mcp.active_connection()
    if active == "mcp" and openart_mcp.status().get("connected"):
        models = openart_mcp.image_models(force)
        return [{"source": MCP_PREFIX + item["id"], "label": item["name"], "ready": True,
                 "conn": "openart_mcp", "engine": item["engine"], "model": item["id"]} for item in models]
    if active == "cli" and openart.status().get("connected"):
        models = openart.image_models(force)
        return [{"source": CLI_PREFIX + item["id"], "label": item["name"], "ready": True,
                 "conn": "openart_cli", "engine": item["engine"], "model": item["id"]} for item in models]
    return []


def validate_source(source: str) -> tuple[str, str]:
    parsed = parse_source(source)
    if not parsed:
        raise ValueError("Choose a discovered OpenArt image model.")
    engine, model = parsed
    if engine == "openart_cli_image":
        if not openart.status().get("connected"):
            raise ValueError("OpenArt CLI is not the active connection. Switch to CLI from Studio → Models.")
        models = openart.image_models()
    else:
        if not openart_mcp.status().get("connected"):
            raise ValueError("OpenArt MCP is not the active connection. Switch to MCP from Studio → Models.")
        models = openart_mcp.image_models()
    if model not in {item["id"] for item in models}:
        raise ValueError("That OpenArt image model is no longer available. Refresh Models and choose it again.")
    return engine, model


def options(engine: str, model: str, mode: str, aspect: str = "16:9") -> dict:
    if engine == "openart_mcp_image":
        return openart_mcp.image_options(model, mode, aspect)
    return {"supported": {}, "defaults": {}}


def quote(engine: str, model: str, mode: str, aspect: str = "16:9", image_options: dict | None = None) -> dict:
    if engine == "openart_cli_image":
        return openart.image_quote(model, mode)
    if engine == "openart_mcp_image":
        return openart_mcp.image_quote(model, mode, aspect, image_options)
    raise ValueError("Unknown OpenArt image connection.")


def generate(job, engine: str, model: str, mode: str, prompt: str, count: int,
             aspect: str, refs: list[str] | None = None, image_options: dict | None = None,
             ref_labels: list[str] | None = None) -> list[bytes]:
    # OpenArt image calls are always single-image requests, even if a caller passes a batch count.
    count = 1
    prompt = fit(prompt)            # safety net for every OpenArt image call (sheets, plates, playground)
    validate_prompt(prompt)
    refs = resolve_refs(refs)
    if mode == "image2image" and not refs:
        raise ValueError("This image needs reference images, but none were found; nothing was submitted.")
    if engine == "openart_cli_image":
        images = openart.generate_images(job, prompt, model, count, refs)
    elif engine == "openart_mcp_image":
        images = openart_mcp.generate_images(job, prompt, model, mode, count, aspect, refs, image_options, ref_labels)
    else:
        raise ValueError("Unknown OpenArt image connection.")
    normalized = []
    for data in images:
        with Image.open(BytesIO(data)) as image:
            output = BytesIO()
            image.convert("RGB").save(output, format="PNG", optimize=True)
            normalized.append(output.getvalue())
    return normalized
