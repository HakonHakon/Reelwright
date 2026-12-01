"""Two people in a lip-sync shot: only the speaker's mouth follows the voice.

InfiniteTalk's single-speaker mode drives every face in frame with the one audio track, so a listener mouthed the
speaker's lines. Shots with two or more visible faces now run in two-speaker mode: one audio stream per face region
(the listener's stream is silence) and a mask per region from the faces in the first frame."""
import copy

import cv2
import numpy as np
import pytest

from studio import detect, lipsync_engine, settings, workflows


def _shot(characters, dialogue, subjects=None):
    shot = {"id": "SH1", "characters": [{"id": cid, "position": pos} for cid, pos in characters],
            "dialogue": [{"speaker": who, "line": line, **extra} for who, line, extra in dialogue]}
    if subjects:
        shot["first_frame"] = {"subjects": [{"id": cid, "visibility": v} for cid, v in subjects]}
    return shot


def _row(lines):
    return {"id": "SH1", "start": 0.0, "len": 4.0, "lines": [[who, line, at, dur] for who, line, at, dur in lines]}


# ── talk_plan ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_one_face_keeps_single_speaker_mode():
    shot = _shot([("woman", "left")], [("woman", "I'm sorry.", {})])
    assert lipsync_engine.talk_plan(shot, _row([("woman", "I'm sorry.", 0.3, 1.0)])) is None


def test_listener_gets_a_silent_stream():
    # Five More Minutes S01_SH03: she whispers, he listens. Before the fix this rendered in single-speaker mode.
    shot = _shot([("woman", "left"), ("man", "right")], [("woman", "I'm sorry.", {})])
    plan = lipsync_engine.talk_plan(shot, _row([("woman", "I'm sorry.", 0.3, 1.0)]))
    assert plan == {"slots": [["woman"], ["man"]], "voices": ["woman", None]}


def test_two_speakers_each_get_their_own_stream_in_order_of_first_line():
    shot = _shot([("a", "left"), ("b", "right")], [("b", "Hi.", {}), ("a", "Hello.", {})])
    plan = lipsync_engine.talk_plan(shot, _row([("b", "Hi.", 0.3, 0.5), ("a", "Hello.", 1.1, 0.8)]))
    assert plan == {"slots": [["b"], ["a"]], "voices": ["b", "a"]}


def test_all_listeners_share_the_silent_region():
    shot = _shot([("dad", "center"), ("wife", "left"), ("son", "right")], [("dad", "Dinner.", {})])
    plan = lipsync_engine.talk_plan(shot, _row([("dad", "Dinner.", 0.3, 0.7)]))
    assert plan == {"slots": [["dad"], ["wife", "son"]], "voices": ["dad", None]}


def test_off_screen_and_voice_over_speakers_do_not_count():
    shot = _shot([("kid", "center"), ("mom", "left")], [("narrator", "Years ago.", {}), ("kid", "Mom?", {"voiceover": True})])
    row = _row([("narrator", "Years ago.", 0.3, 1.0), ("kid", "Mom?", 1.6, 0.5)])
    assert lipsync_engine.talk_plan(shot, row) is None


def test_a_face_the_frame_does_not_show_is_not_a_region():
    shot = _shot([("man", "left"), ("woman", "right")], [("woman", "Go.", {})],
                 subjects=[("man", "back_of_head"), ("woman", "upper_body")])
    assert lipsync_engine.talk_plan(shot, _row([("woman", "Go.", 0.3, 0.4)])) is None


def test_third_voice_is_dropped_the_two_who_talk_most_keep_streams():
    shot = _shot([("a", "left"), ("b", "center"), ("c", "right")],
                 [("a", "1", {}), ("b", "2", {}), ("c", "3", {})])
    row = _row([("a", "1", 0.3, 0.4), ("b", "2", 1.0, 2.0), ("c", "3", 3.3, 1.0)])
    assert lipsync_engine.talk_plan(shot, row) == {"slots": [["b"], ["c"]], "voices": ["b", "c"]}


# ── masks ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _frame(tmp_path, w=832, h=480):
    path = str(tmp_path / "first.png")
    cv2.imwrite(path, np.zeros((h, w, 3), np.uint8))
    return path


def _face(x, y, w, h):
    return np.array([x, y, w, h] + [0] * 10 + [0.9], np.float32)


def test_masks_follow_the_faces_and_never_overlap(tmp_path, monkeypatch):
    # Faces off centre: both people stand in the right two thirds, so a left/right half split puts the woman's
    # mouth in the man's region.
    monkeypatch.setattr(detect, "faces", lambda img: [_face(600, 100, 80, 100), _face(380, 120, 80, 100)])
    chars = [{"id": "woman", "position": "left"}, {"id": "man", "position": "right"}]
    paths, how = lipsync_engine.speaker_masks(_frame(tmp_path), chars, [["woman"], ["man"]], str(tmp_path / "m"))
    assert how == "position"
    m1, m2 = (cv2.imread(p, cv2.IMREAD_GRAYSCALE) > 0 for p in paths)
    assert m1[170, 420] and not m2[170, 420]          # her mouth (left face) is hers
    assert m2[150, 640] and not m1[150, 640]          # his mouth (right face) is his
    assert not (m1 & m2).any()
    assert not m1[:, :250].any() and not m2[:, :250].any()   # empty wall on the left belongs to nobody


