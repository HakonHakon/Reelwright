"""The Director proposes validated changes; only stored proposals are applied, and locked elements are respected."""
import pytest
from fastapi.testclient import TestClient

from studio import director, elements, planner, settings, store
from studio.app import app


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Chemistry")["id"]
    store.save_character(sid, store.new_character("Maryam", appearance="dark hair"), bump=False)
    store.save_location(sid, store.new_location("Apartment", variants={"day": ""}), bump=False)
    eid = store.create_episode(sid, "Pilot")["id"]

    def shots(ep):
        ep["scenes"] = [{"id": "S01", "location_id": "apartment", "summary": "stand-off"}]
        ep["shots"] = [planner.new_shot(id=f"S01_SH0{i}", scene_id="S01", order=i - 1, location_id="apartment",
                                        characters=[{"id": "maryam", "position": "left", "outfit": "default"}])
                       for i in (1, 2, 3)]
    store.update_episode(sid, eid, shots)
    return sid, eid


def reply(actions, monkeypatch, seen=None):
    def fake_chat(s, role, system, user, schema, **kw):
        if seen is not None:
            seen.update(system=system, user=user)
        return {"in_scope": True, "reply": "Here is what I would change.", "actions": actions}
    monkeypatch.setattr(director.llm, "chat", fake_chat)


def test_proposals_are_validated_and_applied_only_on_request(project, monkeypatch):
    sid, eid = project
    seen = {}
    reply([{"type": "edit_shot", "target": "S01_SH02", "field": "framing", "value": "close-up", "reason": "intimacy"},
           {"type": "edit_shot", "target": "all", "field": "video_mode", "value": "element2video", "reason": "consistency"},
           {"type": "edit_shot", "target": "S09_SH01", "field": "framing", "value": "wide", "reason": "x"},
           {"type": "delete_shot", "target": "S01_SH03", "reason": "budget"}], monkeypatch, seen)
    turn = director.chat({}, sid, eid, "Tighten the stand-off")
    assert '"id": "S01_SH02"' in seen["user"] and "locked" in seen["system"]
    statuses = [a["status"] for a in turn["actions"]]
    assert statuses == ["proposed", "proposed", "invalid", "proposed"]
    assert store.find_shot(store.get_episode(sid, eid), "S01_SH02")["framing"] == "medium"   # nothing changed yet
    for a in turn["actions"]:
        if a["status"] == "proposed":
            director.apply(sid, eid, a["id"])
    e = store.get_episode(sid, eid)
    assert [sh["id"] for sh in e["shots"]] == ["S01_SH01", "S01_SH02"]
    assert store.find_shot(e, "S01_SH02")["framing"] == "close-up"
    assert all(sh["video_mode"] == "element2video" for sh in e["shots"])
    with pytest.raises(director.Invalid):
        director.apply(sid, eid, turn["actions"][0]["id"])                # already applied


def test_locked_character_edit_is_refused(project, monkeypatch):
    sid, eid = project
    elements.set_locked(sid, "character", "maryam", True)
    reply([{"type": "edit_character", "target": "maryam", "field": "appearance", "value": "blonde", "reason": "x"},
           {"type": "unlock_element", "target": "character:maryam", "field": "", "value": "", "reason": "to edit"}],
          monkeypatch)
    turn = director.chat({}, sid, eid, "Make her blonde")
    assert turn["actions"][0]["status"] == "invalid" and "locked" in turn["actions"][0]["summary"]
    director.apply(sid, eid, turn["actions"][1]["id"])
    assert not store.get_character(sid, "maryam")["locked"]


def test_director_changes_the_project_style(project, monkeypatch):
    sid, eid = project
    store.save_style(sid, {**store.get_style(sid), "look": "stylised 3D animated film"})
    seen = {}
    reply([{"type": "edit_style", "target": "project", "field": "look", "value": "photorealistic live action",
            "reason": "real faces"},
           {"type": "edit_style", "target": "project", "field": "aspect", "value": "9:16", "reason": "x"},
           {"type": "edit_style", "target": "project", "field": "look", "value": "  ", "reason": "x"}],
          monkeypatch, seen)
    turn = director.chat({}, sid, eid, "Maryam should look like a real person, not a cartoon")
    assert "stylised 3D animated film" in seen["user"] and "edit_style" in seen["system"]
    assert [a["status"] for a in turn["actions"]] == ["proposed", "invalid", "invalid"]
    assert store.get_style(sid)["look"] == "stylised 3D animated film"            # nothing changed yet
    director.apply(sid, eid, turn["actions"][0]["id"])
    assert store.get_style(sid)["look"] == "photorealistic live action"


def test_new_projects_default_to_live_action(project):
    sid, _ = project
    style = store.get_style(sid)
    assert "photorealistic" in style["look"] and "photorealistic" not in style["negative"]


def test_off_topic_answers_become_a_refusal_with_no_actions(project, monkeypatch):
    sid, eid = project
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: {"in_scope": False, "reply": "The capital is Oslo.",
                                                              "actions": [{"type": "delete_shot", "target": "all"}]})
    turn = director.chat({}, sid, eid, "What is the capital of Norway?")
    assert turn["content"] == director.REFUSAL and turn["actions"] == []


def test_api_applies_stored_proposals_and_queues_replans(project, monkeypatch):
    sid, eid = project
    client = TestClient(app, client=("127.0.0.1", 43210))
    reply([{"type": "replan_scene", "target": "S01", "field": "", "value": "Two shots only: wide, then her eyes.",
            "reason": "budget"}], monkeypatch)
    submitted = []
    monkeypatch.setattr("studio.app._submit", lambda kind, title, fn, **p: submitted.append((kind, p)) or {"id": "j1"})
    turn = client.post(f"/api/s/{sid}/e/{eid}/director/chat", json={"message": "Make S01 two shots"}).json()
    assert client.post(f"/api/s/{sid}/e/{eid}/director/apply", json={"id": "forged"}).status_code == 404
    result = client.post(f"/api/s/{sid}/e/{eid}/director/apply", json={"id": turn["actions"][0]["id"]}).json()
    assert result["job"] == {"id": "j1"} and submitted[0][1]["scene_id"] == "S01"
    assert store.get_episode(sid, eid)["scenes"][0]["director_note"].startswith("Two shots only")
    assert len(client.get(f"/api/s/{sid}/e/{eid}/director").json()["messages"]) == 2


def test_director_always_writes_english():
    from studio import beatfilm, director
    assert "Always write in ENGLISH" in director.system_prompt()
    assert "ENGLISH" in beatfilm.PLAN_SYSTEM and "ENGLISH" in beatfilm.DIRECTOR_SYSTEM
