"""Supported OpenArt CLI adapter: model discovery, credit quotes and approved renders."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime

from . import paths

_QUOTE_LOCK = threading.RLock()
_QUOTES: dict[str, dict] = {}
_MODEL_CACHE: tuple[float, list[dict]] | None = None
_IMAGE_MODEL_CACHE: tuple[float, list[dict]] | None = None
_LOGIN_PROCESS: subprocess.Popen | None = None
_USAGE_LOCK = threading.RLock()
_QUOTE_TTL_SECONDS = 15 * 60
ASSET_SCOPE_ID = "__studio_assets__"
_MODES = {"image2video", "image_to_video", "image-to-video"}
_IMAGE_MODES = {"text2image", "image2image", "text_to_image", "image_to_image"}
_COST_KEYS = ("totalcredits", "credits", "creditcost", "creditscost", "total_credits", "credit_cost")


class OpenArtError(RuntimeError):
    pass


def cli_path() -> str:
    configured = os.environ.get("OPENART_CLI", "").strip()
    if configured:
        return configured
    found = shutil.which("openart")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/openart")
    return fallback if os.path.isfile(fallback) and os.access(fallback, os.X_OK) else ""


def _run(args: list[str], timeout: int = 45) -> subprocess.CompletedProcess:
    path = cli_path()
    if not path:
        raise OpenArtError("OpenArt CLI is not installed. Install it from OpenArt → MCP & CLI, then restart Reelwright.")
    try:
        return subprocess.run([path, *args], capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise OpenArtError("OpenArt CLI timed out before returning a result.") from exc
    except OSError as exc:
        raise OpenArtError(f"Could not start OpenArt CLI: {exc}") from exc


def _json_command(args: list[str], timeout: int = 45):
    result = _run(["--json", "--no-input", "--timeout", f"{timeout}s", *args], timeout=timeout + 5)
    if result.returncode:
        message = (result.stderr or result.stdout or "OpenArt CLI request failed").strip()
        if "not logged in" in message.lower() or "unauthorized" in message.lower():
            raise OpenArtError("Sign in to OpenArt from Studio → Video models before using OpenArt credits.")
        raise OpenArtError(message[:500])
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise OpenArtError("OpenArt CLI returned invalid JSON.") from exc


def _find_values(data, names: tuple[str, ...]):
    wanted = {name.casefold() for name in names}
    if isinstance(data, dict):
        for key, value in data.items():
            if str(key).casefold() in wanted:
                yield value
        for value in data.values():
            yield from _find_values(value, names)
    elif isinstance(data, list):
        for value in data:
            yield from _find_values(value, names)


def _first_number(values):
    for value in values:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            return int(value)
        if isinstance(value, str):
            match = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
            if match:
                return int(float(match.group(0)))
    return None


def _account_data():
    return _json_command(["account"], timeout=25)


def account() -> dict:
    data = _account_data()
    credits = _first_number(_find_values(data, ("creditBalance", "remainingCredits", "creditsRemaining", "credits", "balance")))
    plan = next((str(x) for x in _find_values(data, ("plan", "planName", "subscriptionPlan")) if isinstance(x, str)), "")
    return {"connected": True, "credits": credits, "plan": plan}


def status() -> dict:
    path = cli_path()
    if not path:
        return {"installed": False, "connected": False, "note": "OpenArt CLI is not installed."}
    from . import openart_mcp
    if openart_mcp.active_connection() == "mcp":
        return {"installed": True, "connected": False, "credits": None, "plan": "",
                "note": "OpenArt MCP is the active connection. Switch to CLI to use CLI models."}
    try:
        data = account()
        if openart_mcp.status()["connected"]:
            return {"installed": True, "connected": False, "credits": None, "plan": "",
                    "note": "OpenArt MCP is connected. Disconnect MCP before switching to CLI."}
        return {"installed": True, **data, "note": ""}
    except OpenArtError as exc:
        return {"installed": True, "connected": False, "credits": None, "plan": "", "note": str(exc)}


def start_login() -> dict:
    global _LOGIN_PROCESS
    path = cli_path()
    if not path:
        raise OpenArtError("OpenArt CLI is not installed.")
    # OpenArt has a single active Reelwright authentication path. Switching to
    # CLI revokes the MCP refresh token before the CLI browser login begins.
    from . import openart_mcp
    openart_mcp.set_active_connection("cli")
    openart_mcp.disconnect()
    with _QUOTE_LOCK:
        if _LOGIN_PROCESS and _LOGIN_PROCESS.poll() is None:
            return {"started": True, "already_running": True}
        try:
            _LOGIN_PROCESS = subprocess.Popen([path, "login"], stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             start_new_session=True)
        except OSError as exc:
            raise OpenArtError(f"Could not start OpenArt sign-in: {exc}") from exc
    return {"started": True, "already_running": False}


def disconnect() -> dict:
    """Log the CLI out and stop a pending CLI login, if present."""
    global _LOGIN_PROCESS, _MODEL_CACHE, _IMAGE_MODEL_CACHE
    with _QUOTE_LOCK:
        if _LOGIN_PROCESS and _LOGIN_PROCESS.poll() is None:
            try:
                _LOGIN_PROCESS.terminate()
                _LOGIN_PROCESS.wait(timeout=3)
            except Exception:
                try: _LOGIN_PROCESS.kill()
                except Exception: pass
        _LOGIN_PROCESS = None
    path = cli_path()
    if path:
        try:
            result = subprocess.run([path, "--no-input", "logout"], capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise OpenArtError((result.stderr or result.stdout or "OpenArt CLI logout failed.").strip()[:400])
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OpenArtError(f"Could not sign out of OpenArt CLI: {exc}") from exc
        try:
            account()
        except OpenArtError:
            pass
        else:
            raise OpenArtError("OpenArt CLI still reports an active session after logout; refusing to connect MCP too.")
    _MODEL_CACHE = None
    _IMAGE_MODEL_CACHE = None
    return {"installed": bool(path), "connected": False}


def _as_modes(item: dict) -> set[str]:
    values = []
    for key in ("modes", "mode", "supportedModes", "supported_modes", "tasks", "capabilities"):
        raw = item.get(key)
        if isinstance(raw, list):
            values.extend(x.get("id", x.get("name", "")) if isinstance(x, dict) else x for x in raw)
        elif isinstance(raw, str):
            values.append(raw)
        elif isinstance(raw, dict):
            for group in raw.values():
                if isinstance(group, list):
                    values.extend(x.get("mode", x.get("id", x.get("name", "")))
                                  if isinstance(x, dict) else x for x in group)
    return {str(value).casefold().replace(" ", "") for value in values if value}


def _model_entries(data):
    if isinstance(data, list):
        for item in data:
            yield from _model_entries(item)
    elif isinstance(data, dict):
        model_id = next((data[k] for k in ("id", "modelId", "model_id", "slug")
                         if isinstance(data.get(k), str) and data[k]), "")
        name = next((data[k] for k in ("name", "displayName", "label", "title")
                     if isinstance(data.get(k), str) and data[k]), model_id)
        modes = _as_modes(data)
        if model_id and name and (modes & _MODES or any("image2video" in mode or "image_to_video" in mode for mode in modes)):
            yield {"engine": "openart", "id": model_id, "name": f"{name} · OpenArt",
                   "available": True, "note": ""}
        if model_id and name and (modes & _IMAGE_MODES or any(mode in _IMAGE_MODES for mode in modes)):
            yield {"engine": "openart_cli_image", "id": model_id, "name": f"{name} · OpenArt CLI",
                   "available": True, "note": ""}
        for key, value in data.items():
            if isinstance(value, (dict, list)) and key.casefold() not in {"schema", "properties"}:
                yield from _model_entries(value)


def video_models(force: bool = False) -> list[dict]:
    global _MODEL_CACHE
    if _MODEL_CACHE and not force and time.monotonic() - _MODEL_CACHE[0] < 300:
        return list(_MODEL_CACHE[1])
    if not status()["connected"]:
        return []
    data = _json_command(["model", "list", "--no-cache" if force else "--quiet"], timeout=60)
    unique = {model["id"]: model for model in _model_entries(data)}
    result = sorted(unique.values(), key=lambda model: model["name"].casefold())
    _MODEL_CACHE = (time.monotonic(), result)
    return list(result)


def image_models(force: bool = False) -> list[dict]:
    """Return this active CLI account's text-to-image/image-to-image models."""
    global _IMAGE_MODEL_CACHE
    if _IMAGE_MODEL_CACHE and not force and time.monotonic() - _IMAGE_MODEL_CACHE[0] < 300:
        return list(_IMAGE_MODEL_CACHE[1])
    if not status()["connected"]:
        return []
    data = _json_command(["model", "list", "--no-cache" if force else "--quiet"], timeout=60)
    unique = {model["id"]: model for model in _model_entries(data)
              if model.get("engine") == "openart_cli_image"}
    result = sorted(unique.values(), key=lambda model: model["name"].casefold())
    _IMAGE_MODEL_CACHE = (time.monotonic(), result)
    return list(result)


