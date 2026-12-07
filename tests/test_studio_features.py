"""Regression coverage for recoverable deletion, model routing and take restoration."""
import copy
import os

import pytest
from fastapi.testclient import TestClient

from studio import jobs, planner, providers, settings, store
from studio.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    return TestClient(app)


def project(client):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    eid = client.post(f"/api/s/{sid}/episodes", json={"title": "Pilot"}).json()["id"]
    sh = planner.new_shot(id="S01_SH01", order=0)
    sh["frame"]["candidates"] = [{"file": "first.png", "source": "upload"}]
    sh["frame"]["selected"] = 0
    sh["takes"]["items"] = [{"file": f"take{i}.mp4", "engine": "ltx"} for i in range(4)]
    sh["takes"]["selected"] = 2
    sh["takes"]["locked"] = True
    store.update_episode(sid, eid, lambda e: e["shots"].append(sh))
    return sid, eid, sh


def test_clone_episode_copies_story_shots_and_media(client):
    sid, eid, _ = project(client)
    frame = f"series/{sid}/episodes/{eid}/frames/S01_SH01/c001.png"
    bible_ref = f"series/{sid}/bible/characters/sam/refs/a.png"

    def attach(e):
        e["story"] = "Once upon"
        e["title"] = "Pilot"
        e["gates"]["shots"] = True
        e["shots"][0]["frame"]["candidates"][0]["file"] = frame
        e["shots"][0]["frame"]["candidates"][0]["refs"] = [bible_ref]
        e["outputs"] = {"final": f"series/{sid}/episodes/{eid}/out/final.mp4"}
        e["dialogue_takes"] = {"L1": {"file": f"series/{sid}/episodes/{eid}/uploads/line.wav", "text": "Hi"}}

    store.update_episode(sid, eid, attach)
    src = store.ep_dir(sid, eid)
    os.makedirs(os.path.join(src, "frames", "S01_SH01"), exist_ok=True)
    os.makedirs(os.path.join(src, "backups"), exist_ok=True)
    with open(os.path.join(src, "frames", "S01_SH01", "c001.png"), "wb") as f:
        f.write(b"png")
    with open(os.path.join(src, "backups", "old.json"), "w", encoding="utf-8") as f:
        f.write("{}")

    copied = client.post(f"/api/s/{sid}/e/{eid}/clone", json={"title": "Pilot copy"}).json()
    assert copied["id"] != eid and copied["title"] == "Pilot copy" and copied["story"] == "Once upon"
    assert copied["gates"]["shots"] is True
    assert copied["shots"][0]["frame"]["candidates"][0]["file"] == f"series/{sid}/episodes/{copied['id']}/frames/S01_SH01/c001.png"
    assert copied["shots"][0]["frame"]["candidates"][0]["refs"] == [bible_ref]
    assert copied["outputs"]["final"] == f"series/{sid}/episodes/{copied['id']}/out/final.mp4"
    assert copied["dialogue_takes"]["L1"]["file"].endswith(f"{copied['id']}/uploads/line.wav")
    assert os.path.isfile(os.path.join(store.ep_dir(sid, copied["id"]), "frames", "S01_SH01", "c001.png"))
    assert not os.path.exists(os.path.join(store.ep_dir(sid, copied["id"]), "backups"))
    assert store.get_episode(sid, eid)["id"] == eid
    again = client.post(f"/api/s/{sid}/e/{eid}/clone", json={"title": "Pilot copy"})
    assert again.status_code == 200 and again.json()["id"] not in (eid, copied["id"])
    assert client.post(f"/api/s/{sid}/e/missing/clone", json={}).status_code == 404
    listed = client.get(f"/api/s/{sid}").json()["episodes"]
    assert {e["id"] for e in listed} >= {eid, copied["id"], again.json()["id"]}


def test_clone_rejects_active_job(client, monkeypatch):
    sid, eid, _ = project(client)
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [{"status": "running", "params": {"sid": sid, "eid": eid}}])
    assert client.post(f"/api/s/{sid}/e/{eid}/clone", json={"title": "Copy"}).status_code == 409
    assert [e["id"] for e in store.list_episodes(sid)] == [eid]


def test_episode_sidebar_summary_includes_film_beat_count(client):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    eid = client.post(f"/api/s/{sid}/episodes", json={"title": "Pilot"}).json()["id"]
    store.update_episode(sid, eid, lambda e: e.update(film={"scenes": [
        {"beats": [{"id": "B1"}, {"id": "B2"}]}, {"beats": [{"id": "B3"}]},
    ]}))

    summary = next(row for row in client.get(f"/api/s/{sid}").json()["episodes"] if row["id"] == eid)
    assert summary["has_film"] is True
    assert summary["film_beats"] == 3
    assert summary["shots"] == 0


def test_project_and_episode_deletion_is_recoverable(client):
    sid, eid, _ = project(client)
    base = f"/api/s/{sid}"
    assert client.delete(f"{base}/e/{eid}").status_code == 200
    assert client.get(base).json()["episodes"] == []
    assert any(x.startswith(".deleted_") for x in os.listdir(os.path.join(store.series_dir(sid), "episodes")))
    assert client.delete(base).status_code == 200
    assert client.get("/api/series").json() == []
    assert client.get(base).status_code == 404
    assert any(x.startswith(".deleted_") for x in os.listdir(store.root()))


def test_deleted_bible_entries_do_not_reappear(client):
    sid, _, _ = project(client)
    for collection, name in (("characters", "Sam"), ("locations", "Kitchen")):
        entry = client.post(f"/api/s/{sid}/{collection}", json={"name": name}).json()
        assert client.delete(f"/api/s/{sid}/{collection}/{entry['id']}").status_code == 200
        assert client.get(f"/api/s/{sid}").json()["bible"][collection] == {}


