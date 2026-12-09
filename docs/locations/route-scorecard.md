# Location route decision — 2026-12-09

**Choose the assembled Blender set.** It is the only tested local route that passes the complete-room, reverse-view and prop-edit requirements. The immutable v002 set remains unchanged. Detailed evidence and limitations: [route-scorecard.json](route-scorecard.json).

| Route | Reference / side / reverse | Geometry and editing | Measured execution | Decision |
|---|---|---|---|---|
| Assembled | 1.94px reference error; side/reverse and walkthrough reviewed without holes | Metric passes validate; complete five-part bench editable | Saved generator and previews17.81s | Selected |
| MoGe2 single-view geometry | Opaque coverage90.1% /56.6% /19.2% | Large unseen-side holes; physical-plane/prop checks stopped after rejection | Inference5.74s,756MB peak allocation | Reject complete room |
| Generated walkthrough + COLMAP dense mesh | Opaque coverage89.9% /39.0% /0% | Blobby, incomplete walls and bench; reverse empty | Wan95.31s; SfM2.05s; GPU dense149.82s plus CPU fusion/meshing | Reject complete room |

The third route actually generated49native16fps frames, registered all13sampled views, recovered1,279sparse points at0.76px mean reprojection error, and fused50,747dense points. Poisson's default density trim10 emitted an empty mesh; a separately retained trim5 diagnostic produced170,739vertices/340,064faces. Its identical-camera renders were reviewed and failed. These are real multi-view outputs, not renders reconstructed from our own assembled set.

The initial world-generator candidates HunyuanWorld and WorldMirror were excluded under their recorded EU licence restrictions; their weights were not run. MoGe is an explicitly labelled single-view substitute, not a claim of generating a complete world. No real photo walk exists here; the plan's generated-walkthrough alternative was tested. Labour/setup time was not separately measured, so generator timings do not claim total human build time. Rejected routes stop after decisive mandatory failures; skipped checks are not passes.