def image_quote(model: str, mode: str) -> dict:
    if mode not in ("text2image", "image2image"):
        raise OpenArtError("Unknown OpenArt image mode.")
    data = _json_command(["model", "cost", "--model", model, "--mode", mode], timeout=45)
    credits = _cost_from(data)
    if credits is None:
        raise OpenArtError("OpenArt did not return an image credit estimate; generation was not submitted.")
    return {"model": model, "mode": mode, "credits_per_generation": credits}


def generate_images(job, prompt: str, model: str, count: int, refs: list[str] | None = None) -> list[bytes]:
    """Generate approved OpenArt CLI images and return their bytes for the episode Frames library."""
    if model not in {item["id"] for item in image_models()}:
        raise OpenArtError("That OpenArt CLI image model is no longer available. Refresh models and request a new approval.")
    if not status()["connected"]:
        raise OpenArtError("OpenArt CLI is not the active connection. Switch to CLI in Studio → Models.")
    paths = [path for path in (refs or []) if os.path.isfile(path)][:8]
    outputs = []
    for index in range(max(1, int(count))):
        job.check()
        with tempfile.TemporaryDirectory(prefix="reelwright-openart-image-") as temp:
            output = os.path.join(temp, f"candidate_{index + 1:02d}.png")
            argv = ["--yes", "--json", "--no-input", "--timeout", "30m", "generate", "image", prompt,
                    "--model", model, "--output", output]
            for path in paths:
                argv.extend(["--image", path])
            job.activity(f"OpenArt CLI: generating image {index + 1}/{count} with {model}…")
            try:
                with tempfile.TemporaryFile(mode="w+t") as stdout_file, tempfile.TemporaryFile(mode="w+t") as stderr_file:
                    process = subprocess.Popen([cli_path(), *argv], stdout=stdout_file, stderr=stderr_file,
                                               text=True, start_new_session=True)
                    started, last_notice = time.monotonic(), time.monotonic()
                    while process.poll() is None:
                        job.check()
                        now = time.monotonic()
                        if now - last_notice >= 20:
                            job.activity(f"OpenArt CLI: waiting for image {index + 1}/{count} ({now - started:.0f}s)…")
                            last_notice = now
                        time.sleep(0.25)
                    return_code = process.wait()
                    stdout_file.seek(0); stderr_file.seek(0)
                    stdout, stderr = stdout_file.read(), stderr_file.read()
            except BaseException:
                if "process" in locals() and process.poll() is None:
                    process.terminate()
                    try: process.wait(timeout=3)
                    except subprocess.TimeoutExpired: process.kill()
                raise
            if return_code:
                message = (stderr or stdout or "OpenArt image generation failed").strip()
                if "not logged in" in message.lower() or "unauthorized" in message.lower():
                    raise OpenArtError("OpenArt sign-in expired; reconnect before generating another image.")
                raise OpenArtError(message[:500])
            candidates = [output] if os.path.isfile(output) else [
                os.path.join(temp, name) for name in sorted(os.listdir(temp))
                if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
            if not candidates:
                raise OpenArtError("OpenArt completed without downloading an image.")
            with open(candidates[0], "rb") as image:
                outputs.append(image.read())
    job.activity(f"OpenArt CLI: saved {len(outputs)} image candidate(s).", 1.0)
    return outputs


def _cost_from(data) -> int | None:
    values = list(_find_values(data, _COST_KEYS))
    return _first_number(values)


def model_quote(model: str) -> dict:
    data = _json_command(["model", "cost", "--model", model, "--mode", "image2video"], timeout=45)
    credits = _cost_from(data)
    if credits is None:
        raise OpenArtError("OpenArt did not return a credit estimate; generation was not submitted.")
    return {"model": model, "mode": "image2video", "credits_per_generation": credits}


def _usage_path() -> str:
    return str(paths.data_root() / "openart_usage.json")


def _usage_entries() -> list[dict]:
    try:
        with open(_usage_path(), encoding="utf-8") as handle:
            raw = json.load(handle)
        return raw if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def usage_totals(sid: str | None = None, eid: str | None = None) -> dict:
    month = datetime.now().strftime("%Y-%m")
    monthly = episode = 0
    for entry in _usage_entries():
        if not entry.get("created", "").startswith(month):
            continue
        credits = int(entry.get("credits") or 0)
        monthly += credits
        if sid and eid and entry.get("sid") == sid and entry.get("eid") == eid:
            episode += credits
    return {"month": month, "monthly_used": monthly, "episode_used": episode}


def _record_usage(quote_id: str, line: dict, sid: str, eid: str, shot_id: str, state: str):
    with _USAGE_LOCK:
        entries = _usage_entries()
        entries.append({"created": datetime.now().astimezone().isoformat(), "sid": sid, "eid": eid,
                        "shot_id": shot_id, "model": line["model"], "credits": int(line["credits_per_generation"]),
                        "engine": line.get("engine", "openart"), "quote_id": quote_id, "state": state})
        os.makedirs(os.path.dirname(_usage_path()), exist_ok=True)
        temp_path = _usage_path() + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, indent=2)
        os.replace(temp_path, _usage_path())