def test_bulk_delete_keeps_selection_and_invalidates_reviews(client):
    sid, eid, sh = project(client)
    base = f"/api/s/{sid}/e/{eid}"
    def approve(e):
        e["gates"]["takes"] = True
        e["outputs"] = {"final": "old.mp4"}
    store.update_episode(sid, eid, approve)
    response = client.post(f"{base}/delete_assets", json={"kind": "take", "items": {sh["id"]: [0, 3]}})
    assert response.status_code == 200
    episode = response.json()
    takes = episode["shots"][0]["takes"]
    assert [x["file"] for x in takes["items"]] == ["take1.mp4", "take2.mp4"]
    assert takes["selected"] == 1 and not takes["locked"]
    assert not episode["gates"]["takes"] and not episode["outputs"]
    before = copy.deepcopy(store.get_episode(sid, eid))
    assert client.post(f"{base}/delete_assets", json={"kind": "take", "items": {sh["id"]: [9]}}).status_code == 400
    assert store.get_episode(sid, eid) == before
    client.post(f"{base}/delete_assets", json={"kind": "take", "items": {sh["id"]: [1]}})
    assert store.get_episode(sid, eid)["shots"][0]["takes"]["selected"] is None


def test_deletion_rejects_active_job(client, monkeypatch):
    sid, eid, _ = project(client)
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [{"status": "running", "params": {"sid": sid, "eid": eid}}])
    assert client.delete(f"/api/s/{sid}").status_code == 409
    assert client.delete(f"/api/s/{sid}/e/{eid}").status_code == 409
    assert store.get_series(sid)


def test_model_validation_and_override_submission(client, monkeypatch):
    sid, eid, _ = project(client)
    submitted = []
    monkeypatch.setattr("studio.app._submit", lambda *a, **kw: submitted.append(kw) or {"id": "test"})
    url = f"/api/s/{sid}/e/{eid}/takes"
    assert client.post(url, json={"engine": "unknown"}).status_code == 400
    assert client.post(url, json={"engine": "wan", "model": "MiniMax-Hailuo-2.3"}).status_code == 400
    assert client.post(url, json={"takes": 9}).status_code == 400
    assert client.post(url, json={"engine": "minimax", "model": "MiniMax-Hailuo-2.3-Fast"}).status_code == 200
    assert submitted[-1]["engine_override"] == "minimax"
    assert submitted[-1]["model_override"] == "MiniMax-Hailuo-2.3-Fast"
    assert client.put(f"/api/s/{sid}/style", json={"default_engine": "unknown"}).status_code == 400


def test_minimax_routes_without_comfy(client, monkeypatch):
    sid, eid, sh = project(client)
    monkeypatch.setattr(jobs, "_gpu_prepare", lambda *a: pytest.fail("Cloud rendering must not require ComfyUI"))
    monkeypatch.setattr(jobs, "_first_frame_for", lambda *a: os.path.join(settings.DATA_ROOT, "first.png"))  # same drive as the data on Windows
    calls = []
    monkeypatch.setattr(providers, "minimax_generate", lambda *a: calls.append(a[-1]) or (os.path.join(settings.DATA_ROOT, "cloud.mp4"), 2, a[-1]))
    monkeypatch.setattr(jobs.media, "probe", lambda *a: {"duration": 6, "fps": 24})
    monkeypatch.setattr(jobs.media, "qc_video", lambda *a: [])
    job = jobs.Job("takes", "test", None, {})
    jobs.job_takes(job, sid, eid, force=True, takes=1, engine_override="minimax", model_override="MiniMax-Hailuo-2.3-Fast")
    assert calls == ["MiniMax-Hailuo-2.3-Fast"]
    item = store.get_episode(sid, eid)["shots"][0]["takes"]["items"][-1]
    assert item["model"] == "MiniMax-Hailuo-2.3-Fast"
    assert item["engine"] == "minimax"


def test_face_correction_adds_take_without_replacing_original(client, monkeypatch):
    from studio import face_correction
    sid, eid, sh = project(client)
    monkeypatch.setattr(jobs.comfy_mod.Comfy, "alive", lambda *a: False)
    monkeypatch.setattr(jobs.llm, "unload", lambda *a: None)
    restored = []
    monkeypatch.setattr(face_correction, "restore", lambda *a: restored.append(a))
    job = jobs.Job("face_correction", "test", None, {})
    jobs.job_face_correction(job, sid, eid, sh["id"], "take2.mp4", "keep")
    takes = store.get_episode(sid, eid)["shots"][0]["takes"]
    assert len(takes["items"]) == 5 and takes["selected"] == 2
    assert takes["items"][2]["file"] == "take2.mp4"
    assert takes["items"][-1]["source_take"] == "take2.mp4"
    assert takes["items"][-1]["face_correction"] == "keep"
    assert len(restored) == 1


