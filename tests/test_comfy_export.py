"""ComfyUI export: every run is logged with its exact inputs, and the export rebuilds a runnable graph from it."""
import io
import json
import os
import zipfile

from studio import comfy, comfy_export, provenance, store


class _Resp:
    status_code = 200

    def __init__(self, value=None, content=b""):
        self.value, self.content = value, content

    def json(self):
        return self.value

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_comfy(monkeypatch, tmp_path, output_bytes):
    client = comfy.Comfy("127.0.0.1:8188")
    history = {"pid1": {"status": {"completed": True},
                        "outputs": {"9": {"images": [{"filename": "studio_00001_.png", "subfolder": "", "type": "output"}]}}}}

    def post(url, *a, **kw):
        if url.endswith("/upload/image"):
            return _Resp({"name": kw["files"]["image"][0], "subfolder": ""})
        return _Resp({"prompt_id": "pid1"})

    def get(url, *a, **kw):
        if url.endswith("/view"):
            return _Resp(content=output_bytes)
        return _Resp(history)

    monkeypatch.setattr(client, "validate", lambda wf: [])
    monkeypatch.setattr(comfy.requests, "post", post)
    monkeypatch.setattr(comfy.requests, "get", get)
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    monkeypatch.setattr(comfy.Comfy, "alive", lambda self: False)
    return client


def test_run_is_logged_and_exported_exactly(monkeypatch, tmp_path):
    series = store.create_series("Export test")
    ep = store.create_episode(series["id"], "Pilot")
    sid, eid = series["id"], ep["id"]

    ref = tmp_path / "ref.png"
    ref.write_bytes(b"reference-bytes-v1")
    client = _fake_comfy(monkeypatch, tmp_path, b"generated-frame")
    name = client.upload(str(ref), "studio_shared_name.png")
    ref.write_bytes(b"something else later")        # the studio overwrites the same upload name later
    graph = {"1": {"class_type": "LoadImage", "inputs": {"image": name}},
             "9": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "studio/x"}},
             "3": {"class_type": "KSampler", "inputs": {"seed": 42, "steps": 4}}}
    res = client.run(graph)
    assert client.run_log == ["pid1"]
    frame = os.path.join(store.ep_dir(sid, eid), "frames", "S01_SH01", "c001.png")
    client.download(res["images"][0], frame)

    def add(e):
        e["shots"].append({"id": "S01_SH01", "order": 1, "frame": {"candidates": [
            {"file": store.rel(frame), "source": "zimage", "seed": 42}], "selected": 0},
            "takes": {"items": [], "selected": None}})
    store.update_episode(sid, eid, add)

    out = tmp_path / "export.zip"
    result = comfy_export.export_episode(sid, eid, ui=False, dest=str(out), log=lambda m: None)
    assert result["counts"] == {"exact": 1}
    z = zipfile.ZipFile(out)
    root = f"{eid}_comfyui"
    manifest = json.loads(z.read(f"{root}/manifest.json"))
    step = manifest["items"][0]["steps"][0]
    assert step["source"] == "recorded" and step["prompt_id"] == "pid1" and step["seeds"] == [42]
    sent = json.loads(z.read(f"{root}/{step['api']}"))
    renamed = sent["1"]["inputs"]["image"]
    assert renamed.startswith("rw_") and renamed.endswith(".png")
    # The bytes ComfyUI got at render time, not what the studio file holds now.
    assert z.read(f"{root}/comfyui/input/{renamed}") == b"reference-bytes-v1"
    assert sent["9"]["inputs"]["filename_prefix"] == "reelwright_export/S01_SH01/frame_c001"
    assert z.read(f"{root}/shots/S01_SH01/frame_c001/result.png") == b"generated-frame"


def test_png_prompt_reads_comfy_metadata(tmp_path):
    from PIL import Image, PngImagePlugin
    info = PngImagePlugin.PngInfo()
    info.add_text("prompt", json.dumps({"1": {"class_type": "X", "inputs": {"seed": 5}}}))
    p = tmp_path / "a.png"
    Image.new("RGB", (4, 4)).save(p, pnginfo=info)
    assert comfy_export.png_prompt(str(p))["1"]["inputs"]["seed"] == 5
    assert comfy_export.png_prompt(str(tmp_path / "missing.png")) is None


def test_file_inputs_skip_models_and_prompts():
    g = {"1": {"class_type": "LoadImage", "inputs": {"image": "a b.png"}},
         "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "m.safetensors"}},
         "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "a photo.\nof a cat.png"}},
         "4": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x.png"}}}
    assert comfy_export.file_inputs(g) == [("1", "image", "a b.png")]
    assert comfy_export.model_files(g) == [("UNETLoader", "unet_name", "m.safetensors")]


def test_hosted_and_uploaded_items_say_why_there_is_no_graph():
    why, _ = comfy_export._item_notes("take", {"engine": "higgsfield_claude"}, {})
    assert "Higgsfield" in why
    why, _ = comfy_export._item_notes("frame", {"source": "upload"}, {})
    assert "uploaded" in why
    why, notes = comfy_export._item_notes("take", {"engine": "infinitetalk"}, {})
    assert why is None and any("muxed" in n for n in notes)
