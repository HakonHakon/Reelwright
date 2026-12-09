"""Mesh face identity independent of Blender's face-array ordering, preserving winding/materials."""


def canonical_faces(faces):
    result=[]
    for vertices, material, smooth in faces:
        vertices=list(vertices)
        if not vertices:raise ValueError('Empty polygon')
        # Cyclic rotations are the same oriented face. Reversal is deliberately different.
        loop=min(tuple(vertices[i:]+vertices[:i]) for i in range(len(vertices)))
        result.append((loop,int(material),bool(smooth)))
    return sorted(result)
