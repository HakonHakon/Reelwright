"""The Assistant watches an attached video: keyframes per shot + local transcript, read by the chosen model."""
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from studio import assistant, cloud, planner, settings, video_brief
from studio.app import app


def test_every_shot_gets_a_frame_and_long_shots_get_more():
    ranges = video_brief._shot_ranges([5.2, 13.7, 13.75, 19.6], 29.0)
    assert ranges == [(0.0, 5.2), (5.2, 13.75), (13.75, 19.6), (19.6, 29.0)]   # a flash frame folds into its shot
    times = video_brief.sample_times(ranges, max_frames=10)
    assert {shot for _t, shot in times} == {0, 1, 2, 3}
    assert len(times) <= 10 and [t for t, _s in times] == sorted(t for t, _s in times)
    assert sum(1 for _t, shot in times if shot == 3) > 1                       # 9.4 s shot: sampled again


def test_more_shots_than_frames_still_covers_the_whole_video():
    ranges = [(i * 1.0, i * 1.0 + 1) for i in range(60)]
    times = video_brief.sample_times(ranges, max_frames=12)
    assert len(times) == 12 and times[0][1] == 0 and times[-1][1] >= 50


ANALYSIS = {
    "summary": "Two men face a closed door.", "kind": "dialogue scene", "tone": "somber", "visual_style": "grey",
    "audio": "two voices", "overlays": "white subtitles, @handle watermark",
    "characters": [{"name": "Bearded Man", "appearance": "full beard, grey hoodie", "role": "asks"}],
    "locations": [{"name": "Concrete Room", "description": "bare concrete, one wooden door"}],
    "shots": [{"start": 5.2, "end": 13.7, "framing": "over-the-shoulder close-up", "camera": "Static.",
               "characters": ["Bearded Man"], "location": "Concrete Room", "action": "He looks up.",
               "dialogue": "Bearded Man: You mean I could see them again?"},
              {"start": 0, "end": 5.2, "framing": "wide two-shot", "camera": "slow push-in", "characters": [],
               "location": "Concrete Room", "action": "Both face the door.", "dialogue": ""},
              {"start": 9, "end": 3, "framing": "x", "camera": "", "characters": [], "location": "", "action": "bad",
               "dialogue": ""}],
}


def test_breakdown_text_is_a_shot_plan_the_planner_reads():
    a = video_brief.clean(ANALYSIS, 29.0)
    assert [s["start"] for s in a["shots"]] == [0.0, 5.2]                    # sorted, impossible range dropped
    text = video_brief.as_text(a, 29.0, {"width": 720, "height": 1280})
    assert "9:16 vertical" in text and "leave out of the remake" in text
    assert "1. 00:00.0–00:05.2 — wide two-shot, slow push-in" in text
    assert "Static" not in text                                               # static cameras are not repeated
    assert planner.brief_budget("A short film.\n" + text) == {"seconds": 29.0, "shots": 2}   # the stated length wins


def test_chat_passes_the_breakdown_and_returns_the_video_plan(monkeypatch):
    client = TestClient(app, client=("127.0.0.1", 43210))
    captured = {}

    def fake_chat(s, role, system, user, schema, **kwargs):
        captured.update(system=system, user=user, schema=schema)
        return {"in_scope": True, "reply": "I watched it: two men at a door.", "story_draft": "Two men...",
                "project_name": "Door", "episode_title": "One", "ready_to_build": True, "video_plan": "recreate",
                "characters": ["Bearded Man"], "attachment_roles": [{"name": "door.mp4", "role": "other"}]}
    monkeypatch.setattr("studio.app.llm.chat", fake_chat)
    response = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "content": "Remake this"}],
        "attachments": [{"name": "door.mp4", "kind": "video", "size": 4_000_000}],
        "videos": [{"name": "door.mp4", "text": "1. 00:00.0–00:05.2 — wide: Both face the door."}],
    })
    assert response.status_code == 200, response.text
    assert "VIDEO BREAKDOWN of door.mp4" in captured["user"] and "Both face the door" in captured["user"]
    assert "VIDEO BREAKDOWN" in captured["system"] and "video_plan" in captured["schema"]["required"]
    assert response.json()["video_plan"] == "recreate"
    assert assistant.enforce({**fake_chat(0, 0, 0, 0, 0), "video_plan": "launch"})["video_plan"] == ""
    bad = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "x"}],
                                                   "videos": [{"name": "a", "text": "b"}] * 4})
    assert bad.status_code == 400


def test_codex_receives_the_images(monkeypatch, tmp_path):
    from PIL import Image
    img = tmp_path / "f.jpg"
    Image.new("RGB", (40, 30), (200, 10, 10)).save(img)
    seen = {}

    def fake_run(cmd, input=None, **kwargs):
        seen["cmd"], seen["prompt"] = cmd, input
        out = cmd[cmd.index("-o") + 1]
        with open(out, "w") as f:
            f.write('{"ok": true}')
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(cloud.os.path, "isfile", lambda p: True)
    c = {"name": "Codex", "type": "codex"}
    assert cloud._codex_chat({}, c, "m", "sys", "user", {"type": "object", "properties": {}}, [str(img)]) == {"ok": True}
    cmd = seen["cmd"]
    assert cmd[1:3] == ["exec", "--image"] and cmd[3].endswith("image_01.png") and cmd[-1] == "-"
    assert "attached images" in seen["prompt"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_watch_endpoint_samples_frames_and_transcript(monkeypatch, tmp_path):
    clip = tmp_path / "two_shots.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=320x568:d=2:r=24",
                    "-f", "lavfi", "-i", "color=blue:s=320x568:d=3:r=24", "-f", "lavfi", "-i", "sine=d=5",
                    "-filter_complex", "[0][1]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2", "-shortest",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    s = settings.load()
    s["ffmpeg"], s["ffprobe"] = shutil.which("ffmpeg"), shutil.which("ffprobe")
    monkeypatch.setattr("studio.app._s", lambda: s)
    monkeypatch.setattr(video_brief, "transcribe",
                        lambda s, ff, v, d: ([{"start": 0.5, "end": 1.5, "text": "Hello there."}], ""))
    seen = {}

    def fake_chat(s, role, system, user, schema, images=None, **kwargs):
        seen.update(user=user, images=list(images or []), role=role)
        return {**ANALYSIS, "shots": [{**ANALYSIS["shots"][1], "end": 2.0}]}
    monkeypatch.setattr(video_brief.llm, "chat", fake_chat)
    monkeypatch.setattr(video_brief, "_model", lambda s, ref: (s, "planner", "openai"))
    client = TestClient(app, client=("127.0.0.1", 43210))
    with open(clip, "rb") as f:
        response = client.post("/api/assistant/watch", files={"video": ("two_shots.mp4", f, "video/mp4")},
                               data={"note": "remake it"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert "2 shot(s) detected" in seen["user"] and "00:00.5–00:01.5 Hello there." in seen["user"]
    assert len(seen["images"]) == len(body["frames"]) >= 2
    assert body["frames"][0]["thumb"].startswith("data:image/jpeg;base64,")
    assert body["name"] == "two_shots.mp4" and "1. 00:00.0–00:02.0" in body["text"]


def test_a_draft_that_already_lists_the_shots_is_not_counted_twice():
    draft = "A 29-second scene.\n1. 00:00.0–00:05.2 — wide: door.\n2. 00:05.2–00:13.7 — close-up: question."
    assert len(planner.listed_shots(draft)) == 2
    assert planner.brief_budget(draft + "\n\n" + draft.replace("1. ", "- ").replace("2. ", "- "))["shots"] == 2
