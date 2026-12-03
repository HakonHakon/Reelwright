"""ChatGPT (OpenAI) and Gemini connectors: request shapes, fallbacks, key handling and the frame job.
All HTTP is mocked; no key or network is needed."""
import base64
import io
import json
import os
import stat

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio import cloud, jobs, llm, planner, settings, store
from studio.app import app

KEY = "sk-test-SECRET1234567890"


def png(w=40, h=30, color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


class Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.ok = data, status, status < 400
        self.text = json.dumps(data)

    def json(self):
        return self._data


@pytest.fixture
def s(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cfg = settings._deep_merge(settings.DEFAULTS, {"openai": {"api_key": KEY}, "gemini": {"api_key": "AIzaTESTKEY123456789"}})
    return cfg


@pytest.fixture
def calls(monkeypatch):
    log, replies = [], []

    def post(url, headers=None, timeout=None, **kw):
        log.append({"url": url, "headers": headers, **json.loads(json.dumps({k: v for k, v in kw.items() if k == "json"})),
                    **{k: v for k, v in kw.items() if k != "json"}})
        return replies.pop(0)
    monkeypatch.setattr(cloud.requests, "post", post)
    return log, replies


def test_openai_chat_uses_json_schema_and_retries_without_temperature(s, calls):
    log, replies = calls
    replies += [Resp({"error": {"message": "Unsupported value: 'temperature' does not support 0.5"}}, 400),
                Resp({"choices": [{"message": {"content": '{"shots": []}'}}]})]
    out = cloud.chat_json(s, "openai", "sys", "user", {"type": "object"}, temperature=0.5)
    assert out == {"shots": []}
    assert log[0]["url"].endswith("/chat/completions") and log[0]["json"]["temperature"] == 0.5
    assert log[0]["json"]["response_format"]["type"] == "json_schema"
    assert "temperature" not in log[1]["json"]
    assert log[0]["headers"]["Authorization"] == f"Bearer {KEY}"


def test_gemini_chat_falls_back_to_schema_in_prompt(s, calls):
    log, replies = calls
    replies += [Resp({"error": {"message": "Invalid JSON payload: Unknown name \"responseJsonSchema\""}}, 400),
                Resp({"candidates": [{"content": {"parts": [{"text": "```json\n{\"ok\": true}\n```"}]}}]})]
    out = cloud.chat_json(s, "gemini", "sys", "write", {"type": "object", "properties": {"ok": {"type": "boolean"}}})
    assert out == {"ok": True}
    assert ":generateContent" in log[0]["url"] and log[0]["json"]["generationConfig"]["responseJsonSchema"]
    assert "responseJsonSchema" not in log[1]["json"]["generationConfig"]
    assert "JSON Schema" in log[1]["json"]["contents"][0]["parts"][0]["text"]
    assert log[0]["headers"]["x-goog-api-key"].startswith("AIza")


def test_openai_image_edit_sends_references_and_fits_project_size(s, calls, tmp_path):
    log, replies = calls
    ref = tmp_path / "sam.png"
    ref.write_bytes(png())
    replies.append(Resp({"data": [{"b64_json": base64.b64encode(png(1536, 1024)).decode()}] * 2}))
    out = cloud.generate_images(s, "img:openai", "Sam on a rooftop", 2, 1344, 768, [str(ref)])
    assert len(out) == 2 and Image.open(io.BytesIO(out[0])).size == (1344, 768)
    call = log[0]
    assert call["url"].endswith("/images/edits")
    assert [f[0] for f in call["files"]] == ["image[]"]
    assert call["data"]["size"] == "1536x1024" and call["data"]["model"] == "gpt-image-2"


def test_openai_image_without_references_uses_generations(s, calls):
    log, replies = calls
    replies.append(Resp({"data": [{"b64_json": base64.b64encode(png(1024, 1536)).decode()}]}))
    out = cloud.generate_images(s, "img:openai", "a street", 1, 768, 1344)
    assert log[0]["url"].endswith("/images/generations") and log[0]["json"]["size"] == "1024x1536"
    assert Image.open(io.BytesIO(out[0])).size == (768, 1344)


def test_gemini_image_reads_inline_data_and_sets_aspect_ratio(s, calls, tmp_path):
    log, replies = calls
    ref = tmp_path / "sam.jpg"
    Image.new("RGB", (50, 50)).save(ref)
    img = base64.b64encode(png(1024, 576)).decode()
    replies += [Resp({"candidates": [{"content": {"parts": [{"text": "here"}, {"inlineData": {"mimeType": "image/png", "data": img}}]}}]})] * 2
    out = cloud.generate_images(s, "gemini_image", "Sam", 2, 1344, 768, [str(ref)])
    assert len(out) == 2 and len(log) == 2
    body = log[0]["json"]
    assert body["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    assert "IMAGE" in body["generationConfig"]["responseModalities"]
    assert "inline_data" in body["contents"][0]["parts"][0] and body["contents"][0]["parts"][-1] == {"text": "Sam"}


def test_gemini_image_reports_blocked_reply(s, calls):
    _, replies = calls
    replies.append(Resp({"candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}]}))
    with pytest.raises(cloud.CloudError, match="IMAGE_SAFETY"):
        cloud.generate_images(s, "img:gemini:gemini-3-pro-image", "x", 1, 64, 64)


def test_errors_never_contain_the_key(s, calls):
    _, replies = calls
    replies.append(Resp({"error": {"message": f"Incorrect API key provided: {KEY}"}}, 401))
    with pytest.raises(cloud.CloudError) as err:
        cloud.chat_json(s, "openai", "a", "b", {})
    assert KEY not in str(err.value) and "401" in str(err.value)


def test_errors_never_contain_a_google_key(s, calls):
    _, replies = calls
    replies.append(Resp({"error": {"message": "API key not valid: AQ.Ab8RN6Jabcdefghijklmnop"}}, 400))
    with pytest.raises(cloud.CloudError) as err:
        cloud.chat_json(s, "gemini", "a", "b", {})
    assert "AQ.Ab8" not in str(err.value) and "[key]" in str(err.value)


def test_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(cloud.CloudError, match="GEMINI_API_KEY"):
        cloud.chat_json(settings._deep_merge(settings.DEFAULTS, {}), "gemini", "a", "b", {})


def test_environment_key_wins(s, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")
    assert cloud.api_key(s, "openai") == "sk-from-env" and cloud.key_source(s, "openai") == "env"


def test_chatgpt_plan_is_not_exposed_as_a_generic_render_picker(s, monkeypatch):
    monkeypatch.setattr("studio.chatgpt_plan.status", lambda: {"status": "connected", "sharing": True})
    assert cloud.get_conn(s, "chatgpt_plan")["type"] == "chatgpt_plan"
    assert not any(item["conn"] == "chatgpt_plan" for item in cloud.choices(s, [])["text"])


def test_llm_routes_planner_to_the_chosen_provider(s, monkeypatch):
    seen = {}
    monkeypatch.setattr(cloud, "chat_json", lambda s_, p, *a, **k: seen.update(p=p) or {"x": 1})
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: pytest.fail("Ollama must not be called"))
    assert llm.chat({**s, "planner_provider": "gemini"}, "planner", "sys", "u", {}) == {"x": 1}
    assert seen["p"] == "gemini"


# ── API and jobs ────────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return TestClient(app)


def test_settings_api_masks_keys_and_keeps_them_on_save(client):
    r = client.put("/api/settings", json={"openai": {"api_key": KEY}, "planner_provider": "openai"})
    assert r.status_code == 200 and KEY not in r.text
    got = client.get("/api/settings").json()
    assert KEY not in json.dumps(got)
    assert got["user"]["openai"]["api_key"] == cloud.MASK
    # saving the masked settings back (as the Settings page does) keeps the real key
    user = got["user"]
    user["openai"]["text_model"] = "my-model"
    assert client.put("/api/settings", json=user).status_code == 200
    raw = settings.raw_user()
    assert raw["openai"]["api_key"] == KEY and raw["openai"]["text_model"] == "my-model"
    assert os.name == "nt" or stat.S_IMODE(os.stat(settings.SETTINGS_PATH).st_mode) == 0o600   # Windows has no owner-only mode bits
    status = client.get("/api/status").json()
    assert status["planner_provider"] == "openai" and "openai:api_key" not in status["missing"]


def test_cloud_frames_render_without_comfyui_and_send_character_refs(client, monkeypatch):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    eid = client.post(f"/api/s/{sid}/episodes", json={"title": "Pilot"}).json()["id"]
    sam = client.post(f"/api/s/{sid}/characters", json={"name": "Sam"}).json()
    ref = os.path.join(store.char_dir(sid, sam["id"]), "refs", "sam.png")
    os.makedirs(os.path.dirname(ref))
    with open(ref, "wb") as f:
        f.write(png())
    store.save_character(sid, {**store.get_character(sid, sam["id"]), "refs": [store.rel(ref)]}, bump=False)
    sh = planner.new_shot(id="S01_SH01", order=0, characters=[{"id": "sam", "position": "center"}],
                          action="Sam waves", frame_source="img:gemini")
    store.update_episode(sid, eid, lambda e: e["shots"].append(sh))
    client.put("/api/settings", json={"gemini": {"api_key": "AIzaTESTKEY123456789"}, "vision_check": False,
                                      "candidates_per_shot": 2})

    class DeadComfy:
        def __init__(self, *a): pass
        def alive(self): return False
        def free(self): pass
        def upload(self, *a): pytest.fail("cloud frames must not upload to ComfyUI")
    monkeypatch.setattr(jobs.comfy_mod, "Comfy", DeadComfy)
    seen = {}

    def fake(s, source, prompt, n, w, h, refs=None, log=None):
        seen.update(provider=source, prompt=prompt, refs=refs, n=n)
        return [png(w, h)] * n
    monkeypatch.setattr(cloud, "generate_images", fake)
    job = jobs.Job("frames", "t", None, {})
    jobs.job_frames(job, sid, eid)
    shot = store.get_episode(sid, eid)["shots"][0]
    assert [c["source"] for c in shot["frame"]["candidates"]] == ["img:gemini"] * 2
    assert all(os.path.exists(store.abs_media(c["file"])) for c in shot["frame"]["candidates"])
    assert seen["provider"] == "img:gemini" and seen["refs"] == [ref] and "Image 1 is Sam" in seen["prompt"]



def _sheet_character(sid, name, views):
    """A character with one uploaded photo plus approved sheet views (view -> file)."""
    c = store.save_character(sid, {**store.new_character(name), "id": ""}, bump=False)
    folder = store.char_dir(sid, c["id"])
    shade = sum(map(ord, name)) % 200   # each character's photos differ; the same photo on two people is refused
    def put(sub, fname, w=40, h=60):
        p = os.path.join(folder, sub, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(png(w, h, (shade, 30 + len(fname), 30)))
        return store.rel(p)
    photo = put("refs", "photo.png")
    sheet = [{"file": put("sheet", f"{v}.png"), "view": v} for v in views]
    store.save_character(sid, {**store.get_character(sid, c["id"]), "refs": [photo] + [x["file"] for x in sheet],
                               "sheet": sheet}, bump=False)
    return store.get_character(sid, c["id"]), photo, {x["view"]: x["file"] for x in sheet}


def test_cloud_refs_pick_views_by_framing_and_share_the_image_limit(client):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    views = ["front", "three_quarter", "full_body", "profile"]
    hakon, photo, v = _sheet_character(sid, "Hakon", views)
    maryam, mphoto, _ = _sheet_character(sid, "Maryam", views)
    b, s = store.bible(sid), settings.load()
    one = {"framing": "close-up", "characters": [{"id": hakon["id"]}]}
    groups, plate = jobs._cloud_refs(s, sid, one, b, 6, True)
    assert groups[0][1] == [photo, v["front"], v["three_quarter"]] and plate      # face views for a close-up
    wide = {**one, "framing": "wide"}
    assert jobs._cloud_refs(s, sid, wide, b, 6, False)[0][0][1] == [photo, v["full_body"], v["three_quarter"]]
    two = {"framing": "wide", "characters": [{"id": hakon["id"]}, {"id": maryam["id"]}]}
    groups, plate = jobs._cloud_refs(s, sid, two, b, 6, True)
    assert [len(r) for _, r, _ in groups] == [2, 2] and plate                     # 2 + 2 + room plate <= 6
    groups, plate = jobs._cloud_refs(s, sid, two, b, 2, True)
    assert [len(r) for _, r, _ in groups] == [1, 1] and not plate                 # everyone first, plate last
    single = {**s, "cloud_refs": {"mode": "single"}}
    assert jobs._cloud_refs(single, sid, one, b, 6, False)[0][0][1] == [photo]
    prompt = jobs._refs_prompt("SCENE", [("Hakon", 2, "views"), ("Maryam", 1, "views")], True)
    assert prompt.startswith("Images 1-2 are Hakon, the same person from different angles. Image 3 is Maryam. "
                             "Image 4 is the room") and "Show each person once" in prompt and prompt.endswith("SCENE")


def test_cloud_refs_turnaround_stitches_one_image_per_person(client):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    hakon, photo, v = _sheet_character(sid, "Hakon", ["front", "profile"])
    s = {**settings.load(), "cloud_refs": {"mode": "turnaround", "per_character": 3}}
    shot = {"framing": "medium", "characters": [{"id": hakon["id"]}]}
    groups, _ = jobs._cloud_refs(s, sid, shot, store.bible(sid), 6, False)
    (_, rels, kind), = groups
    assert kind == "turnaround" and len(rels) == 1
    with Image.open(store.abs_media(rels[0])) as im:
        assert im.height == jobs.TURNAROUND_HEIGHT and im.width == 3 * 512 + 2 * jobs.TURNAROUND_GAP
    assert jobs._cloud_refs(s, sid, shot, store.bible(sid), 6, False)[0][0][1] == rels       # cached
    assert "reference sheet of Hakon" in jobs._refs_prompt("x", [("Hakon", 1, "turnaround")], False)


def test_outfit_reference_leads_and_drops_full_body_views(client):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    hakon, photo, v = _sheet_character(sid, "Hakon", ["front", "full_body"])
    suit = os.path.join(store.char_dir(sid, hakon["id"]), "refs", "suit.png")
    open(suit, "wb").write(png())
    store.save_character(sid, {**hakon, "outfit_refs": {"suit": store.rel(suit)}}, bump=False)
    shot = {"framing": "wide", "characters": [{"id": hakon["id"], "outfit": "suit"}]}
    rels = jobs._cloud_refs(settings.load(), sid, shot, store.bible(sid), 6, False)[0][0][1]
    assert rels == [store.rel(suit), v["front"], photo]


# ── AI models page ──────────────────────────────────────────────────────

def test_ai_page_adds_a_connection_and_stores_its_key_privately(client):
    view = client.get("/api/ai").json()
    assert [c["id"] for c in view["connections"]] == [
        "openai", "gemini", "claude", "codex", "chatgpt_plan", "claude_code", "fal", "agnes"
    ] and view["presets"]
    assert not any(choice["conn"] == "chatgpt_plan" for choice in view["choices"]["text"])
    conns = view["connections"] + [{"id": "openrouter", "name": "OpenRouter", "type": "openai_compatible",
                                    "base_url": "https://openrouter.ai/api/v1", "text_model": "some/model",
                                    "extra_models": "other/model, some/image-model"}]
    r = client.put("/api/ai", json={"connections": conns, "defaults": {"planner": "openrouter:some/model"}})
    assert r.status_code == 200, r.text
    r = client.put("/api/ai/openrouter/key", json={"key": "sk-or-SECRETKEY123"})
    assert r.status_code == 200 and "SECRETKEY" not in r.text
    view = client.get("/api/ai").json()
    assert "SECRETKEY" not in json.dumps(view)
    conn = next(c for c in view["connections"] if c["id"] == "openrouter")
    assert conn["key"] == "saved" and view["defaults"]["planner"] == "openrouter:some/model"
    refs = [c["ref"] for c in view["choices"]["text"]]
    assert "openrouter:some/model" in refs and "openrouter:other/model" in refs
    assert "img:openrouter:some/image-model" in [c["source"] for c in view["choices"]["image"]]
    path = os.path.join(settings.DATA_ROOT, "secrets.json")
    assert (os.name == "nt" or stat.S_IMODE(os.stat(path).st_mode) == 0o600) and "SECRETKEY" not in open(settings.SETTINGS_PATH).read()
    assert cloud.api_key(settings.load(), "openrouter") == "sk-or-SECRETKEY123"
    # removing the connection removes its key
    client.put("/api/ai", json={"connections": [c for c in conns if c["id"] != "openrouter"],
                                "defaults": {"planner": "gemini"}})
    assert "openrouter" not in json.load(open(path))


@pytest.mark.parametrize("bad, msg", [
    ({"id": "x", "type": "openai_compatible", "base_url": "http://example.com/v1"}, "https"),
    ({"id": "Bad Id", "type": "openai", "base_url": "https://api.openai.com/v1"}, "lowercase"),
    ({"id": "ollama", "type": "openai", "base_url": "https://api.openai.com/v1"}, "ollama"),
    ({"id": "x", "type": "nope", "base_url": "https://a.b"}, "type"),
])
def test_ai_page_rejects_bad_connections(client, bad, msg):
    r = client.put("/api/ai", json={"connections": [bad]})
    assert r.status_code == 400 and msg in r.text


def test_local_openai_compatible_server_needs_no_key_and_falls_back_to_json_mode(calls, monkeypatch):
    log, replies = calls
    s = settings._deep_merge(settings.DEFAULTS, {"ai_connections": cloud.validate_connections([
        {"id": "lmstudio", "name": "LM Studio", "type": "openai_compatible", "base_url": "http://localhost:1234/v1",
         "text_model": "qwen"}])})
    replies += [Resp({"error": {"message": "response_format json_schema is not supported"}}, 400),
                Resp({"choices": [{"message": {"content": '{"a": 1}'}}]})]
    assert cloud.chat_json(s, "lmstudio", "sys", "u", {"type": "object"}) == {"a": 1}
    assert "Authorization" not in log[0]["headers"]
    assert log[1]["json"]["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in log[1]["json"]["messages"][0]["content"]


def test_job_choice_overrides_the_default(s, monkeypatch):
    seen = {}
    monkeypatch.setattr(cloud, "chat_json", lambda s_, conn, *a, model="", **k: seen.update(conn=conn, model=model) or {})
    llm.chat(llm.with_choice({**s, "planner": "openai"}, "planner", "gemini:gemini-3.8-flash"), "planner", "a", "b", {})
    assert seen == {"conn": "gemini", "model": "gemini-3.8-flash"}
    llm.chat({**s, "planner": "openai"}, "planner", "a", "b", {})
    assert seen == {"conn": "openai", "model": "gpt-6.1-terra"}


def test_generate_endpoints_reject_unknown_models(client):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    eid = client.post(f"/api/s/{sid}/episodes", json={"title": "Pilot"}).json()["id"]
    r = client.post(f"/api/s/{sid}/e/{eid}/plan", json={"model": "nosuch:model"})
    assert r.status_code == 400 and "nosuch" in r.text
    r = client.post(f"/api/s/{sid}/e/{eid}/frames", json={"source": "img:nosuch"})
    assert r.status_code == 400


def test_fal_connection_uses_key_auth_and_its_openrouter_endpoint():
    c = cloud.get_conn(settings.load(), "fal")
    assert c["type"] == "openai_compatible" and c["base_url"].startswith("https://fal.run/openrouter")
    assert cloud._headers(c, "abc") == {"Authorization": "Key abc"}
    assert cloud._headers(cloud.get_conn(settings.load(), "openai"), "abc") == {"Authorization": "Bearer abc"}


def test_codex_connection_runs_the_cli_with_a_strict_schema(monkeypatch, tmp_path):
    import subprocess
    seen = {}

    def fake_run(cmd, input, capture_output, text, cwd, timeout):
        seen["cmd"], seen["prompt"] = cmd, input
        seen["schema"] = json.load(open(cmd[cmd.index("--output-schema") + 1]))
        with open(cmd[cmd.index("-o") + 1], "w") as f:
            json.dump({"value": "trust"}, f)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    exe = tmp_path / "codex"; exe.write_text("")
    monkeypatch.setattr(cloud, "CODEX_PATHS", (str(exe),))
    monkeypatch.setattr(subprocess, "run", fake_run)
    out = cloud.chat_json(settings.load(), "codex", "SYS", "USER",
                          {"type": "object", "properties": {"value": {"type": "string"}, "extra": {"type": "string"}}})
    assert out == {"value": "trust"}
    assert seen["cmd"][:2] == [str(exe), "exec"] and "read-only" in seen["cmd"] and seen["cmd"][-1] == "-"
    assert seen["schema"]["required"] == ["value", "extra"] and seen["schema"]["additionalProperties"] is False
    assert "SYS" in seen["prompt"] and "USER" in seen["prompt"]


def test_claude_code_connection_runs_the_cli_without_tools(monkeypatch, tmp_path):
    import subprocess
    seen = {}

    def fake_run(cmd, input, capture_output, text, cwd, timeout):
        seen["cmd"], seen["prompt"] = cmd, input
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"is_error": False, "structured_output": {"value": "x"}}), "")

    exe = tmp_path / "claude"; exe.write_text("")
    monkeypatch.setattr(cloud, "CLAUDE_PATHS", (str(exe),))
    monkeypatch.setattr(subprocess, "run", fake_run)
    out = cloud.chat_json(settings.load(), "claude_code", "SYS", "USER",
                          {"type": "object", "properties": {"value": {"type": "string"}}})
    assert out == {"value": "x"} and seen["prompt"] == "USER"
    cmd = seen["cmd"]
    assert cmd[:2] == [str(exe), "-p"] and cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--system-prompt") + 1] == "SYS"
    assert json.loads(cmd[cmd.index("--json-schema") + 1])["additionalProperties"] is False


def test_qwen2511_refs_pick_face_photos_and_share_three_slots(client, monkeypatch):
    from studio import workflows
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    hirad, photo, v = _sheet_character(sid, "Hirad", ["front", "profile"])
    kasra, kphoto, _ = _sheet_character(sid, "Kasra", ["front"])
    faces = {photo: 140, v["front"]: 0, v["profile"]: 100, kphoto: 90}     # front sheet image: from behind, no face
    monkeypatch.setattr(jobs, "_face_size", lambda rel: faces.get(rel, 50))
    b = store.bible(sid)
    one = {"framing": "medium", "action": "Hirad smiles.", "characters": [{"id": hirad["id"]}]}
    refs = jobs._qwen2511_refs(one, b)
    assert [r for _, r in refs] == [photo, v["profile"]]                  # largest faces first, faceless skipped
    two = {**one, "characters": [{"id": hirad["id"]}, {"id": kasra["id"]}]}
    assert [r for _, r in jobs._qwen2511_refs(two, b)] == [photo, kphoto]  # one each before anyone gets two
    insert = {**one, "framing": "close-up", "action": "Only the shoes and lower legs are in frame."}
    assert jobs._qwen2511_refs(insert, b) == []
    prompt = jobs.qwen2511_prompt(one, b, refs)
    assert prompt.startswith("Medium shot: framed from the waist up. Image 1 is a photo of Hirad. "
                             "Image 2 is another photo of Hirad.") and "not a collage" in prompt
    assert jobs._visible_outfit("navy hoodie, dark trousers, white sneakers", "close-up") == "navy hoodie"
    assert jobs._visible_outfit("navy hoodie, dark trousers, white sneakers", "medium") == "navy hoodie, dark trousers"
    assert jobs._visible_outfit("navy hoodie, dark trousers, white sneakers", "wide").endswith("white sneakers")
    wf = workflows.qwen2511_image(settings.load(), prompt, 1, 768, 1344, 2, ["a.png", "b.png"])
    kinds = {n["class_type"] for n in wf.values()}
    assert {"FluxKontextMultiReferenceLatentMethod", "CFGNorm", "TextEncodeQwenImageEditPlus"} <= kinds
    assert "LoraLoaderModelOnly" not in kinds and wf["9"]["inputs"]["steps"] == 4 and wf["8"]["inputs"]["batch_size"] == 2


def test_qwen2511_keeps_approved_character_reference_when_face_detector_cannot_detect_it(client, monkeypatch):
    sid = client.post("/api/series", json={"name": "Dance"}).json()["id"]
    child, child_photo, _ = _sheet_character(sid, "Child in the reference photos", [])
    sonic = store.save_character(sid, {**store.new_character("Sonic", appearance="animated hedgehog"),
                                       "id": ""}, bump=False)
    sonic_path = os.path.join(store.char_dir(sid, sonic["id"]), "refs", "sonic.png")
    os.makedirs(os.path.dirname(sonic_path), exist_ok=True)
    with open(sonic_path, "wb") as output:
        output.write(png())
    sonic_photo = store.rel(sonic_path)
    sonic["refs"] = [sonic_photo]
    store.save_character(sid, sonic, bump=False)

    monkeypatch.setattr(jobs, "_face_size", lambda rel: 0 if rel == sonic_photo else 120)
    b = store.bible(sid)
    shot = {"framing": "wide", "action": "Both characters dance.",
            "characters": [{"id": child["id"]}, {"id": sonic["id"]}]}

    refs = jobs._qwen2511_refs(shot, b)

    assert [(character["name"], photo) for character, photo in refs] == [
        ("Child in the reference photos", child_photo),
        ("Sonic", sonic_photo),
    ]
    prompt = jobs.qwen2511_prompt(shot, b, refs)
    assert "Image 2 is a photo of Sonic." in prompt
    assert "Do not humanize or redesign animated or nonhuman characters." in prompt


def test_pasted_threshold_is_higher_for_sources_that_draw_from_the_photo():
    from studio import detect
    shot = {"first_frame": {"subjects": [{"id": "h", "visibility": "upper_body"}]}}
    measured = {"people": 1, "faces": [{"sims": {"h": 0.9}, "in_body": True}]}
    assert any("pasted" in x for x in detect.compare(shot, {}, measured)[0])
    assert not any("pasted" in x for x in detect.compare(shot, {}, measured, pasted=detect.PASTED_FROM_PHOTO)[0])
