"""Staging maps: facts become stick-figure geometry the picture model follows."""
from studio import staging


def test_turned_away_shows_no_face_and_background_people_are_smaller():
    sc = {"positions": [{"id": "maryam", "side": "right"}, {"id": "hakon", "side": "left"}]}
    beat = {"framing": "wide", "present": ["maryam", "hakon"],
            "frame_prompt": "Maryam has turned round, holding her mug. Hakon keeps his hands on his hips.",
            "facts": [{"who": "maryam", "facing": "away"}, {"who": "hakon", "facing": "camera", "where": "in the doorway"}]}
    m, h = staging.layout(beat, sc, {"maryam": "Maryam", "hakon": "Hakon"})
    assert m["x"] > 0.5 > h["x"] and h["height"] < m["height"]
    assert m["arms"] == "mug" and h["arms"] == "hips"
    pts = staging.figure(m["x"], m["foot_y"], m["height"], "away")
    assert pts[0] is None and pts[14] is None and pts[16] and pts[17]      # no nose or eyes from behind
    front = staging.figure(0.5, 1, 0.8, "camera")
    assert front[2][0] < front[5][0]          # facing the camera, their right shoulder is on the viewer's left
    assert staging.figure(0.5, 1, 0.8, "away")[2][0] > 0.5


def test_pose_map_is_drawn(tmp_path):
    p = staging.pose_map({"framing": "close-up", "present": ["maryam"], "facts": []}, {}, (64, 112), str(tmp_path / "p.png"))
    from PIL import Image
    assert Image.open(p).getbbox() is not None
