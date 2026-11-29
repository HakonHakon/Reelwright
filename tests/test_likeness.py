"""Local takes keep the cast's faces: drift and model-made cuts are measured, and a drifted local take is re-rolled."""
import shutil
import subprocess

import pytest

from studio import jobs, media

BIBLE = {"characters": {"maryam": {"id": "maryam", "name": "Maryam"}, "hakon": {"id": "hakon", "name": "Hakon"}}}


def test_drift_is_a_face_the_video_lost_not_a_turned_head():
    assert jobs.likeness_drift({"maryam": [0.49, 0.44, 0.08]}, BIBLE) == [
        "identity drift: Maryam 0.49 at the start, 0.08 later"]
    assert jobs.likeness_drift({"maryam": [0.78, 0.60, 0.45]}, BIBLE) == ["identity drift: Maryam 0.78 at the start, 0.45 later"]
    assert jobs.likeness_drift({"maryam": [0.64, 0.64, 0.63]}, BIBLE) == []          # held, like InfiniteTalk
    assert jobs.likeness_drift({"maryam": [0.60, None, None]}, BIBLE) == []          # face hidden later: not judged
    assert jobs.likeness_drift({"hakon": [0.2, 0.1, 0.1]}, BIBLE) == []              # wrong from the first frame
    assert jobs.likeness_drift({}, BIBLE) == []


def test_the_take_that_keeps_faces_best_ranks_first():
    takes = [{"likeness": {"maryam": [0.5, 0.4, 0.08]}}, {"likeness": {"maryam": [0.6, 0.55, 0.5]}}, {}]
    assert max(range(3), key=lambda i: jobs.likeness_score(takes[i])) == 1
    assert jobs.likeness_score({}) == -1.0


def test_attempts_grow_by_one_re_roll_at_a_time():
    attempts, seen = jobs._Attempts(2), []
    for t in attempts:
        seen.append(t)
        if t == 0 and attempts.rerolls < 1:
            attempts.retry()
    assert seen == [0, 1, 2] and attempts.rerolls == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_a_cut_inside_a_take_is_found(tmp_path):
    one, cut = str(tmp_path / "one.mp4"), str(tmp_path / "cut.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=24:duration=2",
                    "-pix_fmt", "yuv420p", one], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=24:duration=1",
                    "-f", "lavfi", "-i", "color=c=red:size=160x120:rate=24:duration=1", "-filter_complex",
                    "[0][1]concat=n=2:v=1", "-pix_fmt", "yuv420p", cut], check=True)
    assert media.scene_cuts("ffmpeg", one) == []
    cuts = media.scene_cuts("ffmpeg", cut)
    assert len(cuts) == 1 and 0.9 <= cuts[0] <= 1.1
    assert "cut to a new shot at 1.0s" in jobs.identity_flags({"cuts": cuts})[0]
