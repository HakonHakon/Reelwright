"""Elements: readiness of the references an episode uses, identity locks, and the OpenArt upload cache."""
from fastapi.testclient import TestClient
from PIL import Image

from studio import elements, openart_mcp, planner, settings, store
from studio.app import app


def _png(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), "red").save(path)
    return path


def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Chemistry")["id"]
    maryam = store.save_character(sid, store.new_character("Maryam", appearance="dark hair"), bump=False)
    store.save_character(sid, store.new_character("Hakon", appearance="glasses"), bump=False)
    store.save_location(sid, store.new_location("Apartment", variants={"day": ""}), bump=False)
    photo = _png(tmp_path / "series" / sid / "bible" / "characters" / "maryam" / "refs" / "a.png")
    maryam["refs"] = [store.rel(str(photo))]
    store.save_character(sid, maryam, bump=False)
    eid = store.create_episode(sid, "Pilot")["id"]

    def shots(ep):
        ep["shots"] = [planner.new_shot(id="S01_SH01", scene_id="S01", location_id="apartment", time_of_day="day",
                                        characters=[{"id": "maryam", "outfit": "default"},
                                                    {"id": "hakon", "outfit": "default"}]),
                       planner.new_shot(id="S01_SH02", scene_id="S01", location_id="rooftop",
                                        characters=[{"id": "maryam", "outfit": "default"}])]
    store.update_episode(sid, eid, shots)
    return sid, eid


