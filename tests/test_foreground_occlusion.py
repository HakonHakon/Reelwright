"""Foreground geometry must cover actors; rear geometry must remain behind them."""
import numpy as np
import pytest

from tools.locations.occlusion import foreground_mask
from studio.locations3d import occluder_paths


def test_depth_order_including_background_and_coplanar_tolerance():
    actor=np.array([[3.,3.,3.,1e10,3.]])
    room=np.array([[2.,4.,3.,2.,2.999]])
    np.testing.assert_array_equal(foreground_mask(room,actor),[[255,0,0,0,0]])


def test_proxy_border_uses_nearest_depth_and_has_bounded_support():
    actor=np.full((7,7),1e10);actor[3,3]=3.;actor[3,4]=5.
    room=np.full((7,7),4.);room[2,3]=2.
    mask=foreground_mask(room,actor,radius=1)
    assert mask[2,3]==255
    assert mask[3,4]==0  # near actor support wins over rear actor, not the opposite.
    assert mask[0,0]==0


def test_missing_or_invalid_blocking_depth_is_rejected():
    with pytest.raises(ValueError,match='coverage'):
        foreground_mask(np.ones((3,3)),np.full((3,3),1e10))
    with pytest.raises(ValueError,match='finite'):
        foreground_mask(np.ones((3,3)),np.full((3,3),np.nan))


def test_pasteback_adapter_uses_automatic_and_explicit_geometry_mattes(tmp_path):
    for name in ['occ.column','foreground_geometry']:
        folder=tmp_path/'mattes'/name;folder.mkdir(parents=True);(folder/'0001.png').write_bytes(b'mask')
    paths=occluder_paths(tmp_path,'0001.png')
    assert {p.parent.name for p in paths}=={'occ.column','foreground_geometry'}
