"""Character library: trained characters are read-only, projects get locked copies that follow the library, the
Director fills and updates them, and the user's own library characters stay editable."""
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio import character_library as lib, director, elements, planner, settings, store, workflows
from studio.app import app


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    photo = tmp_path / "front.jpg"
    Image.new("RGB", (64, 64), "tan").save(photo)
    entry = lib.create({"id": "maryam", "name": "Maryam", "trigger": "hknbln woman", "appearance": "A woman, 30.",
                        "outfits": {"default": "olive top"},
                        "image_lora": {"name": "character_library/m.safetensors", "strength": 1.0, "model_family": "zimage"},
                        "video_lora": {"name": "m_wan.safetensors", "strength": 1.0, "trigger": "m4ry4m"},
                        "ref_views": {str(photo): "front"}}, trained=True, ref_files=[str(photo)])
    sid = store.create_series("Film")["id"]
    eid = store.create_episode(sid, "One")["id"]
    return sid, eid, entry, TestClient(app, client=("127.0.0.1", 43210))


def test_a_trained_character_joins_a_project_locked_with_its_models(world):
    sid, eid, entry, client = world
    assert entry["refs"] == ["character_library/maryam/refs/front.jpg"] and entry["missing"] == []
    c = client.post(f"/api/s/{sid}/characters/from_library", json={"library_id": "maryam"}).json()
    assert c["locked"] and c["library"] == {"id": "maryam", "version": 1, "trained": True, "actor": "Maryam"}
    assert c["image_lora"]["model_family"] == "zimage" and c["trigger"] == "hknbln woman"
    assert c["refs"][0].startswith(f"series/{sid}/bible/characters/maryam/refs/library/")
    assert c["ref_views"] == {c["refs"][0]: "front"}
    edit = client.put(f"/api/s/{sid}/characters/maryam", json={"appearance": "someone else"})
    assert edit.status_code == 409 and "face cannot be edited" in edit.json()["detail"]
    assert client.put(f"/api/s/{sid}/characters/maryam", json={"voice": {"wpm": 150}}).status_code == 200
    with pytest.raises(elements.Locked):
        elements.set_locked(sid, "character", "maryam", False)
    assert client.put("/api/character_library/maryam", json={"name": "X"}).status_code == 409
    assert client.delete("/api/character_library/maryam").status_code == 409


def test_an_actor_plays_a_role_whose_name_and_costume_are_the_films(world, monkeypatch):
    sid, eid, entry, client = world
    mother = client.post(f"/api/s/{sid}/characters/from_library", json={"library_id": "maryam", "role": "Mother"}).json()
    assert mother["id"] == "mother" and mother["name"] == "Mother" and mother["library"]["actor"] == "Maryam"
    assert mother["trigger"] == "hknbln woman" and mother["locked"]
    other = store.create_series("Second")["id"]
    nora = lib.add_to_project(other, "maryam", "Nora")
    assert nora["name"] == "Nora"
    # the role is the film's: name, costume and notes change; the face does not
    ok = client.put(f"/api/s/{sid}/characters/mother", json={"name": "Mom", "outfits": {"default": "red coat"}})
    assert ok.status_code == 200 and ok.json()["name"] == "Mom" and ok.json()["trigger"] == "hknbln woman"
    assert client.put(f"/api/s/{sid}/characters/mother", json={"trigger": "x"}).status_code == 409
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: {"in_scope": True, "reply": "ok", "actions": [
        {"type": "edit_character", "target": "mother", "field": "outfit:robe", "value": "long cream robe", "reason": "r"},
        {"type": "edit_character", "target": "mother", "field": "trigger", "value": "other", "reason": "r"}]})
    turn = director.chat({}, sid, eid, "she wears a robe")
    assert [a["status"] for a in turn["actions"]] == ["proposed", "invalid"]          # trigger comes from training
    director.apply(sid, eid, turn["actions"][0]["id"])
    assert store.get_character(sid, "mother")["outfits"]["robe"] == "long cream robe"
    assert "robe" not in store.get_character(other, "nora")["outfits"]                # another film's role untouched
    # the actor's face changes reach every role, the roles keep their names and costumes
    lib.director_update("maryam", {"ref_views": {}})
    e = lib.get("maryam"); e["image_lora"] = {**e["image_lora"], "strength": 0.8}; lib._save(e); lib.sync_projects("maryam")
    assert store.get_character(sid, "mother")["image_lora"]["strength"] == 0.8
    assert store.get_character(sid, "mother")["name"] == "Mom" and store.get_character(other, "nora")["name"] == "Nora"
    with pytest.raises(lib.LibraryError):
        lib.director_update("maryam", {"image_lora": {}})


def test_the_face_detailer_leaves_the_lora_actor_and_fixes_the_rest():
    from studio import face_detail
    faces = [{"box": [100, 50, 60, 60]}, {"box": [400, 120, 40, 40]}]
    people = [{"id": "mother", "position": "left", "skip": True}, {"id": "kid", "position": "right"}]
    pairs = face_detail.assign(faces, people)
    assert [(f["box"][0], p["id"]) for f, p in pairs] == [(100, "mother"), (400, "kid")]   # matched by position


def test_the_director_can_cast_a_library_character(world, monkeypatch):
    sid, eid, entry, client = world
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: {"in_scope": True, "reply": "ok", "actions": [
        {"type": "add_library_character", "target": "maryam", "field": "", "value": "", "reason": "she plays Nora"}]})
    turn = director.chat({}, sid, eid, "use Maryam")
    assert turn["actions"][0]["summary"] == "Cast Maryam from the character library (trained face, locked)"
    director.apply(sid, eid, turn["actions"][0]["id"])
    assert store.get_character(sid, "maryam")["library"]["trained"]


