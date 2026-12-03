"""OAuth connection and lightweight client for OpenArt's remote MCP server."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from urllib.parse import urlencode, urlsplit
from decimal import Decimal, ROUND_HALF_UP

import requests
from PIL import Image
from io import BytesIO

from . import settings

MCP_URL = "https://mcp.openart.ai/mcp"
RESOURCE = MCP_URL
AUTH_SERVER_METADATA = "https://openart.ai/.well-known/oauth-authorization-server"
_SECRET_KEY = "openart_mcp"
_ACTIVE_KEY = "openart_active_connection"
_lock = threading.RLock()
_MODELS_LOCK = threading.RLock()
_MODELS_CACHE: tuple[float, dict] | None = None


class OpenArtMCPError(RuntimeError):
    pass


def _secrets_path() -> str:
    return os.path.join(settings.DATA_ROOT, "secrets.json")


def _secrets_lock():
    from . import cloud
    return cloud._lock


def _read_secret_file() -> dict:
    try:
        with open(_secrets_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_secrets() -> dict:
    with _secrets_lock():
        return _read_secret_file()


def _write_secrets(data: dict) -> None:
    path = _secrets_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + "." + uuid.uuid4().hex + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _record() -> dict:
    return _read_secrets().get(_SECRET_KEY, {})


def _save_record(record: dict | None) -> None:
    with _secrets_lock():
        data = _read_secret_file()
        if record is None:
            data.pop(_SECRET_KEY, None)
        else:
            data[_SECRET_KEY] = record
        _write_secrets(data)


def active_connection() -> str | None:
    value = _read_secrets().get(_ACTIVE_KEY)
    return value if value in ("cli", "mcp") else None


def set_active_connection(value: str | None) -> None:
    global _MODELS_CACHE
    if value not in (None, "cli", "mcp"):
        raise OpenArtMCPError("Unknown OpenArt connection type.")
    with _secrets_lock():
        data = _read_secret_file()
        if value:
            data[_ACTIVE_KEY] = value
        else:
            data.pop(_ACTIVE_KEY, None)
        _write_secrets(data)
    _MODELS_CACHE = None


def status() -> dict:
    record = _record()
    if active_connection() == "cli":
        return {"connected": False, "expires_at": None, "server": MCP_URL,
                "note": "OpenArt CLI is the active connection. Switch to MCP to use MCP models."}
    if not record.get("access_token"):
        pending = record.get("oauth_pending") or {}
        is_pending = bool(pending and time.time() - float(pending.get("created_at") or 0) < 600)
        return {"connected": False, "pending": is_pending, "expires_at": None, "server": MCP_URL,
                **({"note": "OpenArt MCP sign-in is waiting for browser approval."} if is_pending else {})}
    return {"connected": True, "expires_at": record.get("expires_at"), "server": MCP_URL}


def begin_authorization(redirect_uri: str) -> str:
    if not redirect_uri.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise OpenArtMCPError("OpenArt MCP sign-in must return to Reelwright on this computer.")
    try:
        meta_response = requests.get(AUTH_SERVER_METADATA, timeout=15)
        meta_response.raise_for_status()
        meta = meta_response.json()
        registration_url = meta.get("registration_endpoint")
        if not registration_url:
            raise OpenArtMCPError("OpenArt did not publish an OAuth client-registration endpoint.")
        registration = requests.post(registration_url, json={
            "client_name": "Reelwright",
            "application_type": "native",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }, timeout=20)
        registration.raise_for_status()
        client = registration.json()
        if not client.get("client_id"):
            raise OpenArtMCPError("OpenArt OAuth registration returned no client ID.")
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(32)
        with _lock:
            _save_record({"oauth_pending": {
                "client_id": client["client_id"], "redirect_uri": redirect_uri,
                "code_verifier": verifier, "state": state, "created_at": time.time(),
            }})
        params = {
            "response_type": "code", "client_id": client["client_id"],
            "redirect_uri": redirect_uri, "scope": "full_access", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
            "resource": RESOURCE,
        }
        return meta["authorization_endpoint"] + "?" + urlencode(params)
    except requests.RequestException as exc:
        raise OpenArtMCPError(f"Could not start OpenArt MCP sign-in: {exc}") from exc


def finish_authorization(code: str, state: str, error: str = "") -> None:
    if error:
        raise OpenArtMCPError("OpenArt MCP authorization was not completed.")
    with _lock:
        if active_connection() != "mcp":
            raise OpenArtMCPError("OpenArt MCP connection was replaced. Start the MCP connection again.")
        record = _record()
        pending = record.get("oauth_pending") or {}
        if not pending or not secrets.compare_digest(str(pending.get("state", "")), str(state or "")):
            raise OpenArtMCPError("OpenArt MCP sign-in state did not match. Start the connection again.")
        if time.time() - float(pending.get("created_at", 0)) > 600:
            raise OpenArtMCPError("OpenArt MCP sign-in expired. Start the connection again.")
        try:
            meta = requests.get(AUTH_SERVER_METADATA, timeout=15).json()
            response = requests.post(meta["token_endpoint"], data={
                "grant_type": "authorization_code", "client_id": pending["client_id"],
                "code": code, "redirect_uri": pending["redirect_uri"],
                "code_verifier": pending["code_verifier"], "resource": RESOURCE,
            }, timeout=20)
            response.raise_for_status()
            token = response.json()
        except requests.RequestException as exc:
            raise OpenArtMCPError(f"OpenArt MCP token exchange failed: {exc}") from exc
        if not token.get("access_token"):
            raise OpenArtMCPError("OpenArt MCP token exchange returned no access token.")
        _save_record({
            "client_id": pending["client_id"], "access_token": token["access_token"],
            "refresh_token": token.get("refresh_token"),
            "expires_at": time.time() + int(token.get("expires_in") or 3600),
            "scope": token.get("scope", "full_access"),
        })


def _access_token() -> str:
    with _lock:
        record = _record()
        token = record.get("access_token")
        if token and float(record.get("expires_at") or 0) > time.time() + 60:
            return token
        refresh = record.get("refresh_token")
        if not refresh or not record.get("client_id"):
            raise OpenArtMCPError("Connect OpenArt MCP in Studio → Video models first.")
        try:
            meta = requests.get(AUTH_SERVER_METADATA, timeout=15).json()
            response = requests.post(meta["token_endpoint"], data={
                "grant_type": "refresh_token", "client_id": record["client_id"],
                "refresh_token": refresh, "resource": RESOURCE,
            }, timeout=20)
            response.raise_for_status()
            new = response.json()
        except requests.RequestException as exc:
            raise OpenArtMCPError("OpenArt MCP sign-in expired. Reconnect it in Studio → Video models.") from exc
        if not new.get("access_token"):
            raise OpenArtMCPError("OpenArt MCP sign-in expired. Reconnect it in Studio → Video models.")
        record["access_token"] = new["access_token"]
        record["refresh_token"] = new.get("refresh_token") or refresh
        record["expires_at"] = time.time() + int(new.get("expires_in") or 3600)
        _save_record(record)
        return record["access_token"]


def disconnect() -> None:
    global _MODELS_CACHE
    with _lock:
        record = _record()
        if record.get("access_token") and record.get("client_id"):
            try:
                meta = requests.get(AUTH_SERVER_METADATA, timeout=10).json()
                requests.post(meta["revocation_endpoint"], data={
                    "token": record["refresh_token"] or record["access_token"],
                    "client_id": record["client_id"], "token_type_hint": "refresh_token",
                }, timeout=10)
            except requests.RequestException:
                pass
        _save_record(None)
    _MODELS_CACHE = None


def _mcp_client() -> "OpenArtMCP":
    if not status()["connected"]:
        raise OpenArtMCPError("Connect OpenArt MCP in Studio → Video models first.")
    return OpenArtMCP()


def _decode_response(response: requests.Response) -> dict:
    if "text/event-stream" not in response.headers.get("content-type", ""):
        try:
            return response.json()
        except ValueError as exc:
            raise OpenArtMCPError("OpenArt MCP returned an unreadable response.") from exc
    values = []
    for line in response.text.splitlines():
        if line.startswith("data:"):
            try:
                value = json.loads(line[5:].strip())
                values.append(value)
            except ValueError:
                continue
    if not values:
        raise OpenArtMCPError("OpenArt MCP returned an empty event stream.")
    return values[-1]


class OpenArtMCP:
    def __init__(self):
        self.token = _access_token()
        self.session_id = None
        self.protocol_version = "2025-11-25"
        self._next_id = 1
        self._initialize()

    def _post(self, body: dict, initialize: bool = False) -> requests.Response:
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if not initialize:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            response = requests.post(MCP_URL, headers=headers, json=body, timeout=60)
        except requests.RequestException as exc:
            raise OpenArtMCPError(f"Could not reach OpenArt MCP: {exc}") from exc
        if response.status_code == 401:
            raise OpenArtMCPError("OpenArt MCP authorization expired. Reconnect in Studio → Video models.")
        if response.status_code >= 400:
            raise OpenArtMCPError(f"OpenArt MCP returned HTTP {response.status_code}.")
        return response

    def _request(self, method: str, params: dict) -> dict:
        response = self._post({"jsonrpc": "2.0", "id": self._next_id,
                               "method": method, "params": params})
        self._next_id += 1
        if not response.content:
            return {}
        data = _decode_response(response)
        if data.get("error"):
            raise OpenArtMCPError(str(data["error"].get("message") or "OpenArt MCP request failed."))
        return data.get("result") or {}

    def _initialize(self) -> None:
        response = self._post({"jsonrpc": "2.0", "id": self._next_id, "method": "initialize",
            "params": {"protocolVersion": self.protocol_version, "capabilities": {},
                        "clientInfo": {"name": "Reelwright", "version": "0.9.0"}}}, initialize=True)
        self._next_id += 1
        self.session_id = response.headers.get("Mcp-Session-Id")
        if response.content:
            data = _decode_response(response)
            if data.get("error"):
                raise OpenArtMCPError(str(data["error"].get("message") or "OpenArt MCP initialization failed."))
            version = (data.get("result") or {}).get("protocolVersion")
            if version:
                self.protocol_version = version
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        result = self._request("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            content = result.get("content") or []
            message = " ".join(str(x.get("text", "")) for x in content if x.get("text"))
            raise OpenArtMCPError(message or f"OpenArt MCP tool {name} failed.")
        return result


def _payload(result: dict) -> dict:
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    for block in result.get("content") or []:
        if block.get("type") == "text":
            try:
                value = json.loads(block.get("text", ""))
                if isinstance(value, dict):
                    return value
            except (TypeError, ValueError):
                continue
    return result


def connection_details() -> dict:
    """Validate the MCP session and return safe account/model summary fields."""
    client = OpenArtMCP()
    payload = _model_catalog()
    models = payload.get("models") or []
    return {"connected": True, "server": MCP_URL, "model_count": len(models),
            "credits": payload.get("balance"), "expires_at": status().get("expires_at")}


def video_models(force: bool = False) -> list[dict]:
    """Return MCP models that accept a shot's still as their first video frame."""
    payload = _model_catalog(force)
    out = []
    for item in payload.get("models") or []:
        if not isinstance(item, dict):
            continue
        modes = (item.get("modes") or {}).get("video") or []
        if not any(mode.get("mode") == "image2video" for mode in modes if isinstance(mode, dict)):
            continue
        out.append({"engine": "openart_mcp", "id": item.get("id"),
                    "name": f"{item.get('displayName') or item.get('id')} · OpenArt MCP",
                    "available": True, "note": "", "modes": modes})
    return out