def create_quote(sid: str, eid: str, lines: list[dict], takes: int, budget: dict) -> dict:
    """Create a short-lived, one-use approval record. This call only reads a price quote."""
    engines = {line.get("engine", "openart") for line in lines}
    if len(engines) != 1:
        raise OpenArtError("A single batch can use only one OpenArt connection at a time.")
    engine = next(iter(engines))
    if engine in {"openart_mcp", "openart_mcp_image"}:
        from . import openart_mcp
        balance = openart_mcp.account_balance()
    else:
        balance = account().get("credits")
    if balance is None:
        raise OpenArtError("OpenArt did not return the account credit balance; generation is blocked.")
    total = sum(int(line["credits_per_generation"]) * takes for line in lines)
    usage = usage_totals(sid, eid)
    limits = {"monthly": int(budget.get("monthly_limit", 12000)),
              "episode": int(budget.get("episode_limit", 2400)), "reserve": int(budget.get("reserve", 1800))}
    with _QUOTE_LOCK:
        now = time.time()
        for quote_id in list(_QUOTES):
            if _QUOTES[quote_id]["expires_at"] <= now:
                del _QUOTES[quote_id]
        pending_month = sum(q["total_credits"] for q in _QUOTES.values()
                            if q["state"] == "quoted" and q["month"] == usage["month"])
        pending_episode = sum(q["total_credits"] for q in _QUOTES.values()
                              if q["state"] == "quoted" and q["sid"] == sid and q["eid"] == eid)
        if usage["monthly_used"] + pending_month + total > limits["monthly"]:
            raise OpenArtError(f"This quote would exceed the monthly OpenArt budget ({limits['monthly']:,} credits).")
        if usage["episode_used"] + pending_episode + total > limits["episode"]:
            raise OpenArtError(f"This quote would exceed the episode OpenArt budget ({limits['episode']:,} credits).")
        if balance - pending_month - total < limits["reserve"]:
            raise OpenArtError(f"This quote would use the protected {limits['reserve']:,}-credit OpenArt reserve.")
        quote_id = uuid.uuid4().hex
        quote = {"quote_id": quote_id, "sid": sid, "eid": eid, "engine": engine, "lines": lines, "takes": takes,
                 "total_credits": total, "balance": balance, "limits": limits, "month": usage["month"],
                 "monthly_used": usage["monthly_used"], "episode_used": usage["episode_used"],
                 "expires_at": now + _QUOTE_TTL_SECONDS, "state": "quoted"}
        _QUOTES[quote_id] = quote
    return {k: quote[k] for k in ("quote_id", "lines", "takes", "total_credits", "balance", "limits",
                                   "monthly_used", "episode_used")}


