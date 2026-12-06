"""Film cut adapter tests: edits persist on episode.film, then render and export without GPU work."""
import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from studio import beatfilm, film_cut, jobs, settings, store
from studio.app import app


class Job:
    def __init__(self):
        self.log = []

    def say(self, text):
        self.log.append(text)

    def check(self):
        pass


@pytest.fixture
def cut_project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [])
    sid = store.create_series("Film cut test")["id"]
    eid = store.create_episode(sid, "Test cut")["id"]
    folder = os.path.join(store.ep_dir(sid, eid), "film", "SC1")
    os.makedirs(folder, exist_ok=True)
    video = os.path.join(folder, "take.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=24:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", video], check=True)
    music = os.path.join(folder, "score.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
                    "-c:a", "pcm_s16le", music], check=True)
    video_rel, music_rel = store.rel(video), store.rel(music)
    film = beatfilm.normalize({"brief": "A cut test", "music": {"file": music_rel, "tags": "warm"}, "scenes": [{
        "id": "SC1", "title": "Blue", "beats": [{"id": "SC1_B1", "text": "A blue frame", "duration": 2,
            "dialogue": [{"speaker": "maryam", "line": "Hello there.", "audio": music_rel}],
            "keyframe": {"selected": "series/test.png", "status": "passed"},
            "clip": {"file": video_rel, "seconds": 2, "engine": "wan", "status": "passed",
                     "history": [{"file": video_rel, "seconds": 2, "engine": "wan", "status": "passed"}],
                     "selected": video_rel}}]}]})
    def save(ep):
        ep["film"] = film
    store.update_episode(sid, eid, save)
    return sid, eid, video_rel, music_rel


def test_cut_editor_persists_segments_music_dialogue_and_titles(cut_project):
    sid, eid, video, music = cut_project
    client = TestClient(app)
    url = f"/api/s/{sid}/e/{eid}/film/cut"
    data = client.get(url).json()
    assert data["cut"]["segments"][0]["file"] == video
    cut = data["cut"]
    cut["segments"][0].update({"in": 0.2, "out": 1.5, "gap": 0.4})
    cut["dialogue"][0].update({"start": 0.6, "duration": 0.5})
    cut["music"].update({"file": music, "volume": 0.3, "duck": True, "tags": "soft piano"})
    cut["titles"] = [{"id": "title1", "text": "A short film", "start": 0.1, "duration": 0.8}]
    response = client.put(url, json=cut)
    assert response.status_code == 200, response.text
    saved = store.get_episode(sid, eid)["film"]["cut"]
    assert saved["revision"] == 1 and saved["segments"][0]["gap"] == 0.4
    assert saved["music"]["tags"] == "soft piano" and saved["titles"][0]["text"] == "A short film"
    edit = film_cut.timeline_edit(saved, store.get_episode(sid, eid)["film"], data["fps"])
    assert len(edit["clips"]) == 2 and edit["clips"][0]["gap"] == 0.4
    assert edit["music"]["duck"] and edit["music"]["duck_intervals"] == [(0.6, 1.1)]
    assert edit["audio"][0]["start_frame"] == round(0.6 * data["fps"])
    assert edit["titles"][0]["text"] == "A short film"
    stale = client.put(url, json=cut)
    assert stale.status_code == 400


def test_cut_editor_rejects_a_clip_from_another_beat(cut_project):
    sid, eid, _, _ = cut_project
    client = TestClient(app)
    url = f"/api/s/{sid}/e/{eid}/film/cut"
    cut = client.get(url).json()["cut"]
    cut["segments"][0]["file"] = "series/not-this-film.mp4"
    assert client.put(url, json=cut).status_code == 400


def test_cut_render_exports_mp4_srt_and_edl(cut_project):
    sid, eid, video, _ = cut_project
    ep = store.get_episode(sid, eid)
    view = film_cut.view(ep, settings.for_episode(settings.load(), ep))
    cut = view["cut"]
    cut["dialogue"][0].update({"start": 0.2, "duration": 0.6})
    cut["titles"] = [{"id": "title1", "text": "A short film", "start": 0, "duration": 0.7,
                      "x": 0.5, "y": 0.85, "size": 0.06, "color": "#ffffff", "box": True}]
    saved = film_cut.validate(ep, cut, settings.for_episode(settings.load(), ep))
    def apply(e):
        e["film"]["cut"] = saved
    store.update_episode(sid, eid, apply)
    result = film_cut.render(Job(), sid, eid)
    assert os.path.isfile(store.abs_media(result["file"]))
    assert "Hello there." in open(store.abs_media(result["srt"]), encoding="utf-8").read()
    assert os.path.isfile(store.abs_media(result["edl"]))
    assert os.path.basename(store.abs_media(video)) in open(store.abs_media(result["edl"]), encoding="utf-8").read()
    assert result["seconds"] > 0