def _model_catalog(force: bool = False) -> dict:
    global _MODELS_CACHE
    with _MODELS_LOCK:
        if _MODELS_CACHE and not force and time.monotonic() - _MODELS_CACHE[0] < 300:
            return _MODELS_CACHE[1]
        payload = _payload(_mcp_client().call_tool("openart_model_list"))
        _MODELS_CACHE = (time.monotonic(), payload)
        return payload


def image_models(force: bool = False) -> list[dict]:
    """Return active MCP account models that support text-to-image or image-to-image."""
    out = []
    for item in _model_catalog(force).get("models") or []:
        if not isinstance(item, dict):
            continue
        modes = (item.get("modes") or {}).get("image") or []
        supported = [mode.get("mode") for mode in modes if isinstance(mode, dict)
                     and mode.get("mode") in ("text2image", "image2image")]
        if not supported:
            continue
        out.append({"engine": "openart_mcp_image", "id": item.get("id"),
                    "name": f"{item.get('displayName') or item.get('id')} · OpenArt MCP",
                    "available": True, "note": "", "modes": supported})
    return out


def _frame_jpeg(path: str) -> bytes:
    """Encode a bounded first frame for OpenArt's reference upload endpoint."""
    try:
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            for quality in (84, 75, 65):
                buf = BytesIO()
                image.save(buf, format="JPEG", quality=quality, optimize=True)
                if buf.tell() <= 4_000_000:
                    return buf.getvalue()
    except Exception as exc:
        raise OpenArtMCPError(f"Could not prepare the approved first frame for OpenArt MCP: {exc}") from exc
    raise OpenArtMCPError("The compressed shot frame is too large to send to OpenArt MCP.")


