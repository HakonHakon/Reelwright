"""Native Z-Image image-control graph, sharing the Studio's model, sampler and identity-LoRA builders."""
from studio import workflows

PATCH = 'Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors'


def workflow(s, prompt, seed, size, depth_image, edge_image, initial_image=None, denoise=.45,
             loras=None, depth_strength=.55, edge_strength=.3):
    if not 0 < denoise <= 1 or not 0 < depth_strength <= 1 or not 0 < edge_strength <= 1:
        raise ValueError('Invalid control/denoising strengths')
    graph = workflows.zimage_image(s, prompt, seed, size[0], size[1], batch=1,
                                   prefix='locations/controlled_image', init_image=initial_image,
                                   denoise=denoise, loras=loras)
    graph.update({
        'cn_patch': {'class_type': 'ModelPatchLoader', 'inputs': {'name': PATCH}},
        'cn_depth': {'class_type': 'LoadImage', 'inputs': {'image': depth_image}},
        'cn_edges': {'class_type': 'LoadImage', 'inputs': {'image': edge_image}},
        'cn_apply_depth': {'class_type': 'ZImageFunControlnet', 'inputs': {
            'model': ['11', 0], 'model_patch': ['cn_patch', 0], 'vae': ['3', 0],
            'image': ['cn_depth', 0], 'strength': depth_strength, 'start_percent': 0., 'end_percent': 1.}},
        'cn_apply_edges': {'class_type': 'ZImageFunControlnet', 'inputs': {
            'model': ['cn_apply_depth', 0], 'model_patch': ['cn_patch', 0], 'vae': ['3', 0],
            'image': ['cn_edges', 0], 'strength': edge_strength, 'start_percent': 0., 'end_percent': 1.}},
    })
    # Native ModelPatcher appends these patches; both controls run, with independent encoded guides.
    graph['8']['inputs']['model'] = ['cn_apply_edges', 0]
    return graph