def test_minimax_async_download(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MINIMAX_API_KEY", "test-secret")
    image = tmp_path / "first.png"
    image.write_bytes(b"image")
    calls = []
    responses = iter([{"task_id": "123"}, {"status": "Success", "file_id": "456"}, {"file": {"download_url": "https://cdn.example/video.mp4"}}])
    class Response:
        ok = True
        def json(self): return next(responses)
    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return Response()
    monkeypatch.setattr(providers.requests, "request", request)
    class Download:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def raise_for_status(self): pass
        def iter_content(self, *a): return iter([b"video"])
    monkeypatch.setattr(providers.requests, "get", lambda *a, **kw: Download())
    job = jobs.Job("takes", "test", None, {})
    path, _, model = providers.minimax_generate(job, settings.load(), str(image), "move", 9, str(tmp_path))
    assert open(path, "rb").read() == b"video"
    assert calls[0][2]["json"]["duration"] == 10
    assert calls[0][2]["json"]["first_frame_image"].startswith("data:image/png;base64,")
    assert calls[1][2]["params"] == {"task_id": "123"}
    assert calls[2][2]["params"] == {"file_id": "456"}
    assert model == "MiniMax-Hailuo-2.3"
    assert "test-secret" not in "".join(job.log)


@pytest.mark.parametrize("model", ["keep", "codeformer"])
def test_restorer_preserves_audio_and_rate(client, tmp_path, model):
    import shutil
    import subprocess
    import sys
    from studio import face_correction, media
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("requires ffmpeg and ffprobe")
    source = tmp_path / "original.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=blue:s=64x64:r=24:d=0.5", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=0.5", "-c:v", "libx264", "-c:a", "aac", str(source)], check=True)
    # A fake upstream runner produces silent video, as KEEP does. The adapter must restore audio.
    script = tmp_path / ("inference_keep.py" if model == "keep" else "inference_codeformer.py")
    script.write_text('''import sys, pathlib, subprocess
args = sys.argv
source = args[args.index("-i")+1]
out = pathlib.Path(args[args.index("-o")+1])
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", source, "-an", "-c:v", "copy", str(out/"restored.mp4")], check=True)
''')
    cfg = settings.load()
    cfg["face_correction"].update({f"{model}_dir": str(tmp_path), "python": sys.executable})
    destination = str(tmp_path / "corrected.mp4")
    face_correction.restore(jobs.Job("face", "test", None, {}), cfg, str(source), destination, model)
    before, after = media.probe("ffprobe", str(source)), media.probe("ffprobe", destination)
    assert after["has_audio"]
    assert before["fps"] == after["fps"] == 24
    assert abs(before["duration"] - after["duration"]) < 0.1


def test_invalid_individual_removal_returns_client_error(client):
    sid, eid, sh = project(client)
    for kind in ("frame", "take"):
        response = client.post(f"/api/s/{sid}/e/{eid}/shots/{sh['id']}/{kind}", json={"remove": 99})
        assert response.status_code == 400


def test_minimax_missing_key_never_submits(client, monkeypatch):
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    monkeypatch.setattr(providers.requests, "request", lambda *a, **kw: pytest.fail("Must not submit without credentials"))
    with pytest.raises(ValueError, match="MINIMAX_API_KEY"):
        providers.minimax_generate(jobs.Job("takes", "test", None, {}), settings.load(), "unused", "move", 6, settings.DATA_ROOT)


def test_minimax_failed_task_does_not_download(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MINIMAX_API_KEY", "test-secret")
    image = tmp_path / "first.png"
    image.write_bytes(b"image")
    responses = iter([{"task_id": "123"}, {"status": "Fail"}])
    class Response:
        ok = True
        def json(self): return next(responses)
    monkeypatch.setattr(providers.requests, "request", lambda *a, **kw: Response())
    monkeypatch.setattr(providers.requests, "get", lambda *a, **kw: pytest.fail("Must not download a failed task"))
    with pytest.raises(RuntimeError, match="generation failed"):
        providers.minimax_generate(jobs.Job("takes", "test", None, {}), settings.load(), str(image), "move", 6, str(tmp_path))


def mock_installed_render_models(monkeypatch, missing=()):
    from studio import comfy, llm
    s = settings.load()
    installed = {group[key] for group in (s['flux'], s['zimage'], s['wan'], s['qwen_edit'])
                 for key in group if isinstance(group[key], str) and group[key].endswith('.safetensors')}
    installed.difference_update(missing)
    monkeypatch.setattr(comfy.Comfy, 'alive', lambda self: True)
    monkeypatch.setattr(comfy.Comfy, 'options', lambda *args: list(installed))
    monkeypatch.setattr(llm, 'installed', lambda *args: [s['planner_model'], s['vision_model']])


def test_status_does_not_require_unused_flux(client, monkeypatch):
    settings.save({'style_defaults': {'default_engine': 'wan', 'default_frame_source': 'zimage'}})
    mock_installed_render_models(monkeypatch, missing=[settings.DEFAULTS['flux']['unet']])
    sid = client.post('/api/series', json={'name': 'Z-Image project'}).json()['id']
    assert client.get('/api/status').json()['missing'] == []
    client.put(f'/api/s/{sid}/style', json={'default_frame_source': 'flux_lora'})
    assert settings.DEFAULTS['flux']['unet'] in client.get('/api/status').json()['missing']


def test_status_checks_shot_overrides_and_selected_missing_models(client, monkeypatch):
    settings.save({'style_defaults': {'default_engine': 'wan', 'default_frame_source': 'zimage'}})
    sid, eid, sh = project(client)
    missing = [settings.DEFAULTS['flux']['unet'], settings.DEFAULTS['wan']['high_lightning']]
    mock_installed_render_models(monkeypatch, missing=missing)
    assert client.get('/api/status').json()['missing'] == [settings.DEFAULTS['wan']['high_lightning']]
    store.update_episode(sid, eid, lambda e: e['shots'][0].update(frame_source='flux_lora'))
    assert set(client.get('/api/status').json()['missing']) == set(missing)


def test_status_uses_klein_models_for_klein_character_lora(client):
    sid = client.post("/api/series", json={"name": "Klein project"}).json()["id"]
    character = client.post(f"/api/s/{sid}/characters", json={"name": "Maryam"}).json()
    client.put(
        f"/api/s/{sid}/characters/{character['id']}",
        json={
            "frame_source": "flux_lora",
            "image_lora": {"name": "maryam_movie_actor_v2.safetensors"},
        },
    )

    from studio.app import _required_model_options
    required = _required_model_options(settings.load())
    assert settings.DEFAULTS["flux2_klein"]["unet"] in required[("UNETLoader", "unet_name")]
    assert settings.DEFAULTS["flux2_klein"]["clip"] in required[("CLIPLoader", "clip_name")]
    assert "maryam_movie_actor_v2.safetensors" in required[("LoraLoaderModelOnly", "lora_name")]
    assert settings.DEFAULTS["flux"]["unet"] not in required.get(("UNETLoader", "unet_name"), set())
    assert ("DualCLIPLoader", "clip_name1") not in required


def test_local_h3_workflow_has_native_audio_and_end_frame(client):
    from studio import workflows
    s = settings.load()
    frames = workflows.minimax_h3_frames(4)
    assert (frames - 5) % 17 == 0 and frames >= 96
    wf = workflows.minimax_h3_i2v(s, 'A character waves and says hello', 'first.png', frames, 42, 'last.png')
    assert wf['6']['class_type'] == 'MiniMaxH3ImageToVideo'
    assert wf['6']['inputs']['last_frame'] == ['17', 0]
    assert wf['10']['inputs']['model'] == ['16', 0]
    assert wf['14']['inputs']['audio'] == ['13', 0]
    assert wf['13']['class_type'] == 'VAEDecodeAudio'
    assert not any('Cloud' in n['class_type'] for n in wf.values())
    providers.validate_model('minimax_local', 'MiniMax-H3')


def test_local_h3_job_does_not_call_paid_api(client, monkeypatch):
    sid, eid, sh = project(client)
    graphs = []
    class LocalComfy:
        def upload(self, *a): return 'first.png'
        def run(self, wf, **kw):
            graphs.append(wf)
            return {'videos': [{'filename': 'local.mp4'}], 'seconds': 1}
        def free(self): pass
    monkeypatch.setattr(jobs, '_ctx', lambda: (settings.load(), LocalComfy()))
    monkeypatch.setattr(jobs, '_gpu_prepare', lambda *a: None)
    monkeypatch.setattr(jobs, '_first_frame_for', lambda *a: os.path.join(settings.DATA_ROOT, 'first.png'))  # same drive as the data on Windows
    monkeypatch.setattr(jobs, '_save_outputs', lambda *a: [os.path.join(settings.DATA_ROOT, 'local.mp4')])
    monkeypatch.setattr(jobs.media, 'probe', lambda *a: {'duration': 107/24, 'fps': 24, 'has_audio': True})
    monkeypatch.setattr(jobs.media, 'qc_video', lambda *a: [])
    monkeypatch.setattr(providers, 'minimax_generate', lambda *a: pytest.fail('Local H3 must not use the paid API'))
    jobs.job_takes(jobs.Job('takes', 'test', None, {}), sid, eid, takes=1, force=True,
                   engine_override='minimax_local', model_override='MiniMax-H3')
    assert graphs[0]['6']['class_type'] == 'MiniMaxH3ImageToVideo'
    take = store.get_episode(sid, eid)['shots'][0]['takes']['items'][-1]
    assert take['engine'] == 'minimax_local' and take['model'] == 'MiniMax-H3'


def test_status_checks_local_h3_models(client, monkeypatch):
    settings.save({'style_defaults': {'default_engine': 'minimax_local', 'default_frame_source': 'zimage'}})
    from studio import comfy, llm
    from studio.app import _required_model_options
    s = settings.load()
    required = _required_model_options(s)
    installed = {name for names in required.values() for name in names}
    missing = s['minimax_local']['unet']
    installed.remove(missing)
    monkeypatch.setattr(comfy.Comfy, 'alive', lambda self: True)
    monkeypatch.setattr(comfy.Comfy, 'options', lambda *a: sorted(installed))
    monkeypatch.setattr(llm, 'installed', lambda *a: [s['planner_model'], s['vision_model']])
    assert client.get('/api/status').json()['missing'] == [missing]
    installed.add(missing)
    assert client.get('/api/status').json()['missing'] == []


def test_phone_photo_orientation_and_crop(client, tmp_path):
    import io
    from PIL import Image
    from studio import media
    image = Image.new('RGB', (120, 80), 'red')
    image.paste(Image.new('RGB', (60, 80), 'lime'), (60, 0))
    exif = image.getexif(); exif[274] = 6
    original = tmp_path / 'phone.jpg'; image.save(original, exif=exif)
    preview = client.post('/api/image_preview', files={'file': ('phone.jpg', original.read_bytes(), 'image/jpeg')})
    assert preview.status_code == 200 and preview.headers['cache-control'] == 'no-store'
    assert Image.open(io.BytesIO(preview.content)).size == (80, 120)
    output = tmp_path / 'crop.png'
    media.fit_image(str(original), str(output), 80, 60, {'x': 0, 'y': .5, 'w': 1, 'h': .5})
    pixel = Image.open(output).getpixel((40, 30))
    assert pixel[1] > 220 and pixel[0] < 40


def test_heic_preview_and_upload(client, tmp_path):
    import io,json
    from PIL import Image
    from pillow_heif import from_pillow
    photo = tmp_path / 'phone.heic'
    from_pillow(Image.new('RGB', (120, 80), 'blue')).save(photo)
    preview = client.post('/api/image_preview', files={'file': ('phone.heic', photo.read_bytes(), 'image/heic')})
    assert preview.status_code == 200
    assert Image.open(io.BytesIO(preview.content)).size == (120, 80)
    sid,eid,sh = project(client)
    response = client.post(f'/api/s/{sid}/e/{eid}/shots/{sh["id"]}/upload_frame',
                           files={'file': ('phone.heic', photo.read_bytes(), 'image/heic')},
                           data={'crop': json.dumps({'x': 0, 'y': 0, 'w': 1, 'h': 1})})
    assert response.status_code == 200
    candidate = response.json()['shots'][0]['frame']['candidates'][-1]
    assert Image.open(store.abs_media(candidate['file'])).getpixel((100,100))[2] > 220


def test_invalid_mobile_photo_and_crop_return_clear_errors(client, tmp_path):
    import io,json
    from PIL import Image
    assert client.post('/api/image_preview', files={'file': ('broken.jpg', b'bad', 'image/jpeg')}).status_code == 415
    sid,eid,sh=project(client)
    data=io.BytesIO();Image.new('RGB',(64,64)).save(data,format='PNG')
    response=client.post(f'/api/s/{sid}/e/{eid}/shots/{sh["id"]}/upload_frame',
                         files={'file': ('photo.png',data.getvalue(),'image/png')},
                         data={'crop':json.dumps({'x':0,'y':0,'w':-1,'h':1})})
    assert response.status_code==400
    assert len(store.get_episode(sid,eid)['shots'][0]['frame']['candidates'])==1


def test_app_manifest_and_worker(client):
    manifest=client.get('/static/manifest.webmanifest').json()
    assert manifest['display']=='standalone' and manifest['scope']=='/'
    assert {icon['sizes'] for icon in manifest['icons']}=={'192x192','512x512'}
    worker=client.get('/sw.js')
    assert worker.status_code==200
    assert worker.headers['service-worker-allowed']=='/'
    assert worker.headers['cache-control']=='no-cache'


def test_portrait_episode_upload_keeps_its_own_dimensions(client):
    import io
    from PIL import Image
    sid,eid,sh=project(client)
    def portrait(e):
        e['video']={'width':512,'height':910,'fps':30}
        e['image']={'width':512,'height':910}
    store.update_episode(sid,eid,portrait)
    before=settings.load()
    context=settings.for_episode(before,store.get_episode(sid,eid))
    assert context['minimax_local']['height'] > context['minimax_local']['width']
    assert context['wan']['height'] > context['wan']['width']
    assert context['wan']['width'] % 16 == 0 and context['wan']['height'] % 16 == 0
    assert before['wan']['width'] > before['wan']['height']      # landscape projects keep the default
    assert before['video']['width']==1024 and before['video']['height']==576
    response=client.get(f'/api/s/{sid}/e/{eid}').json()
    assert response['_settings']['video']=={'width':512,'height':910,'fps':30}
    photo=io.BytesIO();Image.new('RGB',(256,455),'blue').save(photo,format='PNG')
    response=client.post(f'/api/s/{sid}/e/{eid}/shots/{sh["id"]}/upload_frame',files={'file':('portrait.png',photo.getvalue(),'image/png')})
    assert response.status_code==200
    file=response.json()['shots'][0]['frame']['candidates'][-1]['file']
    assert Image.open(store.abs_media(file)).size==(512,910)


@pytest.mark.parametrize('model', ['minimax_identity', 'qwen_identity'])
def test_character_identity_correction_uses_uploaded_portrait(client, monkeypatch, tmp_path, model):
    from studio import app as app_module, face_correction
    sid, eid, sh = project(client)
    url = f'/api/s/{sid}/e/{eid}/shots/{sh["id"]}/face_correction'
    assert client.post(url, json={'model': model}).status_code == 400
    photo = tmp_path / 'hakon.png'
    photo.write_bytes(b'portrait')
    character = store.new_character('Hakon', refs=[store.rel(str(photo))])
    store.save_character(sid, character)
    store.update_episode(sid, eid, lambda e: e['shots'][0].update(characters=[{'id': character['id']}]))
    monkeypatch.setattr(app_module, '_submit', lambda *args, **kw: kw)
    response = client.post(url, json={'model': model, 'index': 2})
    assert response.status_code == 200
    assert response.json()['source_file'] == 'take2.mp4'
    calls = []
    method = 'qwen_correct_take' if model == 'qwen_identity' else 'match_identity'
    monkeypatch.setattr(face_correction, method, lambda *args: calls.append(args))
    monkeypatch.setattr(jobs.comfy_mod.Comfy, 'alive', lambda *args: False)
    monkeypatch.setattr(jobs.llm, 'unload', lambda *args: None)
    jobs.job_face_correction(jobs.Job('face', 'test', None, {}), **response.json())
    assert calls[0][-1]['refs'] == character['refs']
    takes = store.get_episode(sid, eid)['shots'][0]['takes']
    assert takes['selected'] == 2 and takes['items'][2]['file'] == 'take2.mp4'
    assert takes['items'][-1]['character_refs'] == character['refs']
    assert takes['items'][-1]['face_correction'] == model


def test_qwen_frame_correction_keeps_original_and_routes_identity(client, monkeypatch, tmp_path):
    from studio import app as app_module, face_correction
    sid, eid, sh = project(client)
    url = f'/api/s/{sid}/e/{eid}/shots/{sh["id"]}/frame_correction'
    assert client.post(url, json={'index': -1}).status_code == 400
    assert client.post(url, json={'index': 0}).status_code == 400
    photo = tmp_path / 'maryam.png'; photo.write_bytes(b'portrait')
    character = store.new_character('Maryam', refs=[store.rel(str(photo))])
    store.save_character(sid, character)
    store.update_episode(sid, eid, lambda e: e['shots'][0].update(characters=[{'id': character['id']}]))
    monkeypatch.setattr(app_module, '_submit', lambda *args, **kw: kw)
    params = client.post(url, json={'index': 0}).json()
    calls = []
    monkeypatch.setattr(face_correction, 'qwen_correct_image', lambda *args, **kw: calls.append(args))
    monkeypatch.setattr(jobs, '_gpu_prepare', lambda *args: None)
    jobs.job_frame_correction(jobs.Job('frame', 'test', None, {}), **params)
    frame = store.get_episode(sid, eid)['shots'][0]['frame']
    assert frame['selected'] == 0 and frame['candidates'][0]['file'] == 'first.png'
    assert frame['candidates'][-1]['source_frame'] == 'first.png'
    assert calls[0][-1]['refs'] == character['refs']


def test_qwen_graph_distinguishes_performance_and_identity():
    from studio import workflows
    graph = workflows.qwen_correct_face(settings.load(), 'performance.png', ['portrait.png'],
                                        {'name': 'Maryam'}, 512, 912, 224147)
    assert graph['50']['inputs']['image'] == 'performance.png'
    assert graph['51']['inputs']['image'] == 'portrait.png'
    assert graph['4']['inputs']['image1'] == ['50', 0]
    assert graph['4']['inputs']['image2'] == ['51', 0]
    assert 'Image 1 is the performance frame' in graph['4']['inputs']['prompt']


def test_uploaded_mask_is_not_rejected_by_cached_file_list():
    from studio.comfy import Comfy
    client = Comfy('unused')
    client._object_info = {'LoadImageMask': {'input': {'required': {
        'image': [['old.png']], 'channel': [['red', 'green', 'blue', 'alpha']]}}}}
    graph = {'1': {'class_type': 'LoadImageMask',
                   'inputs': {'image': 'newly_uploaded.png', 'channel': 'red'}}}
    assert client.validate(graph) == []
    graph['1']['inputs']['channel'] = 'invalid'
    assert len(client.validate(graph)) == 1


def test_qwen_take_edits_every_frame_and_copies_audio(client, monkeypatch, tmp_path):
    import shutil
    import subprocess
    from studio import face_correction, comfy, media
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('requires ffmpeg and ffprobe')
    source, destination = tmp_path / 'source.mp4', tmp_path / 'result.mp4'
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                    'testsrc2=s=64x96:r=30:d=0.5', '-f', 'lavfi', '-i',
                    'sine=frequency=440:duration=0.5', '-c:v', 'libx264', '-c:a', 'aac', str(source)], check=True)
    monkeypatch.setattr(face_correction, 'qwen_references', lambda *args: ['portrait.png'])
    frames = []
    def correct(job, cfg, src, dest, character, **kw):
        frames.append(src)
        assert kw['references'] == ['portrait.png']
        shutil.copyfile(src, dest)
    monkeypatch.setattr(face_correction, 'qwen_correct_image', correct)
    cfg = settings.load(); cfg.update(ffmpeg=shutil.which('ffmpeg'), ffprobe=shutil.which('ffprobe'))
    job = jobs.Job('face', 'test', None, {})
    face_correction.qwen_correct_take(job, cfg, str(source), str(destination), {'name': 'Maryam'})
    assert len(frames) == 15 and job.progress == [15, 15]
    info = media.probe('ffprobe', str(destination))
    assert (info['width'], info['height'], info['fps']) == (64, 96, 30)
    assert abs(info['duration'] - media.probe('ffprobe', str(source))['duration']) < .04
    def audio_hash(path):
        return subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                                       '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-'])
    assert audio_hash(source) == audio_hash(destination)