def _nested_value(data: dict, names: set[str]):
    if isinstance(data, dict):
        for key, value in data.items():
            if str(key).casefold() in names and value:
                return value
        for value in data.values():
            found = _nested_value(value, names)
            if found:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _nested_value(value, names)
            if found:
                return found
    return None


def _upload_frame(job, client: OpenArtMCP, path: str, purpose: str = "create-video",
                  label: str = "Reelwright approved first frame") -> dict:
    """Upload an approved local frame and wait for OpenArt's public image reference."""
    image = _frame_jpeg(path)
    filename = f"realwright_{uuid.uuid4().hex[:12]}.jpg"
    job.activity("OpenArt MCP: uploading the approved first frame…")
    signed = _payload(client.call_tool("openart_upload_sign", {
        "mediaType": "image", "filename": filename, "size": len(image),
        "contentType": "image/jpeg", "label": label, "purpose": purpose,
    }))
    sign_url = _nested_value(signed, {"signurl", "uploadurl", "upload_url"})
    access_url = _nested_value(signed, {"accessurl", "access_url", "url"})
    upload_id = _nested_value(signed, {"uploadid", "upload_id"})
    if (not sign_url or not access_url
            or urlsplit(str(sign_url)).scheme not in {"http", "https"}
            or not urlsplit(str(sign_url)).netloc
            or urlsplit(str(access_url)).scheme not in {"http", "https"}
            or not urlsplit(str(access_url)).netloc):
        raise OpenArtMCPError("OpenArt MCP did not return a usable signed upload and public image URL.")
    try:
        response = requests.put(sign_url, data=image, headers={"Content-Type": "image/jpeg"}, timeout=(20, 180))
        if response.status_code >= 400:
            raise OpenArtMCPError(f"OpenArt MCP rejected the first-frame upload (HTTP {response.status_code}).")
    except requests.RequestException as exc:
        raise OpenArtMCPError(f"Could not upload the approved first frame to OpenArt MCP ({type(exc).__name__}).") from exc

    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        job.check()
        metadata_args = {"mediaUrl": access_url, "mediaType": "image", "label": label}
        if upload_id:
            metadata_args["uploadId"] = str(upload_id)
        metadata = _payload(client.call_tool("openart_upload_metadata_get", metadata_args))
        state = str(metadata.get("status") or "").casefold()
        if state in {"rejected", "failed", "error"}:
            raise OpenArtMCPError(str(metadata.get("error") or "OpenArt MCP rejected the first-frame image."))
        visual_reference = _nested_value(metadata, {"visualreference", "visual_reference"})
        if visual_reference and state not in {"pending", "processing", "uploading"}:
            if not isinstance(visual_reference, dict):
                raise OpenArtMCPError("OpenArt MCP returned an invalid first-frame reference.")
            # The model schema requires a label per reference. Keep it aligned with the
            # prompt's Image 1 / Image 2 character mapping instead of the old shared label.
            visual_reference["label"] = label
            return visual_reference
        job.activity("OpenArt MCP: verifying the uploaded first frame…")
        time.sleep(3)
    raise OpenArtMCPError("OpenArt MCP did not accept the first-frame upload in time.")


