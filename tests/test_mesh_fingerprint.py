"""Equivalent face array ordering is not a changed surface; winding and material are."""
from tools.locations.mesh_fingerprint import canonical_faces


def test_face_order_and_cyclic_start_vertex_are_equivalent():
    first=[([0,1,2],0,False),([2,3,4,5],1,True)]
    second=[([4,5,2,3],1,True),([1,2,0],0,False)]
    assert canonical_faces(first)==canonical_faces(second)


def test_reversed_face_winding_is_a_real_difference():
    assert canonical_faces([([0,1,2],0,False)])!=canonical_faces([([0,2,1],0,False)])


def test_material_smoothing_and_connectivity_remain_part_of_identity():
    original=canonical_faces([([0,1,2],0,False)])
    for face in [([0,1,2],1,False),([0,1,2],0,True),([0,1,3],0,False)]:
        assert original!=canonical_faces([face])
