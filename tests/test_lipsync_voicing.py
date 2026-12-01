"""Lip-sync takes need voiced lines: unvoiced dialogue is voiced before rendering instead of rendering silent."""
import pytest

from studio import dialogue, jobs, voices


class Job:
    def __init__(self):
        self.log = []

    def say(self, text):
        self.log.append(text)


def _setup(monkeypatch, healthy=True):
    calls = []
    monkeypatch.setattr(voices, "health", lambda s: {"ok": True} if healthy else None)
    monkeypatch.setattr(dialogue, "job_dialogue", lambda job, sid, eid, shot_ids=None: calls.append(shot_ids))
    return calls


B = {"style": {"default_engine": "wan"}}


def _shot(sid, engine, line):
    return {"id": sid, "engine": engine, "dialogue": [{"speaker": "woman", "line": line}] if line else []}


def test_unvoiced_lipsync_lines_are_voiced_for_the_whole_episode(monkeypatch):
    calls = _setup(monkeypatch)
    e = {"dialogue_takes": {}}
    todo = [_shot("A", "infinitetalk", "I was wrong."), _shot("B", "wan", "Hello.")]
    assert jobs._voice_missing_lines(Job(), {}, "s", "e", e, B, todo) is True
    assert calls == [None]          # all shots, so the Cut timeline keeps every dialogue clip


def test_voiced_lines_and_non_lipsync_shots_are_left_alone(monkeypatch):
    calls = _setup(monkeypatch)
    e = {"dialogue_takes": {"k": {"text": "I was wrong.", "file": "x.wav", "duration": 1.0}}}
    todo = [_shot("A", "infinitetalk", "I was wrong."), _shot("B", "wan", "Hello."), _shot("C", "ltx_lipsync", "")]
    assert jobs._voice_missing_lines(Job(), {}, "s", "e", e, B, todo) is False
    assert calls == []


def test_engine_override_counts(monkeypatch):
    calls = _setup(monkeypatch)
    assert jobs._voice_missing_lines(Job(), {}, "s", "e", {}, B, [_shot("B", "wan", "Hello.")], "ltx_lipsync")
    assert calls == [None]


def test_voice_engine_down_fails_before_rendering(monkeypatch):
    _setup(monkeypatch, healthy=False)
    with pytest.raises(ValueError, match="VoiceStudio is not reachable"):
        jobs._voice_missing_lines(Job(), {}, "s", "e", {}, B, [_shot("A", "infinitetalk", "Hi.")])