_REF_CACHE_TTL = 30 * 24 * 3600
_ref_cache_lock = threading.Lock()


def _ref_cache_path() -> str:
    return os.path.join(settings.DATA_ROOT, "openart_ref_cache.json")


def _ref_cache_read() -> dict:
    try:
        with open(_ref_cache_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def reference(job, client: "OpenArtMCP", path: str, purpose: str = "create-video", label: str = "") -> dict:
    """An OpenArt visual reference for a local image, uploaded once per image content and reused afterwards
    (character photos and plates go into every shot; re-uploading them each time was slow and redundant)."""
    with open(path, "rb") as f:
        key = hashlib.sha256(f.read()).hexdigest() + ":" + purpose
    label = label or "Reelwright reference"
    with _ref_cache_lock:
        hit = _ref_cache_read().get(key)
    if hit and time.time() - float(hit.get("created") or 0) < _REF_CACHE_TTL and isinstance(hit.get("reference"), dict):
        return {**hit["reference"], "label": label}
    ref = _upload_frame(job, client, path, purpose=purpose, label=label)
    with _ref_cache_lock:
        data = _ref_cache_read()
        now = time.time()
        data = {k: v for k, v in data.items() if now - float(v.get("created") or 0) < _REF_CACHE_TTL}
        data[key] = {"reference": ref, "created": now, "file": os.path.basename(path)}
        tmp = _ref_cache_path() + "." + uuid.uuid4().hex + ".tmp"
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, _ref_cache_path())
    return ref