def consume_quote(quote_id: str, sid: str, eid: str, lines: list[dict], takes: int) -> dict:
    with _QUOTE_LOCK:
        quote = _QUOTES.get(quote_id)
        if not quote or quote["state"] != "quoted" or quote["expires_at"] <= time.time():
            raise OpenArtError("The OpenArt quote expired or was already used. Request a fresh quote.")
        expected = {(item.get("engine", "openart"), item["shot_id"], item["model"], item.get("mode"),
                     json.dumps(item.get("image_options") or {}, sort_keys=True)): int(item["credits_per_generation"])
                    for item in quote["lines"]}
        actual = {(item.get("engine", "openart"), item["shot_id"], item["model"], item.get("mode"),
                   json.dumps(item.get("image_options") or {}, sort_keys=True)): int(item["credits_per_generation"])
                  for item in lines}
        if quote["sid"] != sid or quote["eid"] != eid or quote["takes"] != takes or expected != actual:
            raise OpenArtError("The OpenArt request changed after the quote. Request approval for the new request.")
        usage = usage_totals(sid, eid)
        if quote.get("engine") in {"openart_mcp", "openart_mcp_image"}:
            from . import openart_mcp
            balance = openart_mcp.account_balance()
        else:
            balance = account().get("credits")
        others_month = sum(q["total_credits"] for qid, q in _QUOTES.items()
                           if qid != quote_id and q["state"] == "quoted" and q["month"] == usage["month"])
        others_episode = sum(q["total_credits"] for qid, q in _QUOTES.items()
                             if qid != quote_id and q["state"] == "quoted" and q["sid"] == sid and q["eid"] == eid)
        limits = quote["limits"]
        if usage["monthly_used"] + others_month + quote["total_credits"] > limits["monthly"]:
            raise OpenArtError("The OpenArt monthly budget changed after this quote. Request a fresh quote.")
        if usage["episode_used"] + others_episode + quote["total_credits"] > limits["episode"]:
            raise OpenArtError("The OpenArt episode budget changed after this quote. Request a fresh quote.")
        if balance is None or balance - others_month - quote["total_credits"] < limits["reserve"]:
            raise OpenArtError("The current OpenArt balance would cross your protected reserve. Request a fresh quote.")
        quote["state"] = "approved"
        for line in quote["lines"]:
            for _ in range(takes):
                _record_usage(quote_id, line, sid, eid, line["shot_id"], "approved")
        return dict(quote)


