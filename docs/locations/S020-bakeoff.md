# 3D-location external proof — passed, 2026-12-09

**Proceed to app/Director integration.** The moving-camera and locked-wide dialogue proofs meet the measured acceptance checks in [external-proof-gate.json](external-proof-gate.json). This approves Phase 7 work; the app, second-location reuse and multi-room house are still unfinished.

| Native moving take: 49 frames, 16 fps | Background SSIM | LPIPS | Camera error | Tracks | Minimum likeness, all frames |
|---|---:|---:|---:|---:|---:|
| Wan FLF | 0.8683 | 0.07929 | 0.17–7.52 px | 9–11 | 0.537 |
| Fun Control, empty-room depth | 0.8268 | 0.07776 | 0.40–1.29 px | 11–12 | 0.635 |
| Fun Control, stand-in depth | 0.8654 | 0.06543 | 0.24–0.54 px | 12 | 0.591 |
| Actor-only locked composites | 1.0000 | 0 | Approximately 0 px | At least 9 | All pass |

Every moving composite preserves all lossless pixels outside its actor mask on all 49 frames. Same cleaned keyframes, seed, prompt, LoRA and native timing were used for the comparison. **Better background numbers do not imply acceptable acting:** sampled visual review rejects FLF's invented phone/raised arm and camera gaze. Stand-in depth turns Maryam frontally and fails three sampled gaze checks. Empty-room depth retains her listening profile and passes all five sampled vision checks. See [fair results](retarget-fair-comparison.json), [stand-in results](standin-depth-comparison.json), [LPIPS](S020-lpips.json) and [temporal checks](temporal-performance-checks.json).

![FLF above, preferred empty-room-depth composite below](S020-final-stills.jpg)

The **two-person locked wide** actually ran InfiniteTalk at 576×1024, 75 frames, 25 fps on the local 3090. Both cast pass identity on all 75 frames: minimum Hakon 0.449, Maryam 0.399 against the existing wide-shot 0.3 threshold. Sole contacts remain within 5.53 px of projected marks; all five existing vision samples pass. Final backgrounds are exact outside actor/contact-shadow masks, with 9–11 camera landmarks at sampled poses. Face resolution was increased to meet the existing detector cutoff, rather than weakening it.

Maryam's existing recorded “You got the tickets?” line is verified against the source episode metadata. ASR recognizes the words; mux waveform correlation is 0.9969, lag 0 ms, no clipping, voiced interval 0.20–1.36 s. Sampled images show her articulation during speech and closed mouth afterwards, with Hakon listening. The observed oversaturated startup was repaired in a separate composite revision by holding the reviewed source during the verified 200 ms silent preroll. All 75 native frame slots remain; no temporal resampling or model rerun. Encoded audio payload is identical. Direct listening and fine phoneme-level assessment were not performed; this approval uses objective audio checks and actual sampled visual review.

![Revised wide samples, including silent startup and speech](S010-wide-final-stills.jpg)

**Defaults:** moving shots → Fun Control with calibrated empty-room depth, composited over the exact native plate; locked dialogue → InfiniteTalk with cast masks and plate/contact-shadow compositing. Raw FLF and stand-in depth remain diagnostic options, not defaults justified by this proof. The approved camera-specific restyle and assembled route decision are separate frozen artifacts; no result is generalized to untested models or arbitrary new looks.

[Wide proof](wide-dialogue-proof.json) · [Audio checks](wide-dialogue-audio-review.json) · [Wide background/camera](wide-background-metrics.json) · [Final visual review](wide-final-visual-review.json) · [Route decision](route-scorecard.md)
