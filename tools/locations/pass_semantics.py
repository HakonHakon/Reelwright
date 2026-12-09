"""Transient render-pass semantics for saved sets, including multiple room floors."""


def floor_indices(objects):
    floors=[]
    for obj in objects:
        if obj.type=='MESH' and (obj.name=='struct.floor' or obj.name.endswith('.floor')):
            obj.pass_index=1
            floors.append(obj.name)
    return floors