def cancel_quote(quote_id: str):
    with _QUOTE_LOCK:
        quote = _QUOTES.get(quote_id)
        if quote and quote["state"] == "quoted":
            quote["state"] = "cancelled"


def authorize_generation(approval: dict, shot_id: str, model: str, takes: int, engine: str = "openart") -> dict:
    if not approval or approval.get("state") != "approved":
        raise OpenArtError("OpenArt credit approval is missing or expired.")
    if approval.get("takes") != takes:
        raise OpenArtError("The number of OpenArt generations changed after approval.")
    line = next((item for item in approval["lines"] if item.get("engine", "openart") == engine
                 and item["shot_id"] == shot_id and item["model"] == model), None)
    if not line:
        raise OpenArtError(f"Shot {shot_id} is outside the approved OpenArt quote.")
    return line


def release_quote(approval: dict):
    """Release a reservation only when Reelwright failed before queueing its render job."""
    quote_id = approval.get("quote_id")
    if not quote_id:
        return
    with _QUOTE_LOCK, _USAGE_LOCK:
        entries = [entry for entry in _usage_entries() if entry.get("quote_id") != quote_id]
        temp_path = _usage_path() + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, indent=2)
        os.replace(temp_path, _usage_path())
        if quote_id in _QUOTES:
            _QUOTES[quote_id]["state"] = "released"