def test_reference_identity_edit_preserves_source_soundtrack(client, monkeypatch, tmp_path):
    import shutil
    import subprocess
    from studio import face_correction, comfy, media
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('requires ffmpeg and ffprobe')
    source, generated, destination = [tmp_path / name for name in ('source.mp4', 'generated.mp4', 'result.mp4')]
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                    'color=c=blue:s=64x96:r=30:d=0.5', '-f', 'lavfi', '-i',
                    'sine=frequency=440:duration=0.5', '-c:v', 'libx264', '-c:a', 'aac', str(source)], check=True)
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                    'color=c=red:s=64x96:r=24:d=2.5', '-c:v', 'libx264', str(generated)], check=True)
    portrait = tmp_path / 'portrait.png'; portrait.write_bytes(b'portrait')
    uploaded, graphs = [], []
    monkeypatch.setattr(comfy.Comfy, 'upload', lambda self, path, name: uploaded.append(path) or name)
    def run(self, graph, cancel):
        assert not cancel()
        graphs.append(graph)
        return {'videos': [{'filename': 'generated.mp4', 'type': 'output'}]}
    monkeypatch.setattr(comfy.Comfy, 'run', run)
    monkeypatch.setattr(comfy.Comfy, 'download', lambda self, item, dest: shutil.copyfile(generated, dest))
    cfg = settings.load(); cfg.update(ffmpeg=shutil.which('ffmpeg'), ffprobe=shutil.which('ffprobe'))
    face_correction.match_identity(jobs.Job('face', 'test', None, {}), cfg, str(source), str(destination),
                                   {'name': 'Hakon', 'refs': [store.rel(str(portrait))]})
    graph = graphs[0]
    assert str(portrait) in uploaded
    assert graph['6']['inputs']['ref_images.ref_image_0'] == ['5', 0]
    assert graph['6']['inputs']['ref_videos.ref_video_0'] == ['18', 0]
    assert graph['1']['inputs']['unet_name'] == cfg['face_correction']['identity_unet']
    assert graph['19']['inputs']['lora_name'] == cfg['face_correction']['identity_lora']
    before, after = media.probe('ffprobe', str(source)), media.probe('ffprobe', str(destination))
    assert after['width'] == 64 and after['height'] == 96 and after['fps'] == 30
    assert abs(before['duration'] - after['duration']) < .04
    def audio_hash(path):
        return subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                                       '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-'])
    assert audio_hash(source) == audio_hash(destination)