VIDEO_MODES = ("image2video", "element2video")


def _form_properties(schema: dict, needed: str) -> dict:
    """Properties of a model form; some forms are an anyOf of variants, so take the one that has the input."""
    if schema.get("properties"):
        return schema["properties"]
    for variant in schema.get("anyOf") or schema.get("oneOf") or []:
        if isinstance(variant, dict) and needed in (variant.get("properties") or {}):
            return variant["properties"]
    return {}


def _schema_for(model: str, mode: str = "image2video") -> tuple[dict, dict]:
    if mode not in VIDEO_MODES:
        raise OpenArtMCPError(f"Unknown OpenArt video mode: {mode}.")
    needed = "startFrame" if mode == "image2video" else "visualReferences"
    form = _payload(_mcp_client().call_tool("openart_model_form_get", {"model": model, "mode": mode}))
    schema = form.get("jsonSchema") or {}
    props = _form_properties(schema, needed)
    if needed not in props:
        raise OpenArtMCPError(f"{model} does not expose {'a first-frame' if mode == 'image2video' else 'a reference-image'} "
                              "input through OpenArt MCP.")
    return props, schema


def video_modes(model: str) -> list[str]:
    """The Reelwright-usable video modes this model offers (image2video, element2video)."""
    for item in video_models():
        if item["id"] == model:
            return [m.get("mode") if isinstance(m, dict) else m for m in item.get("modes") or []
                    if (m.get("mode") if isinstance(m, dict) else m) in VIDEO_MODES]
    return []


def max_references(model: str) -> int:
    props, _ = _schema_for(model, "element2video")
    return max(1, int(props["visualReferences"].get("maxItems") or 4))


def _config_params(props: dict, seconds: int, aspect: str) -> dict:
    # Fixed settings (Veo's element mode, an 8 s duration) must be sent as the form states them.
    params = {key: spec["const"] for key, spec in props.items()
              if isinstance(spec, dict) and "const" in spec and key not in {"prompt", "startFrame", "visualReferences"}}
    if "duration" in props and "const" not in props["duration"]:
        rule = props["duration"]
        choices = rule.get("enum") or []
        value = int(round(seconds))
        if choices:
            nums = [int(x) for x in choices if str(x).isdigit()]
            if nums: value = min(nums, key=lambda x: abs(x - value))
        else:
            value = max(int(rule.get("minimum", 1)), min(int(rule.get("maximum", 30)), value))
        params["duration"] = value
    if "resolution" in props:
        rule = props["resolution"]
        choices = rule.get("enum") or []
        default = rule.get("default")
        if default is not None:
            params["resolution"] = default
        elif choices:
            params["resolution"] = choices[0]
    if "aspectRatio" in props:
        choices = props["aspectRatio"].get("enum") or []
        params["aspectRatio"] = aspect if not choices or aspect in choices else choices[0]
    elif "aspect_ratio" in props:
        params["aspect_ratio"] = aspect
    if "videoCount" in props:
        params["videoCount"] = 1
    if "promptExpansionMode" in props and props["promptExpansionMode"].get("default"):
        params["promptExpansionMode"] = props["promptExpansionMode"]["default"]
    return params


def quote_params(model: str, seconds: int, aspect: str, mode: str = "image2video") -> dict:
    """Build only billable settings for a free price quote; never send shot content."""
    props, _ = _schema_for(model, mode)
    return _config_params(props, seconds, aspect)


def generation_params(model: str, prompt: str, first_frame: dict, seconds: int, aspect: str,
                      end_frame: dict | None = None) -> dict:
    props, _ = _schema_for(model)
    params = _config_params(props, seconds, aspect)
    params.update({"prompt": prompt, "startFrame": first_frame})
    if end_frame and "endFrame" in props:
        params["endFrame"] = end_frame       # the shot's planned last frame (e.g. a face only seen at the end)
    return params


def supports_end_frame(model: str) -> bool:
    try:
        return "endFrame" in _schema_for(model)[0]
    except OpenArtMCPError:
        return False