def test_your_own_library_characters_stay_editable(world):
    sid, eid, entry, client = world
    store.save_character(sid, store.new_character("Hakon", appearance="A man with glasses."), bump=False)
    saved = client.post("/api/character_library", json={"from": {"sid": sid, "cid": "hakon"}}).json()
    assert saved["library"]["trained"] is False and store.get_character(sid, "hakon")["library"]["id"] == saved["id"]
    out = client.put(f"/api/character_library/{saved['id']}", json={"appearance": "A man with round glasses."}).json()
    assert out["appearance"] == "A man with round glasses."
    assert store.get_character(sid, "hakon")["appearance"] == "A man with round glasses."      # project follows
    assert client.delete(f"/api/character_library/{saved['id']}").status_code == 200


def test_z_image_draws_with_the_character_lora():
    s = settings.load()
    wf = workflows.zimage_image(s, "hknbln woman", 1, 768, 1024, loras=[{"name": "character_library/m.safetensors", "strength": 0.9}])
    lora = next(n for n in wf.values() if n["class_type"] == "LoraLoaderModelOnly")
    assert lora["inputs"]["lora_name"] == "character_library/m.safetensors" and lora["inputs"]["model"] == ["1", 0]
    assert wf["11"]["inputs"]["model"][0] != "1"                                       # sampling runs on the LoRA model


def test_a_shot_with_a_trained_character_draws_on_z_image_with_her_trigger(world):
    from studio import jobs, prompts
    sid, eid, entry, client = world
    lib.add_to_project(sid, "maryam")
    b = store.bible(sid)
    sh = planner.new_shot(id="S01_SH01", characters=[{"id": "maryam", "outfit": "default"}], action="She smiles.",
                          framing="medium")
    assert jobs._resolve_source(sh, b) == "flux_lora"              # LoRA characters draw with their own model
    assert prompts.image_loras(sh, b, 1.0) == [{"name": "character_library/m.safetensors", "strength": 1.0,
                                                "model_family": "zimage"}]
    assert "hknbln woman" in prompts.image_prompt(sh, b)


def test_an_existing_character_can_be_played_by_a_library_actor(world):
    sid, eid, entry, client = world
    own = store.new_character("Mo", appearance="someone"); own["outfits"] = {"default": "pink leggings"}
    store.save_character(sid, own, bump=False)
    c = client.post(f"/api/s/{sid}/characters/from_library",
                    json={"library_id": "maryam", "role": "Mo", "character_id": "mo"}).json()
    assert c["id"] == "mo" and c["name"] == "Mo" and c["trigger"] == "hknbln woman"
    assert c["library"]["id"] == "maryam" and c["locked"] and c["outfits"]["default"] == "pink leggings"
    assert c["appearance"] == entry["appearance"]                       # the face is the actor's now


def test_approving_a_films_only_take_picks_it(world, monkeypatch):
    from studio import app as app_mod
    sid, eid, entry, client = world
    monkeypatch.setattr(store, "get_series", lambda s: {"id": s, "production_type": "movie"})
    def setup(ep):
        sh = planner.new_shot(id="S01_SH01", order=0)
        sh["frame"].update(candidates=[{"file": "f.png"}], selected=0, locked=True)
        sh["takes"].update(items=[{"file": "t.mp4"}], selected=None, locked=False)
        ep["shots"] = [sh]; ep["gates"]["frames"] = True
    store.update_episode(sid, eid, setup)
    r = client.post(f"/api/s/{sid}/e/{eid}/shots/S01_SH01/take", json={"lock": True})
    assert r.status_code == 200
    t = store.get_episode(sid, eid)["shots"][0]["takes"]
    assert t["selected"] == 0 and t["locked"]


def test_film_takes_render_in_batches(world, monkeypatch):
    from fastapi import HTTPException
    from studio import app as app_mod
    sid, eid, entry, client = world
    monkeypatch.setattr(store, "get_series", lambda s: {"id": s, "production_type": "movie"})
    def setup(ep):
        shots = []
        for i in range(4):
            sh = planner.new_shot(id=f"S01_SH0{i+1}", order=i)
            sh["frame"].update(candidates=[{"file": "f.png"}], selected=0, locked=True)
            shots.append(sh)
        shots[0]["takes"].update(items=[{"file": "t.mp4"}], selected=0, locked=True)
        shots[1]["takes"].update(items=[{"file": "t.mp4"}], selected=None, locked=False)
        shots[3]["start_mode"] = "chain"
        ep["shots"] = shots; ep["gates"]["frames"] = True
    store.update_episode(sid, eid, setup)
    body = {}
    with pytest.raises(HTTPException):         # SH04 chains from SH03, whose take is not approved yet
        app_mod._guard_movie_take_step(sid, eid, {"shot_ids": ["S01_SH04"]})
    app_mod._guard_movie_take_step(sid, eid, {"shot_ids": ["S01_SH02", "S01_SH03"]})   # several at once
    with pytest.raises(HTTPException):         # an approved take needs unlocking first
        app_mod._guard_movie_take_step(sid, eid, {"shot_ids": ["S01_SH01"]})
    store.update_episode(sid, eid, lambda ep: ep["shots"][3].update(start_mode="new"))
    app_mod._guard_movie_take_step(sid, eid, body)
    assert body["shot_ids"] == ["S01_SH03", "S01_SH04"]                                 # missing takes only
