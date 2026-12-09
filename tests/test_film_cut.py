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


def test_take_lock_and_explicit_cut_replacement(cut_project):
    import shutil
    sid, eid, video, _ = cut_project
    client = TestClient(app)
    base = f"/api/s/{sid}/e/{eid}"
    cut = client.get(f"{base}/film/cut").json()["cut"]
    assert client.put(f"{base}/film/cut", json=cut).status_code == 200
    other = video.replace("take.mp4", "alternate.mp4")
    shutil.copyfile(store.abs_media(video), store.abs_media(other))
    def add_take(ep):
        beat = beatfilm.find_beat(ep["film"], "SC1_B1")[2]
        beat["clip"]["history"].append({"file": other, "seconds": 2, "engine": "ltx"})
    store.update_episode(sid, eid, add_take)
    edit = f"{base}/film_edit"
    def change(**body):
        return client.post(edit, json={"beat": "SC1_B1", **body})
    assert change(take_lock=True).is_success
    assert change(pick_clip=other).status_code == 400
    assert change(take_lock=False).is_success
    assert change(pick_clip=other).is_success
    assert client.get(f"{base}/film/cut").json()["cut"]["segments"][0]["file"] == video
    replace = f"{base}/film/cut/replace-take"
    assert client.post(replace, json={"beat": "SC1_B1", "revision": 0}).status_code == 400
    result = client.post(replace, json={"beat": "SC1_B1", "revision": 1}).json()["cut"]
    assert result["segments"][0]["file"] == other and result["revision"] == 2


def test_soundtrack_offsets_map_word_ranges_and_preserve_export(cut_project, monkeypatch):
    from studio import film_word_sync, lipsync
    sid, eid, video, music = cut_project
    cfg = settings.load()
    def prepare(ep):
        film = ep["film"]
        _, _, beat = beatfilm.find_beat(film, "SC1_B1")
        beat["present"] = ["maryam"]
        cut = film_cut.initial(film)
        cut["music"].update(source_in=.5, start_frame=6)
        cut["made"] = {"file": video, "revision": 0}
        film["cut"] = cut
        ep["outputs"]["timeline_versions"] = [
            {"file": video, "frames": 48, "edit": film_cut.timeline_edit(cut, film, 24)}]
    ep = store.update_episode(sid, eid, prepare)
    *_, windows = film_word_sync.plan(ep, [[1, 1.25]], "maryam")
    assert windows == [(18, 24, 0, 48)]
    with pytest.raises(ValueError, match="outside"):
        film_word_sync.plan(ep, [[.1, .2]], "maryam")
    _, track, start, length = film_word_sync.song_take_plan(
        {**ep, "film": {**ep["film"], "cut": {**ep["film"]["cut"],
          "music": {**ep["film"]["cut"]["music"], "start_frame": 0}}}}, "SC1_B1",
        {**cfg, "video": {**cfg["video"], "fps": 24}})
    assert (track, start, length) == (music, .5, 2)
    monkeypatch.setattr(film_word_sync.comfy.Comfy, "has_node", lambda *args: True)
    monkeypatch.setattr(jobs, "_gpu_prepare", lambda *args: None)
    monkeypatch.setattr(jobs, "song_vocals", lambda *args, **kwargs: store.abs_media(music))
    def green(job, cfg, client, clip, voice, path, frames, w, h, fps, token):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=green:s={w}x{h}:r={fps}",
                        "-frames:v", str(frames), "-c:v", "libx264", path], check=True)
    monkeypatch.setattr(lipsync, "correct_clip", green)
    film_word_sync.render(Job(), sid, eid, [[1, 1.25]], "maryam")
    saved = store.get_episode(sid, eid)["film"]
    item = saved["word_sync_versions"][0]
    assert item["review"] == "pending" and item["cut_ranges"] == [[.75, 1.0]]
    assert saved["cut"]["made"]["file"] == video
    def audio_hash(path):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0",
                                        "-c", "copy", "-f", "hash", "-"])
    original, preview = map(store.abs_media, [video, item["file"]])
    assert audio_hash(original) == audio_hash(preview)
    def sample(path, t):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(t), "-i", path, "-an",
                                        "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-frames:v", "1", "-f", "rawvideo", "-"])
    assert sample(preview, .5) == sample(original, .5)
    assert sample(preview, .875) != sample(original, .875)
    assert sample(preview, 1.2) == sample(original, 1.2)


def test_detailed_3d_export_preserves_project_canvas(cut_project):
    from studio import media
    sid,eid,_,_=cut_project
    store.save_style(sid,{'aspect':'9:16','film_3d_resolution':'detail'})
    def configure(ep):
        ep['film']['scenes'][0]['set3d']={'location_id':'fixture','version':'v001'}
        ep['film']['music']={}
        ep['film']['scenes'][0]['beats'][0]['dialogue']=[]
    store.update_episode(sid,eid,configure)
    result=film_cut.render(Job(),sid,eid)
    probe=media.probe(settings.load()['ffprobe'],store.abs_media(result['file']))
    assert (probe['width'],probe['height'])==(576,1024)