def element_params(model: str, prompt: str, references: list[dict], seconds: int, aspect: str) -> dict:
    props, _ = _schema_for(model, "element2video")
    limit = int(props["visualReferences"].get("maxItems") or len(references) or 1)
    params = _config_params(props, seconds, aspect)
    params.update({"prompt": prompt, "visualReferences": references[:limit]})
    return params


def account_balance() -> int | None:
    return _payload(_mcp_client().call_tool("openart_model_list")).get("balance")


def model_quote(model: str, params: dict, mode: str = "image2video") -> dict:
    payload = _payload(_mcp_client().call_tool("openart_model_cost", {
        "model": model, "mode": mode, "params": params,
    }))
    item = next((row for row in payload.get("items") or []
                 if row.get("model") == model and row.get("mode") == mode), None)
    if not item or item.get("totalCredits") is None:
        raise OpenArtMCPError("OpenArt MCP did not return a credit estimate; generation is blocked.")
    unit = int(item.get("unitCredits") or item["totalCredits"])
    quantity = int(item.get("quantity") or 1)
    note = str(payload.get("pricingNote") or "").casefold()
    qualifies = "this account qualifies" in note and "10% less" in note
    per_unit = int((Decimal(unit) * Decimal("0.9")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if qualifies else unit
    return {"model": model, "mode": mode, "credits_per_generation": per_unit * quantity,
            "list_price": int(item["totalCredits"]), "balance": payload.get("balance"),
            "config": item.get("config") or {}}


def _image_config(model: str, mode: str, aspect: str, prompt: str = "", references: list[dict] | None = None,
                  image_options: dict | None = None) -> dict:
    form = _payload(_mcp_client().call_tool("openart_model_form_get", {"model": model, "mode": mode}))
    props = (form.get("jsonSchema") or {}).get("properties") or {}
    if not props:
        raise OpenArtMCPError(f"OpenArt MCP did not return settings for {model} ({mode}).")
    params = {key: (spec["default"] if "default" in spec else spec["const"])
              for key, spec in props.items() if isinstance(spec, dict) and ("default" in spec or "const" in spec)}
    for key, value in (image_options or {}).items():
        if key not in {"resolutionTier", "resolution", "quality"}:
            raise OpenArtMCPError(f"Unsupported OpenArt image setting: {key}.")
        spec = props.get(key)
        if not isinstance(spec, dict):
            raise OpenArtMCPError(f"{model} does not support the {key} setting.")
        choices = spec.get("enum") or []
        if choices and value not in choices:
            raise OpenArtMCPError(f"{value} is not a supported {key} option for {model}.")
        params[key] = value
    if prompt and "prompt" in props:
        params["prompt"] = prompt
    if "imageCount" in props:
        params["imageCount"] = 1
    if "aspectRatio" in props:
        choices = props["aspectRatio"].get("enum") or []
        params["aspectRatio"] = aspect if not choices or aspect in choices else props["aspectRatio"].get("default", choices[0])
    if mode == "image2image":
        if "visualReferences" not in props:
            raise OpenArtMCPError(f"{model} does not accept image references through OpenArt MCP.")
        if references is not None:
            params["visualReferences"] = references
    return params


def image_options(model: str, mode: str, aspect: str = "16:9") -> dict:
    if model not in {item["id"] for item in image_models()}:
        raise OpenArtMCPError("Choose an image model available to the active OpenArt MCP account.")
    form = _payload(_mcp_client().call_tool("openart_model_form_get", {"model": model, "mode": mode}))
    props = (form.get("jsonSchema") or {}).get("properties") or {}
    result = {"supported": {}, "defaults": {}}
    for key in ("resolutionTier", "resolution", "quality"):
        spec = props.get(key)
        if isinstance(spec, dict) and spec.get("enum"):
            result["supported"][key] = spec["enum"]
            if "default" in spec:
                result["defaults"][key] = spec["default"]
    return result


def image_quote(model: str, mode: str, aspect: str = "16:9", image_options: dict | None = None) -> dict:
    if model not in {item["id"] for item in image_models()}:
        raise OpenArtMCPError("Choose an image model available to the active OpenArt MCP account.")
    params = _image_config(model, mode, aspect, image_options=image_options)
    return model_quote(model, params, mode)


def generate_images(job, prompt: str, model: str, mode: str, count: int, aspect: str,
                    refs: list[str] | None = None, image_options: dict | None = None,
                    ref_labels: list[str] | None = None) -> list[bytes]:
    """Submit approved image jobs through OpenArt MCP, then download their image results."""
    client = _mcp_client()
    if model not in {item["id"] for item in image_models()}:
        raise OpenArtMCPError("That OpenArt MCP image model is no longer available. Refresh models and request approval.")
    missing = [p for p in (refs or []) if not os.path.isfile(p)]
    if missing:
        raise OpenArtMCPError(f"Reference image(s) not found: {', '.join(os.path.basename(m) for m in missing)}. "
                              "Nothing was submitted.")
    if mode == "image2image" and not refs:
        raise OpenArtMCPError("An image-to-image generation needs reference images; nothing was submitted.")
    reference_urls = []
    for index, path in enumerate(list(refs or [])[:8], 1):
        label = (ref_labels[index - 1] if ref_labels and index <= len(ref_labels)
                 else f"Reference image {index}")
        reference_urls.append(reference(job, client, path, purpose="create-image", label=str(label)))
    outputs = []
    for index in range(max(1, int(count))):
        job.check()
        params = _image_config(model, mode, aspect, prompt,
                               reference_urls if mode == "image2image" else None, image_options)
        job.activity(f"OpenArt MCP: submitting image {index + 1}/{count} with {model}…")
        result = _payload(client.call_tool("openart_generate_image", {
            "model": model, "mode": mode, "params": params,
        }))
        history_id = result.get("historyId")
        if not history_id:
            raise OpenArtMCPError("OpenArt MCP did not return an image generation id.")
        deadline = time.monotonic() + 30 * 60
        last_notice = 0.0
        while time.monotonic() < deadline:
            job.check()
            state = str(result.get("status") or "").upper()
            if state == "COMPLETED":
                break
            if state in {"FAILED", "CANCELLED"}:
                raise OpenArtMCPError(result.get("error") or f"OpenArt MCP image generation {state.lower()}.")
            now = time.monotonic()
            if now - last_notice >= 20:
                job.activity(f"OpenArt MCP: {state.lower() or 'processing'} image {index + 1}/{count} with {model}…")
                last_notice = now
            time.sleep(max(2, min(15, int(result.get("pollAfterSeconds") or 5))))
            result = _payload(client.call_tool("openart_creation_get", {"historyId": history_id}))
        else:
            raise OpenArtMCPError("OpenArt MCP image generation timed out. Check its creation in your OpenArt library.")
        resources = result.get("resources") or []
        ran = str(result.get("capabilityId") or "")
        if mode == "image2image" and ran.endswith(":text2image"):
            job.say(f"⚠ OpenArt ran image {index + 1} as text-to-image ({ran}): the reference images were not used, "
                    "so faces and the room will not match. Report this; do not approve this frame.")
        image = next((item for item in resources if item.get("mediaType") == "image" and item.get("url")), None)
        if not image:
            raise OpenArtMCPError("OpenArt MCP completed without returning an image URL.")
        job.activity(f"OpenArt MCP: downloading image {index + 1}/{count}…")
        try:
            response = requests.get(image["url"], timeout=(20, 180))
            response.raise_for_status()
            outputs.append(response.content)
        except requests.RequestException as exc:
            raise OpenArtMCPError(f"Could not download the OpenArt MCP image: {exc}") from exc
    job.activity(f"OpenArt MCP: saved {len(outputs)} image candidate(s).", 1.0)
    return outputs


def generate(job, first_frame: str, prompt: str, model: str, seconds: float, aspect: str,
             out_dir: str, mode: str = "image2video", references: list[tuple[str, str]] | None = None,
             on_submit=None, resume_history_id: str = "", end_frame: str = "") -> tuple[str, float, str]:
    """Submit and collect one approved generation through OpenArt MCP.

    mode "image2video" starts from first_frame; "element2video" gives the model the labelled reference images
    (references: [(local path, label)], e.g. each character's photo and the location plate) instead of a frame.
    on_submit(history_id) is called as soon as OpenArt accepts the job, so a restart can resume it;
    resume_history_id collects an already submitted generation instead of paying for a new one."""
    client = _mcp_client()
    if model not in {item["id"] for item in video_models()}:
        raise OpenArtMCPError("That OpenArt MCP model is no longer available. Refresh models and request new approval.")
    os.makedirs(out_dir, exist_ok=True)
    started = time.monotonic()
    if resume_history_id:
        history_id = resume_history_id
        job.activity(f"OpenArt MCP: resuming generation {history_id[:12]} (already paid for)…")
        submitted = _payload(client.call_tool("openart_creation_get", {"historyId": history_id}))
    else:
        if mode == "element2video":
            if not references:
                raise OpenArtMCPError("An element video needs at least one reference image.")
            refs = [reference(job, client, path, purpose="create-video", label=label) for path, label in references]
            params = element_params(model, prompt, refs, int(round(seconds or 5)), aspect or "16:9")
        else:
            first_frame_reference = reference(job, client, first_frame, label="Reelwright approved first frame")
            end_reference = (reference(job, client, end_frame, label="Reelwright planned last frame")
                             if end_frame and supports_end_frame(model) else None)
            params = generation_params(model, prompt, first_frame_reference, int(round(seconds or 5)), aspect or "16:9",
                                       end_frame=end_reference)
        job.check()
        job.activity(f"OpenArt MCP: submitting {model} {mode} generation ({seconds}s)…")
        submitted = _payload(client.call_tool("openart_generate_video", {
            "model": model, "mode": mode, "params": params,
        }))
        history_id = submitted.get("historyId")
        if not history_id:
            raise OpenArtMCPError("OpenArt MCP did not return a generation id.")
        if on_submit:
            on_submit(str(history_id))
    job.activity(f"OpenArt MCP: generation {str(history_id)[:12]} submitted; waiting for video…")
    deadline = time.monotonic() + 30 * 60
    result = submitted
    last_notice = time.monotonic()
    while time.monotonic() < deadline:
        job.check()
        state = str(result.get("status") or "").upper()
        if state == "COMPLETED":
            break
        if state in {"FAILED", "CANCELLED"}:
            raise OpenArtMCPError(result.get("error") or f"OpenArt MCP generation {state.lower()}.")
        raw_progress = next((result.get(key) for key in ("progress", "percentage", "percent")
                             if result.get(key) is not None), None)
        try:
            progress_text = str(raw_progress).strip()
            progress_value = float(progress_text.rstrip("%"))
            fraction = progress_value / (100 if progress_text.endswith("%") or progress_value > 1 else 1)
        except (TypeError, ValueError):
            fraction = None
        fraction = max(0.0, min(1.0, fraction)) if fraction is not None else None
        now = time.monotonic()
        label = f"OpenArt MCP: {state.lower() or 'processing'} generation {str(history_id)[:12]}"
        if state != getattr(job, "_openart_mcp_state", None) or now - last_notice >= 20:
            job.activity(label + "; waiting for the video…", fraction)
            job._openart_mcp_state = state
            last_notice = now
        elif fraction is not None:
            job.phase_progress = fraction
        time.sleep(max(2, min(15, int(result.get("pollAfterSeconds") or 5))))
        result = _payload(client.call_tool("openart_creation_get", {"historyId": history_id}))
    else:
        raise OpenArtMCPError("OpenArt MCP generation timed out. Check its creation in your OpenArt library.")
    resources = result.get("resources") or []
    video = next((item for item in resources if item.get("mediaType") == "video" and item.get("url")), None)
    if not video:
        raise OpenArtMCPError("OpenArt MCP marked the generation complete without returning a video URL.")
    job.activity("OpenArt MCP: generation finished; downloading video into the take library…", 0.95)
    output = os.path.join(out_dir, f"openart_mcp_{uuid.uuid4().hex}.mp4")
    try:
        with requests.get(video["url"], stream=True, timeout=(20, 180)) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            downloaded = 0
            last_notice = time.monotonic()
            with open(output, "wb") as target:
                for chunk in response.iter_content(1024 * 1024):
                    if chunk:
                        job.check()
                        target.write(chunk)
                        downloaded += len(chunk)
                        if time.monotonic() - last_notice >= 2:
                            fraction = downloaded / total if total else None
                            job.activity(f"OpenArt MCP: downloading video ({downloaded / (1024 * 1024):.1f} MB"
                                          f"{f' / {total / (1024 * 1024):.1f} MB' if total else ''})…",
                                          0.95 + 0.05 * fraction if fraction is not None else None)
                            last_notice = time.monotonic()
    except requests.RequestException as exc:
        try: os.unlink(output)
        except OSError: pass
        raise OpenArtMCPError(f"Could not download the OpenArt MCP result: {exc}") from exc
    job.activity("OpenArt MCP: video downloaded; adding it to this shot’s take library.", 1.0)
    return output, time.monotonic() - started, model
