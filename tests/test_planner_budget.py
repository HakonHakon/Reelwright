"""The brief's runtime and shot count bind the plan; chains, engines and reference photos follow safe rules."""
import pytest

from studio import planner, providers, settings, store


@pytest.fixture
def sid(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Chemistry")["id"]
    for name in ("Maryam", "Hakon"):
        store.save_character(sid, store.new_character(name, appearance="adult"), bump=False)
    for name in ("Apartment", "Restaurant"):
        store.save_location(sid, store.new_location(name, variants={"day": ""}), bump=False)
    return sid


def test_brief_budget_reads_the_format_not_the_story():
    assert planner.brief_budget("FORMAT\n30-second romantic montage, 16 shots, vertical 9:16.") == {"seconds": 30.0, "shots": 16}
    assert planner.brief_budget("A 2 min short film.") == {"seconds": 120.0, "shots": 0}
    assert planner.brief_budget("She waits 5 seconds. Three shots ring out.") == {"seconds": 0.0, "shots": 0}


def test_allocate_budget_uses_timecodes_and_splits_shot_counts():
    scenes = [{"id": "S01", "summary": "00:00–00:06", "beats": []},
              {"id": "S02", "summary": "00:06–00:30", "beats": []}]
    planner.allocate_budget(scenes, 30, 8)
    assert [sc["budget"]["shots"] for sc in scenes] == [2, 6]
    assert [round(sc["budget"]["seconds"]) for sc in scenes] == [6, 24]


def test_plan_episode_honours_the_brief_and_skips_bridges(sid, monkeypatch):
    calls = {"shots": [], "bridge": 0}

    def fake_chat(s, role, system, user, schema, **kw):
        if "scenes" in schema["properties"]:
            return {"target_runtime_seconds": 0, "target_shot_count": 0, "scenes": [
                {"location_id": "apartment", "summary": "stand-off", "characters": [{"id": "maryam", "outfit": "x"}],
                 "beats": ["aim"], "dialogue": [], "seconds": 10},
                {"location_id": "restaurant", "summary": "date", "characters": [{"id": "hakon", "outfit": "x"}],
                 "beats": ["laugh"], "dialogue": [], "seconds": 20}]}
        if "move" in schema["properties"]:
            calls["bridge"] += 1
            return {"move": "a real journey", "location_id": "apartment", "summary": "", "beats": ["walk"]}
        calls["shots"].append(user)
        many = [{"framing": "medium", "camera": "", "characters": [], "action": "a", "performances": [],
                 "dialogue": [], "action_seconds": 4, "continuous_with_previous": True} for _ in range(6)]
        return {"shots": many[:2] if "previous answer had" in user else many}

    monkeypatch.setattr(planner.llm, "chat", fake_chat)
    s = {"ltx": {"max_seconds": 10}}
    scenes, shots, check = planner.plan_episode(s, sid, "FORMAT: 30-second film in 4 shots.\nStory...", log=lambda *_: None)
    assert calls["bridge"] == 0                                   # a stated budget never grows the film
    assert "BUDGET" in calls["shots"][0] and "previous answer had 6 shots" in calls["shots"][1]
    assert len(shots) == 4 and check["ok"], check
    assert abs(planner.runtime_seconds(shots) - 30) <= 3
    assert all(sh["start_mode"] == "new" and sh["flows_from_previous"] in (True, False) for sh in shots)


def test_plan_check_flags_overruns():
    shots = [{"duration_s": 3.0} for _ in range(20)]
    check = planner.plan_check({"seconds": 30, "shots": 10}, shots)
    assert not check["ok"] and "60.0s" in check["message"] and "20 shots" in check["message"]
    assert planner.plan_check({"seconds": 0, "shots": 0}, shots)["ok"]


def test_chain_kept_only_inside_one_scene_and_place():
    a = {"id": "A", "order": 0, "scene_id": "S01", "location_id": "apartment", "characters": [{"id": "m"}], "framing": "wide"}
    b = {"id": "B", "order": 1, "scene_id": "S01", "location_id": "apartment", "characters": [{"id": "m"}],
         "framing": "close-up", "start_mode": "chain"}
    c = {"id": "C", "order": 2, "scene_id": "S01", "location_id": "restaurant", "characters": [{"id": "m"}],
         "framing": "close-up", "start_mode": "chain"}
    planner.assign_continuity([a, b, c])
    # C is in another place than the apartment master: a crop of the master would carry the apartment into the
    # restaurant, so it gets its own first frame.
    assert b["start_mode"] == "chain" and c["start_mode"] == "new"


def test_engine_choice_per_shot():
    talk = {"characters": [{"id": "m"}], "dialogue": [{"speaker": "m", "line": "Hi"}]}
    vo = {"characters": [{"id": "m"}], "dialogue": [{"speaker": "narrator", "line": "Once"}]}
    silent = {"characters": [{"id": "m"}], "dialogue": []}
    assert providers.choose_engine(silent, "infinitetalk")[0] == "wan"
    assert providers.choose_engine(vo, "infinitetalk")[0] == "wan"
    assert providers.choose_engine(talk, "infinitetalk")[0] == "infinitetalk"
    # a song video: only a performer who sings lip-syncs; walking/dancing shots get the motion model
    assert providers.choose_engine(silent, "infinitetalk", lip_sync_to_song=True)[0] == "wan"
    walk = {"characters": [{"id": "m"}], "action": "He walks alone down the street"}
    sing = {"characters": [{"id": "m"}], "action": "She sings the chorus to the moon"}
    assert providers.choose_engine(walk, "infinitetalk", lip_sync_to_song=True)[0] == "wan"
    assert providers.choose_engine(sing, "infinitetalk", lip_sync_to_song=True)[0] == "infinitetalk"
    assert providers.choose_engine({**sing, "sings": False}, "infinitetalk", lip_sync_to_song=True)[0] == "wan"
    assert providers.choose_engine({**walk, "sings": True}, "infinitetalk", lip_sync_to_song=True)[0] == "infinitetalk"
    # narration by the person we see walking is a voice-over: no lip-sync
    narrated = {**walk, "dialogue": [{"speaker": "m", "line": "Every night I walked home.", "voiceover": True}]}
    assert providers.choose_engine(narrated, "infinitetalk")[0] == "wan"
    assert providers.choose_engine({**talk, "voiceover": True}, "infinitetalk")[0] == "wan"
    assert providers.choose_engine(silent, "openart_mcp", "kling-3-omni")[:2] == ("openart_mcp", "kling-3-omni")
    assert providers.choose_engine(talk, "openart_mcp", "kling-3-omni")[:2] == ("infinitetalk", "")


def test_photo_that_contradicts_the_brief_is_flagged():
    assert planner.appearance_conflict("long dark hair, round glasses", "blonde hair in a messy updo") == \
        ("dark hair", "blonde hair")
    assert planner.appearance_conflict("dark brown hair", "black hair, brown eyes") is None
    assert planner.appearance_conflict("a white t-shirt and red hair", "auburn hair") is None


def test_numbered_timecoded_shot_plan_sets_the_budget():
    story = ("FORMAT\nRomantic montage.\n\nSHOT PLAN\n1. 00:00–00:01.2 — Standoff.\n\n2. 00:01.2–00:03.6 — Close-up.\n"
             "3. 00:03.6–00:05.1 — Hakon.\n")
    assert planner.brief_budget(story) == {"seconds": 5.1, "shots": 3}


def test_short_timed_cuts_fit_the_budget():
    b = {"characters": {}}
    scenes = [{"id": "S01", "budget": {"seconds": 6.5, "shots": 4}}]
    shots = [planner.new_shot(id=f"S01_SH0{i}", scene_id="S01", action_seconds=a) for i, a in enumerate([2, 3, 2, 2], 1)]
    planner.fit_durations(shots, scenes, b, max_seconds=10)
    assert abs(planner.runtime_seconds(shots) - 6.5) <= 0.2
    assert min(sh["duration_s"] for sh in shots) < planner.MIN_SHOT_SECONDS
    assert planner.compute_duration(shots[0], b, 10) == shots[0]["duration_s"]   # a later re-compute keeps it
