"""Foreground geometry relative to the rendered blocking proxy at each native camera pose."""
import numpy as np


def foreground_mask(clean_depth, actor_depth, radius=0, tolerance_m=.005):
    """Return 8-bit geometry matte within the (optionally expanded) actor-depth support.

    The proxy supplies depth and approximate body coverage, not recovered anatomy.
    Taking the nearest proxy depth in the border conservatively avoids putting a
    rear prop in front of an actor. Comparison uses the same renderer/depth units.
    """
    room, actor = np.asarray(clean_depth), np.asarray(actor_depth)
    if room.ndim != 2 or room.shape != actor.shape or not np.isfinite(room).all() or not np.isfinite(actor).all():
        raise ValueError('Matching finite room and blocking depth required')
    if not isinstance(radius, int) or not 0 <= radius <= 32 or not 0 <= tolerance_m <= .05:
        raise ValueError('Invalid foreground support or depth tolerance')
    valid = (actor > 0) & (actor < 1e8)
    if not valid.any():
        raise ValueError('Blocking depth has no actor coverage')
    nearest = np.where(valid, actor, np.inf)
    if radius:
        for axis in (0, 1):
            padded = np.pad(nearest, [(radius, radius) if i == axis else (0, 0) for i in (0, 1)], constant_values=np.inf)
            nearby = [np.take(padded, np.arange(nearest.shape[axis]) + offset, axis=axis)
                      for offset in range(2*radius+1)]
            nearest = np.minimum.reduce(nearby)
    support = np.isfinite(nearest)
    foreground = support & (room > 0) & (room < 1e8) & (room + tolerance_m < nearest)
    return foreground.astype(np.uint8) * 255


def render_mask(clean_file, actor_file, output, radius):
    """Read identical Blender EXRs and write a data PNG without display transforms."""
    import bpy
    images = []
    try:
        arrays = []
        for path in (clean_file, actor_file):
            image = bpy.data.images.load(str(path), check_existing=False)
            images.append(image)
            image.colorspace_settings.name = 'Non-Color'
            width, height = image.size
            pixels = np.empty(width*height*4, dtype=np.float32)
            image.pixels.foreach_get(pixels)
            arrays.append(pixels.reshape(height, width, 4)[:, :, 0])
        mask = foreground_mask(*arrays, radius=radius)
        image = bpy.data.images.new('foreground.data', width=width, height=height, alpha=True, float_buffer=True)
        images.append(image)
        rgba = np.ones((height, width, 4), np.float32)
        rgba[:, :, :3] = mask[:, :, None] / 255
        image.colorspace_settings.name = 'Non-Color'
        image.pixels.foreach_set(rgba.ravel())
        image.update()
        image.filepath_raw = str(output)
        image.file_format = 'PNG'
        image.save()
        return {'foreground_pixels': int((mask > 0).sum()), 'support_radius_px': radius}
    finally:
        for image in images:
            bpy.data.images.remove(image)