def test_readiness_lists_missing_references(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    data = elements.episode_elements(sid, eid)
    rows = {r["id"]: r for r in data["elements"]}
    assert rows["maryam"]["shots"] == 2 and rows["maryam"]["issues"] == [
        "only 1 reference photo: add three-quarter and profile views so faces hold at other angles"]
    assert not rows["hakon"]["ready"] and "no approved photo" in rows["hakon"]["issues"][0]
    assert not rows["apartment"]["ready"] and "no approved plate" in rows["apartment"]["issues"][0]
    assert data["unknown"] == ["location rooftop"] and not data["ok"]


def test_locked_identity_cannot_change_until_unlocked(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    client = TestClient(app, client=("127.0.0.1", 43210))
    assert client.post(f"/api/s/{sid}/elements/lock", json={"kind": "character", "id": "maryam", "locked": True}).json()["locked"]
    response = client.put(f"/api/s/{sid}/characters/maryam", json={"appearance": "blonde hair"})
    assert response.status_code == 409 and "locked" in response.json()["detail"]
    assert client.put(f"/api/s/{sid}/characters/maryam", json={"acting_notes": "calm"}).status_code == 200
    assert client.post(f"/api/s/{sid}/characters/maryam/refs", json={"remove": "x"}).status_code == 409
    unlocked = client.put(f"/api/s/{sid}/characters/maryam", json={"appearance": "blonde hair", "locked": False})
    assert unlocked.status_code == 200 and unlocked.json()["appearance"] == "blonde hair"
    assert client.get(f"/api/s/{sid}/e/{eid}/elements").json()["total"] == 3


def test_openart_reference_uploads_each_image_once(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    image = _png(tmp_path / "ref.png")
    calls = []
    monkeypatch.setattr(openart_mcp, "_upload_frame",
                        lambda job, client, path, purpose="", label="": calls.append(path) or {"url": "https://x/1", "label": label})
    first = openart_mcp.reference(None, None, str(image), label="@Maryam character reference")
    again = openart_mcp.reference(None, None, str(image), label="Image 2")
    assert len(calls) == 1 and first["url"] == again["url"] and again["label"] == "Image 2"
    openart_mcp.reference(None, None, str(image), purpose="create-image")      # another purpose is another asset
    assert len(calls) == 2


def test_approving_a_plate_clears_draft_and_describe_uses_it(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    loc = store.get_location(sid, "apartment")
    loc["draft"] = True
    plate = _png(tmp_path / "series" / sid / "bible" / "locations" / "apartment" / "candidates" / "day_001.png")
    loc["candidates"] = [{"file": store.rel(str(plate)), "variant": "day", "source": "zimage"}]
    store.save_location(sid, loc, bump=False)
    client = TestClient(app, client=("127.0.0.1", 43210))
    approved = client.post(f"/api/s/{sid}/locations/apartment/approve", json={"file": store.rel(str(plate)), "variant": "day"})
    assert approved.json()["draft"] is False
    seen = {}

    def fake_chat(s, role, system, prompt, schema, images=None, **kw):
        seen.update(role=role, images=images, prompt=prompt)
        return {"name": "Flat", "description": "Bare plaster room.", "palette": "grey", "lighting": "cold window light"}
    monkeypatch.setattr("studio.app.llm.chat", fake_chat)
    fields = client.post(f"/api/s/{sid}/locations/apartment/describe-reference", json={"variant": "day"}).json()
    assert seen["role"] == "vision" and seen["images"][0].endswith("day_001.png") and "Never mention people" in seen["prompt"]
    assert fields["lighting"] == "cold window light" and fields["variant"] == "day" and fields["picture"].endswith("day_001.png")
    assert client.post(f"/api/s/{sid}/locations/apartment/describe-reference", json={"file": "elsewhere.png"}).status_code == 400


def test_identity_risks_are_named_before_spending():
    b = {"characters": {"maryam": {"id": "maryam", "name": "Maryam", "refs": []}}}
    wide = {"framing": "medium wide", "characters": [{"id": "maryam"}]}
    risks = elements.identity_risks(wide, b)
    assert "no reference photo" in risks[0]["text"] and risks[0]["fix"] is None
    assert "faces small" in risks[1]["text"] and risks[1]["fix"]["type"] == "framing"
    close = {"framing": "close-up", "characters": [{"id": "maryam"}]}
    assert len(elements.identity_risks(close, b)) == 1
    assert elements.identity_risks({"framing": "wide", "characters": []}, b) == []


def test_reference_angles_are_kept_and_used(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    client = TestClient(app, client=("127.0.0.1", 43210))
    import io
    buf = io.BytesIO(); Image.new("RGB", (8, 8), "blue").save(buf, "PNG")
    up = client.post(f"/api/s/{sid}/characters/hakon/upload", data={"kind": "ref", "view": "profile"},
                     files={"file": ("side.png", buf.getvalue(), "image/png")}).json()
    side = up["refs"][-1]
    assert up["ref_views"][side] == "profile" and up["draft"] is False
    assert client.post(f"/api/s/{sid}/characters/hakon/refs", json={"view": {"file": side, "view": "sideways"}}).status_code == 400
    c = client.post(f"/api/s/{sid}/characters/hakon/refs", json={"view": {"file": side, "view": "three_quarter"}}).json()
    assert elements.ref_view(c, side) == "three_quarter"
    from studio import jobs
    close = jobs._character_views(store.get_character(sid, "hakon"), {"outfit": "default"}, close=True)
    assert close == [side]                                   # the only reference, now tagged three-quarter
    rows = {r["id"]: r for r in elements.episode_elements(sid, eid)["elements"]}
    assert rows["hakon"]["views"] == ["three_quarter"] and "only 1 reference photo" in rows["hakon"]["issues"][0]


def test_fix_and_continue_reframes_and_queues_angles(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    def wide(ep):
        sh = ep["shots"][0]
        sh["framing"], sh["camera"] = "medium wide", "Eye-level medium-wide two-shot, static"
    store.update_episode(sid, eid, wide)
    client = TestClient(app, client=("127.0.0.1", 43210))
    queued = []
    monkeypatch.setattr("studio.app._submit", lambda kind, title, fn, **p: queued.append(p) or {"id": "j"})
    b = store.bible(sid)
    risks = elements.identity_risks(store.get_episode(sid, eid)["shots"][0], b)
    fixes = [r["fix"] for r in risks if r["fix"]]
    assert {f["type"] for f in fixes} == {"framing", "angles"}             # Maryam has one front photo only
    assert client.post(f"/api/s/{sid}/e/{eid}/frames/fix", json={"fixes": [{"type": "framing", "shot_id": "S01_SH02",
                                                                           "to": "close-up"}]}).status_code == 409
    out = client.post(f"/api/s/{sid}/e/{eid}/frames/fix", json={"fixes": fixes}).json()
    shot = store.find_shot(store.get_episode(sid, eid), "S01_SH01")
    assert shot["framing"] == "medium" and shot["camera"] == "Eye-level medium two-shot, static"
    assert queued == [{"sid": sid, "cid": "maryam", "source": "qwen_refs", "add_angles": True}] and len(out["applied"]) == 2


def test_vertical_projects_get_vertical_frames_and_video(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Vertical")["id"]
    first = store.create_episode(sid, "One")
    assert "video" not in first                                         # a 16:9 project needs no override
    store.save_style(sid, {"aspect": "9:16"})
    ep = store.get_episode(sid, first["id"])
    assert ep["video"] == {"width": 576, "height": 1024} and ep["image"] == {"width": 768, "height": 1344}
    assert settings.for_episode(settings.load(), ep)["video"]["fps"] == 24
    second = store.create_episode(sid, "Two")
    assert second["sizes_from_aspect"] == "9:16"
    store.update_episode(sid, second["id"], lambda e: e.update(video={"width": 1080, "height": 1920},
                                                                sizes_from_aspect=None))
    store.save_style(sid, {"aspect": "1:1"})                             # a hand-set size is kept
    assert store.get_episode(sid, second["id"])["video"]["width"] == 1080
    assert store.get_episode(sid, first["id"])["video"] == {"width": 768, "height": 768}
