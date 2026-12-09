"""Select one actor from a person segmentation, rejecting unrelated disconnected fragments."""
import cv2
import numpy as np


def refine_actor_edges(image, mask):
    """Use image colours in the uncertain segmentation border, feathering only inside the new silhouette."""
    binary = (np.asarray(mask) > 127).astype(np.uint8)
    if image.shape[:2] != binary.shape or not binary.any():
        raise ValueError('Valid matching actor image/mask required')
    foreground = cv2.erode(binary, np.ones((17, 17), np.uint8)) > 0
    if not foreground.any() or binary.all():
        raise ValueError('Insufficient certain foreground/background to refine a matte')
    gc = np.full(binary.shape, cv2.GC_BGD, np.uint8)
    gc[cv2.dilate(binary, np.ones((17, 17), np.uint8)) > 0] = cv2.GC_PR_BGD
    gc[binary > 0] = cv2.GC_PR_FGD
    gc[foreground] = cv2.GC_FGD
    cv2.grabCut(image, gc, None, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64), 4, cv2.GC_INIT_WITH_MASK)
    refined = np.isin(gc, [cv2.GC_FGD, cv2.GC_PR_FGD]).astype(np.uint8)
    ratio = float(refined.sum() / binary.sum())
    if not .6 <= ratio <= 1.15:
        raise ValueError(f'Refinement changed actor coverage excessively: {ratio}')
    inside = cv2.distanceTransform(refined, cv2.DIST_L2, 5)
    alpha = np.rint(np.clip(inside / 1.5, 0, 1) * 255).astype(np.uint8)
    return alpha, {'method': 'GrabCut uncertain border, certain interior/exterior, inside-only feather',
                   'area_ratio': ratio, 'iterations': 4}


def isolate_actor(mask, blocking=None):
    binary = (np.asarray(mask) > 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if count <= 1:
        raise ValueError('No actor component')
    if blocking is not None:
        guide = np.asarray(blocking) > 0
        overlaps = [(int(((labels == i) & guide).sum()), i) for i in range(1, count)]
        overlap, chosen = max(overlaps)
        if overlap == 0:
            raise ValueError('No actor component overlaps the intended blocking')
    else:
        chosen = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    selected = labels == chosen
    removed = int(binary.sum()) - int(selected.sum())
    removed_fraction = removed / max(1, int(binary.sum()))
    if removed_fraction > .1:
        raise ValueError(f'Significant extra person components: {removed_fraction:.1%}; review before compositing')
    return (selected.astype(np.uint8) * 255,
            {'removed_pixels': removed, 'removed_person_fraction': removed_fraction,
             'selected_area': int(selected.sum())})


def isolate_cast(mask, guides):
    """Keep intended cast components, including touching actors, without silently erasing a second person."""
    binary = (np.asarray(mask) > 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if not guides or count <= 1:
        raise ValueError('Cast masks require person pixels and a blocking guide for each visible actor')
    chosen, overlaps = set(), []
    for guide in guides:
        guide = np.asarray(guide) > 0
        if guide.shape != binary.shape or not guide.any():
            raise ValueError('Each visible actor needs a nonempty guide of the same size')
        scores = [(int(((labels == i) & guide).sum()), i) for i in range(1, count)]
        pixels, component = max(scores)
        fraction = pixels / int(guide.sum())
        if fraction < .2:
            raise ValueError('An intended cast member misses its blocking guide')
        chosen.add(component)
        overlaps.append(fraction)
    selected = np.isin(labels, list(chosen))
    removed = int(binary.sum()) - int(selected.sum())
    removed_fraction = removed / max(1, int(binary.sum()))
    if removed_fraction > .1:
        raise ValueError(f'Significant extra cast components: {removed_fraction:.1%}; review before compositing')
    return selected.astype(np.uint8) * 255, {'selected_components': len(chosen), 'guide_overlaps': overlaps,
                                            'removed_pixels': removed, 'removed_person_fraction': removed_fraction}
