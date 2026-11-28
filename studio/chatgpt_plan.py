"""Sign in with ChatGPT for local, open-source Reelwright installations.

Credentials are kept in an owner-only file under the Studio data directory and
never returned from this module's public status API. ChatGPT plan use is
separately opt-in during OpenAI's consent screen.
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import mimetypes
import os
import secrets
import threading
import time
import urllib.parse
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

from . import paths

ISSUER = "https://auth.openai.com"
AUTHORIZATION_ENDPOINT = f"{ISSUER}/api/accounts/authorize"
TOKEN_ENDPOINT = f"{ISSUER}/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
SHARING_SCOPE = "chatgpt.tokens.use.direct"
REQUIRED_SCOPES = {"resource.invoke", SHARING_SCOPE}
SCOPES = "openid profile email offline_access " + " ".join(sorted(REQUIRED_SCOPES))
RESPONSES_URL = RESOURCE + "/responses"
MODELS_URL = RESOURCE + "/models"
CALLBACK_PATH = "/auth/callback"
CLIENT_ID_FIRST_USE = "dynamic_agent_client"
APP_NAME = "Reelwright"
AUTH_TIMEOUT = 600
KEYRING_SERVICE = "Reelwright ChatGPT"
_lock = threading.RLock()
_pending: dict[str, dict] = {}
_callback_servers: dict[str, ThreadingHTTPServer] = {}
_assistant_plan_use = contextvars.ContextVar("reelwright_chatgpt_plan_use", default=False)


class ChatGPTPlanError(RuntimeError):
    """Safe-to-display connection or inference failure."""


@contextmanager
def assistant_plan_use():
    """Permit plan-funded inference only inside the explicit Assistant workflow."""
    token = _assistant_plan_use.set(True)
    try:
        yield
    finally:
        _assistant_plan_use.reset(token)


def _profile_path() -> str:
    # Keep OAuth tokens outside DATA_ROOT: the app's /media route serves project files.
    return os.path.join(paths._app_data(), "credentials", "chatgpt-plan.json")


def _read() -> dict:
    try:
        with open(_profile_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # Migrate the early single-profile development record without losing its
    # issued client ID or account identity.
    if "profiles" not in data and isinstance(data.get("profile"), dict):
        profile = dict(data.pop("profile"))
        profile.setdefault("label", profile.get("email") or profile.get("name") or "ChatGPT account")
        data["profiles"] = [profile]
        data["active_profile_id"] = profile.get("profile_id")
    if isinstance(data.get("profiles"), list):
        for profile in data["profiles"]:
            if not isinstance(profile, dict):
                continue
            if any(profile.get(k) for k in ("access_token", "refresh_token", "id_token")):
                # Migrate an owner-only plaintext token file from early development
                # builds into the operating-system credential store.
                credentials = {k: profile[k] for k in ("access_token", "refresh_token", "id_token", "expires_at", "scopes")
                               if profile.get(k) not in (None, "")}
                try:
                    _keyring().set_password(KEYRING_SERVICE, profile["profile_id"], json.dumps(credentials))
                    for key in credentials:
                        profile.pop(key, None)
                    profile["credentials_present"] = True
                    _write(data)
                    profile.update(credentials)
                except Exception:
                    profile["_keyring_error"] = "Credential storage is unavailable. Sign in again after enabling the OS keyring."
            elif profile.get("credentials_present"):
                try:
                    saved = _keyring().get_password(KEYRING_SERVICE, profile["profile_id"])
                    if saved:
                        credentials = json.loads(saved)
                        if isinstance(credentials, dict):
                            profile.update(credentials)
                    else:
                        profile["status"] = "reauth_required"
                except Exception:
                    profile["_keyring_error"] = "Credential storage is unavailable. Unlock or enable the OS keyring."
    return data


def _write(data: dict) -> None:
    data = json.loads(json.dumps(data))
    if "profiles" not in data and isinstance(data.get("profile"), dict):
        legacy = data.pop("profile")
        legacy.setdefault("label", legacy.get("email") or legacy.get("name") or "ChatGPT account")
        data["profiles"] = [legacy]
        data["active_profile_id"] = legacy.get("profile_id")
    for profile in data.get("profiles") or []:
        if not isinstance(profile, dict):
            continue
        credentials = {k: profile[k] for k in ("access_token", "refresh_token", "id_token", "expires_at", "scopes")
                       if profile.get(k) not in (None, "")}
        if credentials:
            _keyring().set_password(KEYRING_SERVICE, profile["profile_id"], json.dumps(credentials))
            profile["credentials_present"] = True
            for key in credentials:
                profile.pop(key, None)
        elif profile.get("status") == "disconnected" or profile.get("credentials_present") is False:
            try:
                _keyring().delete_password(KEYRING_SERVICE, profile["profile_id"])
            except Exception:
                pass
            profile["credentials_present"] = False
    path = _profile_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    os.chmod(directory, 0o700)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _keyring():
    """Return an OS-backed keyring only; never fall back to plaintext or an arbitrary file backend."""
    try:
        import keyring
        backend = keyring.get_keyring()
    except Exception as exc:
        raise ChatGPTPlanError("Enable a system keyring (Windows Credential Manager, macOS Keychain or Linux Secret Service) before connecting ChatGPT.") from exc
    module = type(backend).__module__
    allowed = ("keyring.backends.SecretService", "keyring.backends.Windows", "keyring.backends.macOS",
               "keyring.backends.kwallet")
    if getattr(backend, "priority", 0) <= 0 or not module.startswith(allowed):
        raise ChatGPTPlanError("Reelwright needs an OS-backed keyring to store ChatGPT credentials securely.")
    return keyring


def _ensure_keyring() -> None:
    try:
        _keyring().get_password(KEYRING_SERVICE, "reelwright-keyring-check")
    except Exception as exc:
        if isinstance(exc, ChatGPTPlanError):
            raise
        raise ChatGPTPlanError("Unlock or enable the OS keyring before connecting ChatGPT.") from exc


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _new_host_id() -> str:
    return f"urn:uuid:{uuid.uuid4()}"


def list_profiles() -> list[dict]:
    data = _read()
    profiles = []
    for profile in data.get("profiles") or []:
        if not isinstance(profile, dict):
            continue
        scopes = set(profile.get("scopes") or [])
        connected = bool(profile.get("access_token") or profile.get("refresh_token"))
        profile_status = ("storage_unavailable" if profile.get("_keyring_error") else
                          profile.get("status") if profile.get("status") == "reauth_required" else
                          ("connected" if connected else "disconnected"))
        profiles.append({
            "id": profile.get("profile_id", ""),
            "label": profile.get("label") or profile.get("email") or profile.get("name") or "ChatGPT account",
            "status": profile_status,
            "sharing": connected and REQUIRED_SCOPES.issubset(scopes),
            **({"error": profile["_keyring_error"]} if profile.get("_keyring_error") else {}),
            **({"name": profile["name"]} if profile.get("name") else {}),
            **({"email": profile["email"]} if profile.get("email") else {}),
        })
    return profiles


def status() -> dict:
    data = _read()
    profiles = list_profiles()
    active_id = data.get("active_profile_id")
    active = next((p for p in profiles if p["id"] == active_id), None)
    pending = next((x for x in _pending.values() if x.get("status") == "pending"), None)
    if not active:
        return {"status": "disconnected", "sharing": False, "profiles": profiles,
                **({"pending": True, "attempt_id": pending["id"]} if pending else {})}
    return {
        "status": active["status"],
        "sharing": active["sharing"],
        "identity": {k: active[k] for k in ("name", "email") if active.get(k)},
        "profile_id": active["id"],
        "profiles": profiles,
    }


def select_profile(profile_id: str) -> dict:
    data = _read()
    profile = next((p for p in (data.get("profiles") or []) if p.get("profile_id") == profile_id), None)
    if not profile:
        raise ChatGPTPlanError("That ChatGPT account is not saved in Reelwright.")
    _write({**data, "active_profile_id": profile_id})
    return status()


def _close_pending(attempt_id: str) -> None:
    server = _callback_servers.pop(attempt_id, None)
    if server:
        threading.Thread(target=server.shutdown, daemon=True).start()


def begin_sign_in(*, launch_browser: bool = True, profile_id: str = "", new_profile: bool = False) -> dict:
    """Start a dynamic-registration OAuth flow on an IPv4 loopback callback."""
    _ensure_keyring()
    saved = _read()
    host_id = saved.get("host_id") or _new_host_id()
    profiles = saved.get("profiles") or []
    selected_id = profile_id or (saved.get("active_profile_id") if not new_profile else "")
    existing_profile = next((p for p in profiles if p.get("profile_id") == selected_id), None)
    with _lock:
        for old_id, old in list(_pending.items()):
            if old.get("status") == "pending":
                old["status"] = "cancelled"
                old["error"] = "A newer sign-in attempt was started."
                _close_pending(old_id)
    attempt_id = uuid.uuid4().hex
    state_value = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())

    attempt = {
        "id": attempt_id, "state": state_value, "nonce": nonce, "verifier": verifier,
        "host_id": host_id, "status": "pending", "started": time.time(), "error": "",
        "client_id": existing_profile.get("client_id") if existing_profile else CLIENT_ID_FIRST_USE,
        "existing_subject": existing_profile.get("subject") if existing_profile else "",
        "target_profile_id": existing_profile.get("profile_id") if existing_profile else "",
    }

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib handler API
            parsed = urllib.parse.urlsplit(self.path)
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if parsed.path != CALLBACK_PATH:
                self._reply(404, "This Reelwright sign-in link is not valid.")
                return
            returned_state = (params.get("state") or [""])[0]
            if not secrets.compare_digest(returned_state, state_value):
                attempt["status"] = "failed"
                attempt["error"] = "The sign-in response could not be verified. Start again."
                self._reply(400, attempt["error"])
                _close_pending(attempt_id)
                return
            oauth_error = (params.get("error_description") or params.get("error") or [""])[0]
            if oauth_error:
                attempt["status"] = "cancelled" if oauth_error == "access_denied" else "failed"
                attempt["error"] = "Sign-in was cancelled." if oauth_error == "access_denied" else "ChatGPT sign-in could not be completed."
                self._reply(400 if attempt["status"] == "failed" else 200, attempt["error"])
                _close_pending(attempt_id)
                return
            code = (params.get("code") or [""])[0]
            returned_client_id = (params.get("client_id") or [""])[0]
            client_id = returned_client_id or attempt["client_id"]
            if not code or not client_id or client_id == CLIENT_ID_FIRST_USE:
                attempt["status"] = "failed"
                attempt["error"] = "ChatGPT did not return a completed account registration."
                self._reply(400, attempt["error"])
                _close_pending(attempt_id)
                return
            if attempt["client_id"] != CLIENT_ID_FIRST_USE and client_id != attempt["client_id"]:
                attempt["status"] = "failed"
                attempt["error"] = "ChatGPT returned a different account registration. Start sign-in again."
                self._reply(400, attempt["error"])
                _close_pending(attempt_id)
                return
            try:
                _finish_sign_in(attempt, code, client_id, self.server.redirect_uri)
                attempt["status"] = "connected"
                self._reply(200, "ChatGPT is connected to Reelwright. You may close this browser tab.")
            except Exception as exc:
                attempt["status"] = "failed"
                attempt["error"] = _safe_error(exc)
                self._reply(400, attempt["error"])
            finally:
                _close_pending(attempt_id)

        def _reply(self, code, message):
            body = ("<!doctype html><meta charset=utf-8><title>Reelwright</title>"
                    "<main style='font:16px system-ui;max-width:35rem;margin:12vh auto;padding:2rem'>"
                    "<h1>Reelwright</h1><p>" + message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    + "</p></main>").encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), CallbackHandler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"
    server.redirect_uri = redirect_uri
    params = {
        "client_id": attempt["client_id"],
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": state_value,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if existing_profile:
        params["id_token_hint"] = existing_profile.get("id_token", "")
        if existing_profile.get("email"):
            params["login_hint"] = existing_profile["email"]
    else:
        params["agent_name_hint"] = APP_NAME
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v})
    with _lock:
        _pending[attempt_id] = attempt
        _callback_servers[attempt_id] = server
    threading.Thread(target=server.serve_forever, daemon=True, name="reelwright-chatgpt-oauth").start()
    _write({**_read(), "host_id": host_id})
    auth_url = f"{AUTHORIZATION_ENDPOINT}?{query}"
    if launch_browser:
        webbrowser.open(auth_url, new=2)
    return {"attempt_id": attempt_id, "status": "pending", "authorization_url": auth_url}


def _finish_sign_in(attempt: dict, code: str, client_id: str, redirect_uri: str) -> None:
    try:
        response = requests.post(TOKEN_ENDPOINT, data={
            "grant_type": "authorization_code", "client_id": client_id, "code": code,
            "code_verifier": attempt["verifier"], "redirect_uri": redirect_uri, "resource": RESOURCE,
        }, timeout=30)
    except requests.RequestException as exc:
        raise ChatGPTPlanError("Could not reach ChatGPT to finish sign-in.") from exc
    if not response.ok:
        raise ChatGPTPlanError("ChatGPT could not exchange the sign-in code. Start sign-in again.")
    token = response.json()
    id_token = token.get("id_token")
    access_token = token.get("access_token")
    if not isinstance(id_token, str) or not isinstance(access_token, str):
        raise ChatGPTPlanError("ChatGPT returned an incomplete sign-in response.")
    identity = _verify_identity(id_token, client_id, attempt["nonce"])
    scopes = str(token.get("scope") or "").split()
    data = _read()
    profiles = list(data.get("profiles") or [])
    old_profile = next((p for p in profiles if p.get("profile_id") == attempt.get("target_profile_id")), None)
    profile_id = old_profile.get("profile_id") if old_profile else uuid.uuid4().hex
    label = (old_profile.get("label") if old_profile else "") or identity.get("email") or identity.get("name") or "ChatGPT account"
    if not old_profile and any(p.get("label") == label for p in profiles):
        label = f"{label} ({len(profiles) + 1})"
    profile = {
        "profile_id": profile_id,
        "label": label,
        "client_id": client_id,
        "name": identity.get("name", ""),
        "email": identity.get("email", ""),
        "subject": identity["sub"],
        "id_token": id_token,
        "access_token": access_token,
        "refresh_token": token.get("refresh_token", ""),
        "expires_at": time.time() + max(0, int(token.get("expires_in") or 3600)),
        "scopes": scopes,
        "model": old_profile.get("model", "") if old_profile else "",
        "saved_at": time.time(),
    }
    if attempt.get("existing_subject") and identity["sub"] != attempt["existing_subject"]:
        raise ChatGPTPlanError("This sign-in returned a different ChatGPT account. Use a fresh profile to switch accounts.")
    if old_profile:
        profiles = [profile if p.get("profile_id") == profile_id else p for p in profiles]
    else:
        profiles.append(profile)
    _write({"host_id": attempt["host_id"], "profiles": profiles, "active_profile_id": profile_id})


def _verify_identity(id_token: str, client_id: str, nonce: str) -> dict:
    try:
        import jwt

        discovery = requests.get(f"{ISSUER}/.well-known/openid-configuration", timeout=20)
        discovery.raise_for_status()
        config = discovery.json()
        jwks_uri = config["jwks_uri"]
        if config.get("issuer") != ISSUER or urllib.parse.urlsplit(jwks_uri).scheme != "https" or \
                urllib.parse.urlsplit(jwks_uri).netloc != "auth.openai.com":
            raise ValueError("Untrusted OpenID discovery document")
        key = jwt.PyJWKClient(jwks_uri, timeout=20).get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=client_id,
                            issuer=ISSUER, leeway=5, options={"require": ["iss", "aud", "exp", "iat", "sub"]})
    except Exception as exc:
        raise ChatGPTPlanError("Reelwright could not verify the ChatGPT sign-in. Please try again.") from exc
    if claims.get("nonce") != nonce or not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise ChatGPTPlanError("The ChatGPT identity did not match this sign-in attempt.")
    if claims.get("azp") not in (None, client_id):
        raise ChatGPTPlanError("The ChatGPT identity was issued for a different client.")
    audience = claims.get("aud")
    if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id:
        raise ChatGPTPlanError("The ChatGPT identity was issued for a different client.")
    return claims


def poll(attempt_id: str) -> dict:
    attempt = _pending.get(attempt_id)
    if not attempt:
        return {"status": "unknown"}
    if attempt.get("status") == "pending" and time.time() - float(attempt.get("started") or 0) > AUTH_TIMEOUT:
        attempt["status"] = "failed"
        attempt["error"] = "ChatGPT sign-in timed out. Start again."
        _close_pending(attempt_id)
    return {"status": attempt.get("status", "unknown"), "error": attempt.get("error", "")}


def _profile() -> dict:
    data = _read()
    active_id = data.get("active_profile_id")
    profile = next((p for p in (data.get("profiles") or []) if p.get("profile_id") == active_id), None)
    if not isinstance(profile, dict):
        raise ChatGPTPlanError("Connect ChatGPT in Reelwright before using your plan.")
    if profile.get("_keyring_error"):
        raise ChatGPTPlanError(profile["_keyring_error"])
    if profile.get("status") == "reauth_required":
        raise ChatGPTPlanError("Your ChatGPT connection needs to be renewed. Reconnect the selected account.")
    if not profile.get("access_token") and not profile.get("refresh_token"):
        raise ChatGPTPlanError("Reconnect the selected ChatGPT account in Reelwright.")
    if not REQUIRED_SCOPES.issubset(set(profile.get("scopes") or [])):
        raise ChatGPTPlanError("ChatGPT plan use was not enabled during sign-in. Reconnect and approve plan usage.")
    return profile


def _access_token() -> str:
    with _lock:
        profile = _profile()
        if float(profile.get("expires_at") or 0) > time.time() + 60:
            return profile["access_token"]
        refresh = profile.get("refresh_token")
        if not refresh:
            raise ChatGPTPlanError("Your ChatGPT connection expired. Sign in again.")
        try:
            response = requests.post(TOKEN_ENDPOINT, data={
                "grant_type": "refresh_token", "client_id": profile["client_id"],
                "refresh_token": refresh, "resource": RESOURCE,
            }, timeout=30)
        except requests.RequestException as exc:
            raise ChatGPTPlanError("Could not refresh the ChatGPT connection.") from exc
        if not response.ok:
            if response.status_code in (400, 401):
                profile["status"] = "reauth_required"
                data = _read()
                profiles = [profile if p.get("profile_id") == profile.get("profile_id") else p
                            for p in (data.get("profiles") or [])]
                _write({**data, "profiles": profiles})
            raise ChatGPTPlanError("Your ChatGPT connection needs to be renewed. Sign in again.")
        token = response.json()
        if not token.get("access_token"):
            raise ChatGPTPlanError("ChatGPT returned an incomplete refresh response.")
        profile["access_token"] = token["access_token"]
        profile["refresh_token"] = token.get("refresh_token") or refresh
        profile["expires_at"] = time.time() + max(0, int(token.get("expires_in") or 3600))
        if token.get("scope"):
            profile["scopes"] = str(token["scope"]).split()
        data = _read()
        profiles = [profile if p.get("profile_id") == profile.get("profile_id") else p
                    for p in (data.get("profiles") or [])]
        _write({**data, "profiles": profiles})
        return profile["access_token"]


def list_models() -> list[dict]:
    token = _access_token()
    try:
        response = requests.get(MODELS_URL, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    except requests.RequestException as exc:
        raise ChatGPTPlanError("Could not reach ChatGPT to list models.") from exc
    if not response.ok:
        raise ChatGPTPlanError(f"ChatGPT model access failed (HTTP {response.status_code}).")
    data = response.json()
    models = data.get("models") or data.get("data") or []
    return [{"slug": m["slug"], "display_name": m.get("display_name") or m["slug"]}
            for m in models if isinstance(m, dict) and m.get("slug") and m.get("visibility", "list") == "list"]


def chat_json(model: str, system: str, user: str, schema: dict, images: list[str] | None = None) -> dict:
    """One completed, non-stored Responses request using the explicit ChatGPT plan grant."""
    if not _assistant_plan_use.get():
        raise ChatGPTPlanError("ChatGPT plan usage is limited to Reelwright's Assistant workflow.")
    token = _access_token()
    inputs = [{"role": "developer", "content": system}]
    user_content: list[dict] = [{"type": "input_text", "text": user}]
    for path in images or []:
        if not os.path.isfile(path):
            continue
        mime = mimetypes.guess_type(path)[0] or "image/jpeg"
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
        user_content.append({"type": "input_image", "image_url": f"data:{mime};base64,{data}"})
    inputs.append({"role": "user", "content": user_content})
    body = {
        "model": model,
        "input": inputs,
        "store": False,
        "stream": True,
        "text": {"format": {"type": "json_schema", "name": "reelwright_result", "schema": schema, "strict": False}},
    }
    try:
        response = requests.post(RESPONSES_URL, headers={"Authorization": f"Bearer {token}"},
                                 json=body, stream=True, timeout=(20, 300))
    except requests.RequestException as exc:
        raise ChatGPTPlanError("Could not reach ChatGPT. Check the network and try again.") from exc
    if not response.ok:
        message = "ChatGPT plan request failed."
        try:
            code = (response.json().get("error") or {}).get("code")
            if code in ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable"):
                message = "Your ChatGPT plan limit for Reelwright has been reached or is unavailable. Review ChatGPT Settings → Usage."
            elif response.status_code == 401:
                message = "The ChatGPT connection expired. Sign in again."
            else:
                message = f"ChatGPT plan request failed (HTTP {response.status_code})."
        except ValueError:
            message = f"ChatGPT plan request failed (HTTP {response.status_code})."
        response.close()
        raise ChatGPTPlanError(message)
    text: list[str] = []
    completed = False
    try:
        for raw in response.iter_lines(decode_unicode=True):
            if not raw or not raw.startswith("data:"):
                continue
            payload = raw[5:].strip()
            if payload == "[DONE]":
                continue
            try:
                event = json.loads(payload)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "response.output_text.delta":
                text.append(str(event.get("delta") or ""))
            elif kind == "response.failed":
                code = ((event.get("response") or {}).get("error") or {}).get("code")
                if code in ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable"):
                    raise ChatGPTPlanError("Your ChatGPT plan limit for Reelwright has been reached or is unavailable.")
                raise ChatGPTPlanError("ChatGPT could not complete the request.")
            elif kind == "response.completed":
                completed = True
    except requests.RequestException as exc:
        raise ChatGPTPlanError("The ChatGPT response stream was interrupted.") from exc
    finally:
        response.close()
    if not completed:
        raise ChatGPTPlanError("ChatGPT did not complete the response.")
    try:
        return json.loads("".join(text))
    except ValueError as exc:
        raise ChatGPTPlanError("ChatGPT returned a response that did not match Reelwright's plan format.") from exc


def disconnect() -> dict:
    with _lock:
        for attempt_id, attempt in list(_pending.items()):
            if attempt.get("status") == "pending":
                attempt["status"] = "cancelled"
                attempt["error"] = "Sign-in was cancelled."
                _close_pending(attempt_id)
        data = _read()
        active_id = data.get("active_profile_id")
        profiles = list(data.get("profiles") or [])
        profile = next((p for p in profiles if p.get("profile_id") == active_id), None)
        if not profile:
            return status()
        if profile.get("_keyring_error"):
            raise ChatGPTPlanError(profile["_keyring_error"])
        refresh = profile.get("refresh_token")
        if refresh:
            try:
                discovery = requests.get(f"{ISSUER}/.well-known/openid-configuration", timeout=20)
                discovery.raise_for_status()
                endpoint = discovery.json().get("revocation_endpoint")
                if endpoint:
                    response = requests.post(endpoint, data={"token": refresh, "token_type_hint": "refresh_token",
                                                             "client_id": profile["client_id"]}, timeout=20)
                    if response.status_code not in (200, 204):
                        raise ChatGPTPlanError("ChatGPT revocation is temporarily unavailable. The connection remains saved.")
            except requests.RequestException as exc:
                raise ChatGPTPlanError("Could not confirm ChatGPT sign-out. The connection remains saved.") from exc
        saved = []
        for item in profiles:
            if item.get("profile_id") != active_id:
                saved.append(item)
                continue
            clean = {k: v for k, v in item.items()
                     if k not in ("access_token", "refresh_token", "id_token", "expires_at", "scopes", "status")}
            clean["status"] = "disconnected"
            saved.append(clean)
        next_active = next((p.get("profile_id") for p in saved
                            if p.get("profile_id") != active_id and
                            (p.get("access_token") or p.get("refresh_token"))), active_id)
        _write({"host_id": data.get("host_id") or _new_host_id(),
                "profiles": saved, "active_profile_id": next_active})
    return status()


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, ChatGPTPlanError):
        return str(exc)
    return "ChatGPT sign-in could not be completed. Please try again."