def test_shots_follow_a_replaced_character(client):
    """Delete 'Sam', rename another character to Sam: shots that said 'sam'/'Sam' must use the new
    one (its refs), not silently drop the character from the frame."""
    sid, eid, _ = project(client)
    base = f"/api/s/{sid}"
    old = client.post(f"{base}/characters", json={"name": "Sam"}).json()
    new = client.post(f"{base}/characters", json={"name": "Spider Man"}).json()
    assert (old["id"], new["id"]) == ("sam", "spider_man")

    def cast(e):
        sh = e["shots"][0]
        sh["characters"] = [{"id": "Sam", "position": "center"}, {"id": "sam", "position": "right"}]
        sh["dialogue"] = [{"speaker": "sam", "line": "I can help!"}, {"speaker": "Voice", "line": "Help!"}]
        e["scenes"] = [{"id": "S01", "characters": [{"id": "sam", "outfit": "default"}]}]
    store.update_episode(sid, eid, cast)

    assert client.delete(f"{base}/characters/sam").status_code == 200
    assert client.put(f"{base}/characters/spider_man", json={**new, "name": "Sam"}).status_code == 200

    e = store.get_episode(sid, eid)
    sh = e["shots"][0]
    assert sh["characters"] == [{"id": "spider_man", "position": "center"}]
    assert [d["speaker"] for d in sh["dialogue"]] == ["spider_man", "Voice"]
    assert e["scenes"][0]["characters"][0]["id"] == "spider_man"
    b = store.bible(sid)
    assert [c["id"] for c, _ in jobs.prompts.characters_in(sh, b)] == ["spider_man"]


