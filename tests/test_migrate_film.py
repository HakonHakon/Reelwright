import glob
import json
import os

from fastapi.testclient import TestClient

from studio import jobs, settings, store
from studio.app import app


def test_legacy_shots_convert_with_backup_and_preserve_take_data(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Kitchen")["id"]
    eid = store.create_episode(sid, "Pink Kitchen")["id"]
    frame = "series/kitchen/episodes/pink_kitchen/frames/S01_SH01/c002.png"
    take = "series/kitchen/episodes/pink_kitchen/takes/S01_SH01/take.mp4"
    legacy_shots = [{"id": "S01_SH01", "scene_id": "S01", "order": 1, "action": "Maryam lifts the cup",
                     "framing": "medium", "characters": [{"id": "maryam", "position": "right", "outfit": "grey hoodie"}],
                     "duration_s": 3.2, "dialogue": [{"speaker": "maryam", "line": "Good."}],
                     "frame": {"candidates": [{"file": frame}], "selected": 0},
                     "takes": {"items": [{"file": take, "engine": "ltx", "seconds": 3.2}], "selected": 0}},
                    {"id": "S01_SH02", "scene_id": "S01", "order": 2, "action": "She drinks",
                     "framing": "close-up", "characters": [{"id": "maryam", "position": "right"}], "duration_s": 2,
                     "frame": {"candidates": [], "selected": None}, "takes": {"items": [], "selected": None}}]
    def legacy(ep):
        ep.pop("film", None)
        ep["story"] = "A short kitchen story"
        ep["shots"] = legacy_shots
        ep["scenes"] = [{"id": "S01", "summary": "Kitchen scene"}]
    store.update_episode(sid, eid, legacy)
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [])
    response = TestClient(app).post(f"/api/s/{sid}/e/{eid}/convert_film", json={})
    assert response.status_code == 200, response.text
    migrated = store.get_episode(sid, eid)
    beats = migrated["film"]["scenes"][0]["beats"]
    assert [b["id"] for b in beats] == ["S01_SH01", "S01_SH02"]
    assert beats[0]["keyframe"]["selected"] == frame and beats[0]["keyframe"]["approved"]
    assert beats[0]["clip"]["file"] == take and beats[0]["clip"]["engine"] == "ltx"
    assert beats[0]["dialogue"] == [{"speaker": "maryam", "line": "Good."}]
    assert "shots" in migrated["legacy"] and migrated["legacy"]["shots"] == legacy_shots
    backup = response.json()["backup"]
    assert os.path.isfile(backup)
    saved = json.load(open(backup, encoding="utf-8"))
    assert saved["shots"] == legacy_shots and "film" not in saved
    again = TestClient(app).post(f"/api/s/{sid}/e/{eid}/convert_film", json={})
    assert again.status_code == 409