def finish_generation(approval: dict, line: dict, sid: str, eid: str, shot_id: str, state: str):
    """Update the provisional ledger entry after a submitted generation finishes."""
    with _USAGE_LOCK:
        entries = _usage_entries()
        for entry in reversed(entries):
            if (entry.get("quote_id") == approval.get("quote_id") and entry.get("shot_id") == shot_id
                    and entry.get("state") == "approved"):
                entry["state"] = state
                break
        temp_path = _usage_path() + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, indent=2)
        os.replace(temp_path, _usage_path())


def generate(job, first_frame: str, prompt: str, model: str, seconds: float, aspect: str,
             out_dir: str) -> tuple[str, float, str]:
    """Render one already-approved image-to-video generation and download it locally."""
    if model not in {item["id"] for item in video_models()}:
        raise OpenArtError("That OpenArt model is no longer available. Refresh models and request a new approval.")
    os.makedirs(out_dir, exist_ok=True)
    output = os.path.join(out_dir, f"openart_{uuid.uuid4().hex}.mp4")
    duration = max(1, min(30, int(round(float(seconds or 5)))))
    argv = ["--yes", "--json", "--timeout", "30m", "generate", "video", prompt,
            "--model", model, "--image", first_frame, "--duration", str(duration)]
    if aspect:
        argv.extend(["--aspect-ratio", aspect])
    argv.extend(["--output", output])
    path = cli_path()
    if not path:
        raise OpenArtError("OpenArt CLI is not installed.")
    job.check()
    started = time.monotonic()
    job.activity(f"OpenArt CLI: generating {model} video ({duration}s). Waiting for the provider…")
    try:
        with tempfile.TemporaryFile(mode="w+t") as stdout_file, tempfile.TemporaryFile(mode="w+t") as stderr_file:
            process = subprocess.Popen([path, *argv], stdout=stdout_file, stderr=stderr_file,
                                       text=True, start_new_session=True)
            last_notice = started
            while process.poll() is None:
                job.check()
                now = time.monotonic()
                if now - last_notice >= 20:
                    job.activity(f"OpenArt CLI: {model} is still generating; waiting for the local video download…")
                    last_notice = now
                time.sleep(0.25)
            return_code = process.wait()
            stdout_file.seek(0); stderr_file.seek(0)
            stdout, stderr = stdout_file.read(), stderr_file.read()
    except BaseException:
        if "process" in locals() and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
        if os.path.exists(output):
            os.unlink(output)
        raise
    if return_code:
        message = (stderr or stdout or "OpenArt generation failed").strip()
        if "not logged in" in message.lower() or "unauthorized" in message.lower():
            raise OpenArtError("OpenArt sign-in expired; reconnect before starting another generation.")
        if os.path.exists(output):
            os.unlink(output)
        raise OpenArtError(message[:500])
    if not os.path.isfile(output) or not os.path.getsize(output):
        if os.path.exists(output):
            os.unlink(output)
        raise OpenArtError("OpenArt completed without saving a video file.")
    job.activity("OpenArt CLI: video downloaded; adding it to this shot’s take library.", 1.0)
    return output, time.monotonic() - started, model