def test_character_lookup_tolerates_case_and_names():
    chars = {"spider_man": {"id": "spider_man", "name": "Sam"}, "mia": {"id": "mia", "name": "Mia Lee"}}
    assert store.resolve_character_id(chars, "spider_man") == "spider_man"
    assert store.resolve_character_id(chars, "Spider_Man") == "spider_man"
    assert store.resolve_character_id(chars, "Sam") == "spider_man"
    assert store.resolve_character_id(chars, "mia_lee") == "mia"
    assert store.resolve_character_id(chars, "the_child") is None
    twins = {"a": {"id": "a", "name": "Sam"}, "b": {"id": "b", "name": "Sam"}}
    assert store.resolve_character_id(twins, "sam") is None      # ambiguous: don't guess


def test_wan_character_lora_pair_and_trigger():
    from studio import prompts, workflows
    b = {"style": {"look": "film"}, "locations": {}, "characters": {
        "sam": {"id": "sam", "name": "Sam", "appearance": "a boy", "outfits": {"default": "red suit"},
                "video_lora": {"name": "sam_s4m_wan22_high_noise.safetensors", "strength": 1.0, "trigger": "s4m"}}}}
    sh = {"characters": [{"id": "sam", "position": "center"}], "action": "waves"}
    assert prompts.motion_prompt(sh, b, "wan").startswith("film. s4m, Sam")
    assert "s4m" not in prompts.motion_prompt(sh, b, "ltx")
    s = settings.load()
    wf = workflows.wan_i2v(s, "p", "first.png", 81, 1, prompts.video_loras(sh, b))
    names = {n["inputs"]["lora_name"] for n in wf.values() if n["class_type"] == "LoraLoaderModelOnly"}
    assert {"sam_s4m_wan22_high_noise.safetensors", "sam_s4m_wan22_low_noise.safetensors"} <= names
    # each half of Wan gets its own file
    high_chain = [n for k, n in wf.items() if n["class_type"] == "LoraLoaderModelOnly" and 30 <= int(k) < 50]
    low_chain = [n for k, n in wf.items() if n["class_type"] == "LoraLoaderModelOnly" and int(k) >= 50]
    assert any("high_noise" in n["inputs"]["lora_name"] and "sam" in n["inputs"]["lora_name"] for n in high_chain)
    assert any("low_noise" in n["inputs"]["lora_name"] and "sam" in n["inputs"]["lora_name"] for n in low_chain)


