"""Removing generated character-sheet images and location plate candidates, selected or all at once."""
import pytest
from fastapi.testclient import TestClient

from studio import elements, jobs, settings, store
from studio.app import app


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Chemistry")["id"]
    c = store.new_character("Maryam", appearance="dark hair")
    c["sheet"] = [{"file": f"series/{sid}/bible/characters/maryam/sheet/front_00{i}.png", "view": "front"}
                  for i in (1, 2, 3)]
    c["refs"] = [c["sheet"][0]["file"]]
    store.save_character(sid, c, bump=False)
    loc = store.new_location("Apartment", variants={"day": ""})
    loc["candidates"] = [{"file": f"series/{sid}/bible/locations/apartment/candidates/day_00{i}.png",
                          "variant": "day"} for i in (1, 2, 3)]
    loc["plates"] = {"day": loc["candidates"][1]["file"]}
    store.save_location(sid, loc, bump=False)
    return sid, TestClient(app)


def test_remove_selected_sheet_images(project):
    sid, client = project
    files = [x["file"] for x in store.get_character(sid, "maryam")["sheet"]]
    r = client.post(f"/api/s/{sid}/characters/maryam/sheet/remove", json={"files": [files[1]]})
    assert r.status_code == 200 and r.json()["removed"] == 1
    assert [x["file"] for x in store.get_character(sid, "maryam")["sheet"]] == [files[0], files[2]]


def test_remove_all_sheet_images_keeps_references(project):
    sid, client = project
    ref = store.get_character(sid, "maryam")["refs"][0]
    r = client.post(f"/api/s/{sid}/characters/maryam/sheet/remove", json={"all": True}).json()
    assert r["removed"] == 2 and r["kept"] == [ref]
    assert [x["file"] for x in store.get_character(sid, "maryam")["sheet"]] == [ref]


def test_remove_all_candidates_keeps_approved_plates(project):
    sid, client = project
    plate = store.get_location(sid, "apartment")["plates"]["day"]
    r = client.post(f"/api/s/{sid}/locations/apartment/candidates/remove", json={"all": True}).json()
    assert r["removed"] == 2 and r["kept"] == [plate]
    assert [x["file"] for x in store.get_location(sid, "apartment")["candidates"]] == [plate]


def test_bad_requests_change_nothing(project):
    sid, client = project
    url = f"/api/s/{sid}/locations/apartment/candidates/remove"
    assert client.post(url, json={}).status_code == 400
    assert client.post(url, json={"files": ["series/other/x.png"]}).status_code == 400
    assert len(store.get_location(sid, "apartment")["candidates"]) == 3


def test_locked_character_keeps_the_views_frames_use(project, monkeypatch):
    sid, client = project
    c = store.get_character(sid, "maryam")
    look_view = c["sheet"][2]["file"]
    c["sheet"][2]["brief_look"] = "short dark hair"
    store.save_character(sid, c, bump=False)
    monkeypatch.setattr("studio.prompts.brief_look", lambda ch: "short dark hair")
    elements.set_locked(sid, "character", "maryam", True)
    r = client.post(f"/api/s/{sid}/characters/maryam/sheet/remove", json={"all": True}).json()
    assert r["removed"] == 1 and r["kept"] == sorted([c["refs"][0], look_view])


def test_locked_character_without_references_keeps_its_sheet(project):
    sid, client = project
    c = store.get_character(sid, "maryam")
    store.save_character(sid, {**c, "refs": []}, bump=False)
    elements.set_locked(sid, "character", "maryam", True)
    r = client.post(f"/api/s/{sid}/characters/maryam/sheet/remove", json={"all": True})
    assert r.status_code == 409 and "locked" in r.json()["detail"]
    assert len(store.get_character(sid, "maryam")["sheet"]) == 3


def test_refused_while_that_element_renders(project, monkeypatch):
    sid, client = project
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [
        {"kind": "plates", "status": "running", "params": {"sid": sid, "lid": "apartment"}}])
    r = client.post(f"/api/s/{sid}/locations/apartment/candidates/remove", json={"all": True})
    assert r.status_code == 409
    assert client.post(f"/api/s/{sid}/characters/maryam/sheet/remove", json={"all": True}).status_code == 200
