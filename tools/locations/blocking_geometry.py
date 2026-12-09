"""Choose exactly the blocking geometry belonging to each saved actor mark."""


def activate(shot_marks, objects, standins):
    actors, prefixes = {}, set()
    for actor, mark_name in shot_marks.items():
        mark = objects.get(mark_name)
        if mark is None or not mark.get('actor'):
            raise ValueError(f'Unknown actor mark: {mark_name}')
        # Existing approved sets use actor prefixes. New sets store an explicit per-mark prefix.
        prefix = mark.get('standin_prefix') or f'standin.{mark["actor"]}'
        head = objects.get(prefix + '.head')
        if head is None:
            raise ValueError(f'Mark has no blocking geometry: {mark_name}')
        if prefix in prefixes:
            raise ValueError('Two selected actor marks share the same blocking geometry')
        prefixes.add(prefix)
        # Large legacy sets can reuse 100..103 for ordinary furniture. Remap only
        # the selected proxy in memory; never modify the saved/approved .blend.
        foreign = {getattr(obj, 'pass_index', 0) for obj in objects.values()
                   if not getattr(obj, 'name', '').startswith(prefix + '.')}
        if head.pass_index in foreign or head.pass_index in actors.values():
            reserved = 10000
            while reserved in foreign or reserved in actors.values():
                reserved += 1
            if reserved > 32767:
                raise ValueError('No object-index range available for actor masks')
            for member in standins:
                if member.name.startswith(prefix + '.'):
                    member.pass_index = reserved
        actors[actor] = head.pass_index
    for member in standins:
        member.hide_render = not any(member.name.startswith(prefix + '.') for prefix in prefixes)
    return actors