def test_continuity_master_is_the_first_shot_with_characters():
    """An empty establishing shot opening a scene must not become the master the close-ups punch in on
    (the frame renderer only accepts a master with characters, so every punch-in failed)."""
    shot = lambda i, framing, chars: planner.new_shot(id=f"S01_SH0{i}", scene_id="S01", order=i, framing=framing,
                                                      characters=[{"id": c} for c in chars])
    shots = [shot(1, "wide", []), shot(2, "medium", ["hakon2"]), shot(3, "close-up", ["hakon2"]),
             shot(4, "wide", ["hakon2"]), shot(5, "insert", [])]
    planner.assign_continuity(shots)
    assert [s["start_mode"] for s in shots] == ["new", "new", "punch_in", "reuse", "new"]
    e = {"shots": shots}
    assert jobs._scene_master(e, shots[2])["id"] == "S01_SH02" and jobs._scene_master(e, shots[3])["id"] == "S01_SH02"


def test_continuity_master_falls_back_when_scene_opens_on_chained_shots():
    """A scene that starts with chained shots has no 'new' master; punch-ins must still find one
    (they used to get None and could never render a first frame)."""
    shot = lambda i, mode, chars: planner.new_shot(id=f"S02_SH0{i}", scene_id="S02", order=i, start_mode=mode,
                                                   characters=[{"id": c} for c in chars])
    shots = [shot(1, "chain", ["runar"]), shot(2, "chain", ["runar"]), shot(3, "punch_in", ["runar"])]
    e = {"shots": shots}
    assert jobs._scene_master(e, shots[2])["id"] == "S02_SH01"
    assert jobs._scene_master(e, shots[0]) is None
    shots[1]["start_mode"] = "new"
    assert jobs._scene_master(e, shots[2])["id"] == "S02_SH02"


def test_outfit_reference_wins_over_main_photo(client):
    sid, eid, sh = project(client)
    cid = client.post(f"/api/s/{sid}/characters", json={"name": "Hakon"}).json()["id"]
    folder = os.path.join(store.char_dir(sid, cid), "refs"); os.makedirs(folder, exist_ok=True)
    for name in ("main.png", "suit.png"):
        open(os.path.join(folder, name), "wb").write(b"x")
    main, suit = (store.rel(os.path.join(folder, n)) for n in ("main.png", "suit.png"))
    body = {"refs": [main], "outfits": {"suit": "charcoal suit", "street": "old jacket"}, "default_outfit": "street",
            "outfit_refs": {"suit": suit, "street": "missing/file.png"}}
    store.save_character(sid, {**store.get_character(sid, cid), **body}, bump=False)
    b = store.bible(sid)
    def refs_for(outfit):
        shot = {**sh, "characters": [{"id": cid, "position": "center", "outfit": outfit}]}
        return [rel for _, rel in jobs._character_refs(shot, b)]
    assert refs_for("suit") == [suit]
    assert refs_for("street") == [main]       # outfit ref missing on disk -> main photo
    assert refs_for("") == [main]             # default outfit has no usable ref


def test_lipsync_layout_times_lines_with_pauses_and_hold():
    from studio import lipsync_engine
    ep = {"dialogue_takes": {"a": {"text": "Hello there.", "duration": 1.0}, "b": {"text": "Hi.", "duration": 0.5}},
          "shots": [{"id": "S01_SH01", "order": 0, "duration_s": 2.0, "action_seconds": 1.5,
                     "dialogue": [{"speaker": "x", "line": "Hello there.", "pause": 1.2}, {"speaker": "y", "line": "Hi.", "pause": 0.4}]},
                    {"id": "S01_SH02", "order": 1, "duration_s": 6.0, "dialogue": []},
                    {"id": "S01_SH03", "order": 2, "duration_s": 3.0, "dialogue": [{"speaker": "x", "line": "Not voiced"}]}]}
    rows = lipsync_engine.layout(ep, 10.5)
    assert rows[0]["lines"] == [["x", "Hello there.", 1.2, 1.0], ["y", "Hi.", 2.6, 0.5]]
    assert rows[0]["len"] == 4.6                      # 1.2 + 1.0 + 0.4 + 0.5 + hold 1.5
    assert rows[1] == {"id": "S01_SH02", "start": 4.6, "len": 6.0, "lines": []}
    assert rows[2]["lines"] == [] and rows[2]["len"] == 3.0
    assert lipsync_engine.layout({**ep, "shots": [{**ep["shots"][1], "duration_s": 30}]}, 10.5)[0]["len"] == 10.5
    assert lipsync_engine.frames_for(4.6, 24) == 113 and (lipsync_engine.frames_for(4.6, 24) - 1) % 8 == 0


def test_lipsync_workflow_uses_project_shape_and_keeps_prompt():
    from studio import lipsync_engine
    s = settings.load()
    s = {**s, "video": {"width": 1280, "height": 544, "fps": 24}}
    w, h = lipsync_engine.size(s)
    assert w % 64 == 0 and h % 64 == 0 and w > h
    wf = lipsync_engine.workflow(s, "first.png", "voice.wav", "PROMPT", 4.0, 7, "studio/x")
    assert wf["269"]["inputs"]["image"] == "first.png" and wf["276"]["inputs"]["audio"] == "voice.wav"
    assert wf["340:319"]["inputs"]["value"] == "PROMPT" and wf["340:306"]["inputs"]["text"] == ["340:319", 0]
    assert "340:346" not in wf and wf["340:323"]["inputs"]["value"] == 24 and wf["340:331"]["inputs"]["value"] == 4.0
    assert (wf["340:330"]["inputs"]["value"], wf["340:324"]["inputs"]["value"]) == (w, h)
    portrait = lipsync_engine.size({**s, "video": {"width": 576, "height": 1024, "fps": 25},
                                    "ltx_lipsync": {**s["ltx_lipsync"], "portrait_square": False}})
    assert portrait[1] > portrait[0]


