"""Mixed room rigs must preserve other rooms' requested day/night state."""
import pytest
from tools.locations.lighting import modes


def test_global_and_mixed_room_modes():
    spec={'lights':[{'room':'reading'},{'room':'study'}],
          'room_light_presets':{'study_night':{'reading':'day','study':'night'}}}
    assert modes(spec,'night')=={'*':'night'}
    assert modes(spec,'day')=={'*':'day'}
    assert modes(spec,'study_night')=={'*':'day','reading':'day','study':'night'}


@pytest.mark.parametrize('mapping',[{}, {'missing':'day'}, {'study':'invalid'}, []])
def test_misconfigured_room_state_is_rejected(mapping):
    spec={'lights':[{'room':'study'}],'room_light_presets':{'bad':mapping}}
    with pytest.raises(ValueError,match='invalid'):modes(spec,'bad')