def test_listeners_union_into_one_mask(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "faces", lambda img: [_face(100, 100, 70, 90), _face(380, 100, 70, 90),
                                                      _face(660, 100, 70, 90)])
    chars = [{"id": "dad", "position": "center"}, {"id": "wife", "position": "left"}, {"id": "son", "position": "right"}]
    paths, _ = lipsync_engine.speaker_masks(_frame(tmp_path), chars, [["dad"], ["wife", "son"]], str(tmp_path / "m"))
    m1, m2 = (cv2.imread(p, cv2.IMREAD_GRAYSCALE) > 0 for p in paths)
    assert m1[145, 415] and not m2[145, 415]
    assert m2[145, 135] and m2[145, 695]


def test_identity_beats_planned_position(tmp_path, monkeypatch):
    # The frame put her on the right although the plan said left: the reference photos decide.
    monkeypatch.setattr(detect, "faces", lambda img: [_face(100, 100, 80, 100), _face(600, 100, 80, 100)])
    monkeypatch.setattr(detect, "embedding", lambda img, f: "her" if f[0] > 300 else "him")
    monkeypatch.setattr(detect, "reference_embedding", lambda p: p.rsplit("/", 1)[-1])
    monkeypatch.setattr(detect, "similarity", lambda a, b: 0.7 if a == b else 0.1)
    refs = {"woman": [str(tmp_path / "her")], "man": [str(tmp_path / "him")]}
    for name in ("her", "him"):
        (tmp_path / name).write_text("x")
    chars = [{"id": "woman", "position": "left"}, {"id": "man", "position": "right"}]
    paths, how = lipsync_engine.speaker_masks(_frame(tmp_path), chars, [["woman"], ["man"]], str(tmp_path / "m"),
                                              refs=refs)
    assert how == "identity"
    m1 = cv2.imread(paths[0], cv2.IMREAD_GRAYSCALE) > 0
    assert m1[150, 640] and not m1[150, 140]


def test_without_faces_the_frame_splits_into_strips_by_position(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "faces", lambda img: [])
    chars = [{"id": "man", "position": "right"}, {"id": "woman", "position": "left"}]
    paths, how = lipsync_engine.speaker_masks(_frame(tmp_path), chars, [["man"], ["woman"]], str(tmp_path / "m"))
    assert how == "strips"
    m1 = cv2.imread(paths[0], cv2.IMREAD_GRAYSCALE) > 0
    assert m1[:, 500:].all() and not m1[:, :400].any()


def test_masks_are_cropped_like_the_start_image(tmp_path, monkeypatch):
    # A 16:9 frame into a 832x480 (~1.73) take: the node centre-crops the picture, so the mask must match.
    monkeypatch.setattr(detect, "faces", lambda img: [])
    chars = [{"id": "a", "position": "left"}, {"id": "b", "position": "right"}]
    paths, _ = lipsync_engine.speaker_masks(_frame(tmp_path, 1920, 1080), chars, [["a"], ["b"]], str(tmp_path / "m"),
                                            size=(832, 480))
    m1 = cv2.imread(paths[0], cv2.IMREAD_GRAYSCALE)
    assert m1.shape == (480, 832)
    assert (m1[:, :410] > 0).all() and not (m1[:, 422:] > 0).any()


# ── workflow ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_two_speaker_workflow_wires_both_streams_and_masks():
    s = copy.deepcopy(settings.DEFAULTS)
    wf = workflows.infinitetalk(s, "first.png", "a.wav", "prompt", 88, 1, audio2="b.wav", masks=("m1.png", "m2.png"))
    talk = [n["inputs"] for n in wf.values() if n["class_type"] == "WanInfiniteTalkToVideo"]
    assert len(talk) == 2
    for node in talk:
        assert node["mode"] == "two_speakers"
        assert node["mode.audio_encoder_output_2"] == ["ae2", 0]
        assert node["mode.mask_1"] == ["mask1", 0] and node["mode.mask_2"] == ["mask2", 0]
    assert wf["aud2"]["inputs"]["audio"] == "b.wav"


@pytest.mark.parametrize("frames, chunks", [(40, 1), (88, 2), (160, 3)])
def test_take_is_cut_to_the_shot_length(frames, chunks):
    s = copy.deepcopy(settings.DEFAULTS)
    wf = workflows.infinitetalk(s, "first.png", "a.wav", "prompt", frames, 1)
    assert sum(n["class_type"] == "WanInfiniteTalkToVideo" for n in wf.values()) == chunks
    assert wf["vid"]["inputs"]["images"] == ["trim", 0]
    assert wf["trim"]["inputs"]["length"] == frames