def test_lipsync_prompt_names_speakers_and_silent_listeners():
    from studio import lipsync_engine
    b = {"characters": {"ann": {"id": "ann", "name": "Ann Lee"}, "bo": {"id": "bo", "name": "Bo"}}}
    shot = {"framing": "medium", "camera": "static", "action": "They talk.",
            "characters": [{"id": "ann"}, {"id": "bo"}], "dialogue": [{"speaker": "ann", "line": "Hello."}]}
    text = lipsync_engine.prompt(shot, b)
    assert 'Ann speaks' in text and '"Hello."' in text and "Bo does not speak" in text and "Only Ann and Bo are" in text


def test_lipsync_engine_is_listed_and_pipeline_endpoints_queue_jobs(client, monkeypatch):
    from studio import app as app_module
    models = {m["engine"]: m for m in client.get("/api/models").json()}
    assert models["ltx_lipsync"]["available"] is True
    sid, eid, _ = project(client)
    queued = []
    monkeypatch.setattr(app_module, "_submit", lambda kind, title, fn, **params: queued.append((kind, fn.__name__, params)) or {"id": "j"})
    # ElevenLabs voicing refuses before queueing anything it cannot finish: not connected, or a speaker without a voice
    monkeypatch.setattr(app_module.elevenlabs, "status", lambda: {"ready": False})
    refused = client.post(f"/api/s/{sid}/e/{eid}/dialogue_elevenlabs", json={})
    assert refused.status_code == 400 and "Connect ElevenLabs" in refused.json()["detail"]
    monkeypatch.setattr(app_module.elevenlabs, "status", lambda: {"ready": True})
    sam = store.save_character(sid, store.new_character("Sam"), bump=False)
    store.update_episode(sid, eid, lambda e: e["shots"][0].update(dialogue=[{"speaker": "sam", "line": "Hi."}]))
    missing = client.post(f"/api/s/{sid}/e/{eid}/dialogue_elevenlabs", json={})
    assert missing.status_code == 400 and "Assign an ElevenLabs voice to: sam" in missing.json()["detail"]
    sam["voice"] = {**(sam.get("voice") or {}), "elevenlabs_voice_id": "v1"}
    store.save_character(sid, sam, bump=False)
    assert not queued
    for path in ("dialogue_elevenlabs", "sfx"):
        assert client.post(f"/api/s/{sid}/e/{eid}/{path}", json={}).status_code == 200
    assert [q[1] for q in queued] == ["job_dialogue_elevenlabs", "job_sfx"]


def test_body_parts_only_shots_do_not_describe_the_face():
    from studio import prompts
    assert prompts.body_parts_only("Only the shoes and lower legs are in frame.")
    assert prompts.body_parts_only("Only his hands are visible, typing.")
    assert prompts.body_parts_only("Close on his fist, no face.")
    assert not prompts.body_parts_only("Only Hirad is in frame, smiling.")
    assert not prompts.body_parts_only("Hirad waves his hands at the camera.")
    b = {"style": {}, "locations": {}, "characters": {"h": {"id": "h", "name": "Hirad", "appearance": "brown eyes",
                                                            "outfits": {"default": "navy hoodie"}}}}
    shot = {"framing": "close-up", "action": "Only the shoes are in frame.", "characters": [{"id": "h"}]}
    p = prompts.image_prompt(shot, b)
    assert "brown eyes" not in p and "Hirad" not in p and "no face" in p
    assert "brown eyes" in prompts.image_prompt({**shot, "framing": "wide"}, b)


def test_flux2_klein_character_lora_routes_to_compatible_graph():
    from studio import prompts, workflows

    lora = {"name": "maryam_movie_actor_v1.safetensors", "strength": 0.9,
            "model_family": "flux2_klein"}
    bible = {"characters": {"maryam": {"id": "maryam", "image_lora": lora}}}
    shot = {"characters": [{"id": "maryam"}]}
    assert prompts.image_loras(shot, bible, 0.75) == [lora]

    graph = workflows.flux2_klein_image(
        settings.DEFAULTS, "mrvxwoman portrait", 123, 1024, 1024, loras=[lora])
    assert graph["1"]["inputs"]["unet_name"] == "flux-2-klein-base-4b.safetensors"
    assert graph["2"]["inputs"] == {
        "clip_name": "qwen_3_4b.safetensors", "type": "flux2", "device": "default"
    }
    assert graph["30"]["class_type"] == "LoraLoaderModelOnly"
    assert graph["30"]["inputs"]["lora_name"] == lora["name"]
    assert graph["11"]["class_type"] == "SamplerCustomAdvanced"

    edit_graph = workflows.flux2_klein_image(
        settings.DEFAULTS, "mrvxwoman portrait", 123, 1024, 1024,
        loras=[lora], init_image="frame.png", denoise=0.3)
    assert edit_graph["42"]["class_type"] == "VAEEncode"
    assert edit_graph["8"]["inputs"]["denoise"] == 0.3


def test_registered_image_lora_selects_its_trigger_and_base_family(client):
    sid = client.post("/api/series", json={"name": "Other project"}).json()["id"]
    character = client.post(f"/api/s/{sid}/characters", json={"name": "Maryam"}).json()
    saved = client.put(
        f"/api/s/{sid}/characters/{character['id']}",
        json={
            "image_lora": {
                "name": "maryam_movie_actor_v2.safetensors",
                "strength": 0.85,
                "model_family": "flux1",
            },
            "trigger": "wrong_manual_token",
        },
    ).json()
    assert saved["trigger"] == "mrvxwoman"
    assert saved["image_lora"] == {
        "name": "maryam_movie_actor_v2.safetensors",
        "strength": 0.85,
        "model_family": "flux2_klein",
    }


def test_image_lora_trigger_is_inserted_even_for_prompt_overrides_and_inserts():
    from studio import prompts
    character = {
        "id": "maryam", "name": "Maryam", "trigger": "mrvxwoman",
        "image_lora": {"name": "maryam_movie_actor_v1.safetensors"},
        "appearance": "dark wavy hair", "outfits": {"default": "dark dress"},
    }
    bible = {"style": {}, "locations": {}, "characters": {"maryam": character}}
    override = {"characters": [{"id": "maryam"}], "image_prompt_override": "A medium shot in a garden."}
    assert prompts.image_prompt(override, bible).startswith("mrvxwoman, ")
    insert = {
        "characters": [{"id": "maryam"}], "framing": "close-up",
        "action": "Only her hands are visible, holding a cup.",
    }
    prompt = prompts.image_prompt(insert, bible)
    assert "mrvxwoman" in prompt and "no face" in prompt
