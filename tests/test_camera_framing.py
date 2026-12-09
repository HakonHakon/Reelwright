"""Moving cameras must retain their selected subject within the actual portrait canvas."""
import pytest

from tools.locations.camera_solver import solve, timing, subject_in_frame


@pytest.fixture
def room():
    return {'marks':{'a':{'position':[-.5,0,0],'eye_height_m':1.6},
                     'b':{'position':[.5,0,0],'eye_height_m':1.6}}, 'objects':[]}


@pytest.mark.parametrize('move',['truck_left','truck_right','pedestal_up','pedestal_down'])
def test_tight_camera_tracks_subject_through_physical_translation(room,move):
    camera=solve(room,{'subject':['a'],'size':'MCU','lens_mm':35,'preset':move},
                 timing('wan',3),{'width':432,'height':768})
    assert camera['frames'][0]['position']!=camera['frames'][-1]['position']
    assert camera['frames'][0]['target']==camera['frames'][-1]['target']
    assert all(subject_in_frame(f['position'],f['target'],[-.5,0,1.6],35,24,
                               {'width':432,'height':768}) for f in camera['frames'])


def test_unframeable_pan_is_rejected_with_actionable_reason(room):
    with pytest.raises(ValueError,match='subject leaves requested frame'):
        solve(room,{'subject':['a'],'size':'CU','preset':'pan','angle_deg':85},
              timing('wan',3),{'width':432,'height':768})


def test_projection_handles_vertical_shift_and_behind_camera():
    canvas={'width':432,'height':768}
    assert subject_in_frame([0,-2,1],[0,0,1],[0,0,1],35,24,canvas)
    assert not subject_in_frame([0,-2,1],[0,0,1],[0,-3,1],35,24,canvas)
    assert not subject_in_frame([0,-2,1],[0,0,1],[0,0,2],35,24,canvas,shift=(0,-.25))
