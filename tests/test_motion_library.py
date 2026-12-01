"""Motion library: reusable driving clips, matched to shots by action, people and framing."""
import os

from studio import motion_library, planner, store


def _clip(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"fake video")
    return str(p)


def test_add_match_update_and_remove(tmp_path):
    walk = motion_library.add(_clip(tmp_path, "w.mp4"), "Walk toward camera", "walk", "full_body", 1, "starter", item_id="walk_t")
    duo = motion_library.add(_clip(tmp_path, "d.mp4"), "Two people dancing", "dance", "full_body", 2, "starter", item_id="duo_dance_t")
    solo = motion_library.add(_clip(tmp_path, "s.mp4"), "Dance groove", "Dance, groove", "full_body", 1, "upload")
    assert solo["tags"] == ["dance", "groove"] and os.path.exists(store.abs_media(solo["file"]))
    two = {"framing": "wide", "characters": [{"id": "a"}, {"id": "b"}], "action": "They dance together, step-taps."}
    one = {"framing": "wide", "characters": [{"id": "a"}], "action": "She dances alone by the window."}
    walker = {"framing": "medium", "characters": [{"id": "a"}], "action": "He walks slowly to the door."}
    talker = {"framing": "medium", "characters": [{"id": "a"}], "action": "He stares at the wall."}
    assert motion_library.match(two)["id"] == duo["id"]
    assert motion_library.match(one)["id"] == solo["id"]
    assert motion_library.match(walker)["id"] == walk["id"]
    assert motion_library.match(talker) is None
    assert motion_library.update(walk["id"], tags="walk, stroll")["tags"] == ["stroll", "walk"]
    assert motion_library.remove(walk["id"]) and motion_library.get(walk["id"]) is None


def test_planner_gives_movement_shots_a_library_move_but_not_talking_ones(tmp_path):
    motion_library.add(_clip(tmp_path, "w2.mp4"), "Walk across", "walk", "full_body", 1, "starter", item_id="walk_across_t")
    moving = planner.new_shot(id="A", characters=[{"id": "m"}], framing="wide", action="She walks across the loft.")
    talking = planner.new_shot(id="B", characters=[{"id": "m"}], framing="wide", action="She walks and says hi.",
                               dialogue=[{"speaker": "m", "line": "Hi"}])
    chosen = planner.new_shot(id="C", characters=[{"id": "m"}], action="She walks.", motion_preset="other")
    assert planner.assign_motion_presets([moving, talking, chosen], log=lambda *_: None) == 1
    assert moving["motion_preset"].startswith("walk") and not talking.get("motion_preset") and chosen["motion_preset"] == "other"
