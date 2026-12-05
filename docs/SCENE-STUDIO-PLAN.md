> **Superseded (2026-12-05):** Hakon chose local models; see "Beat film" in PROGRESS.md.

# Scene Studio: plan for a RealWright that produces watchable films

Written 2026-12-05. Status: proposal, waiting for Hakon's go on Phase 0.

## Why the current films are not acceptable

These four recent exports were reviewed frame by frame:

| Film | Shots | Average shot length | What is wrong |
|---|---|---|---|
| the_snowbound_doorway / the_silent_standoff | 14 (Wan Animate, MiniMax local) | 1.7 s (four shots at 0.4–0.5 s) | The close-ups show different faces from the wides. A man in a white shirt replaces Hakon. The last 2 s are a `vladlena.ai` watermark copied from the source video. |
| pink_kitchen_agnes / pink_kitchen | 4 (Wan, OpenArt) | 2.5 s | Standing catalogue poses facing the camera, hardly any motion, and a stranger cropped into frame. |
| love_and_housework / a_knowing_smile | 1 (Wan) | 15 s | One static shot. |
| lora_test_the_last_train | 13 (default) | 2.6 s | The best of the four: a consistent woman and location. It is still a string of separate 2–3 s fragments with blurry foreground figures, and the frame never tells the story. |

The causes are structural, not individual bugs:

1. **The shot is the unit of production.** Each 1–3 s shot gets its own frame, its own video, its own audio and its own lip-sync. Every seam is another chance for a new face, new light or a new room. The QA layers added since (face checks, locks, LoRAs, chained frames, vision checks) fight that loss shot by shot.
2. **Identity is enforced from outside the video model.** LoRAs and SFace checks give similarity between 0.08 and 0.78, depending on engine and shot size. In current products, the video model is given the cast as references and keeps them across cuts.
3. **Sound is bolted on afterwards.** The pipeline runs TTS, then InfiniteTalk or LatentSync to drive the mouth, then adds music separately. The face never performs the line; it only shapes it. Current models generate dialogue, lip-sync, sound effects and ambience in one pass.
4. **The local models are the ceiling.** Every film tops out at Wan 2.2, Z-Image and InfiniteTalk at 576×1024 on one RTX 3090. The infrastructure around them has grown to more than 50 modules, and `app.py` alone is 5,000 lines, while the picture quality has stayed where it was.
5. **Too many decisions per second of film.** Each shot needs a frame pick, take pick, engine choice, voice, lip-sync and timeline lane. Hakon spends his time on the machinery (locks, removing images, picking candidates) instead of watching scenes.

## What the platforms that work do

| Platform | How a film is made |
|---|---|
| **Higgsfield** (Popcorn → Cinema Studio) | Storyboard first. Popcorn makes a consistent board from the cast and location references. The locked board goes to Cinema Studio, where genre, lens, light and camera move are set per shot. Seedance or Kling renders. Clips over about 30 s drift, so scenes are joined on matching frames. |
| **LTX Studio** | Script → scenes → shots. Characters are project-level Elements applied to every scene. Storyboard first, animate after. LTX-2 generates audio and video together. |
| **Google Flow** (Veo 3.1) | "Ingredients to video" takes up to 3 reference images. Scenebuilder extends a clip or jumps to the next shot. Veo makes dialogue, sound effects and music natively, with tight lip-sync. |
| **Kling 3.0 / O3 / 4.0** | Multi-shot storyboard in one generation (up to 6 cuts, 15 s; 30 s on 4.0). Elements carry a character's face *and voice* (a ≥3 s voice sample). Native multilingual dialogue: the prompt says who speaks when. |
| **Seedance 2.5** (ByteDance) | One-take scenes up to 30 s with internal cuts. Up to 50 image, video and audio references. Video edit and video extension. Native audio. A 480p **draft** can be finalized at full resolution within 7 days. |
| **Invideo Agent, OpenArt Story** | An agent holds the cast and world in memory and turns one prompt into a film. The quality comes from the models above. |
| **Creators' hand workflows** | Nano Banana Pro or GPT Image for keyframes (start and end frames, character fixes), Kling or Seedance for motion between keyframes, Suno for music, a normal editor for assembly. |

### The principles they share

1. **The scene is the unit, not the shot.** One generation of 10–30 s covers several shots of one scene. The model cuts inside it, so face, light and room stay consistent.
2. **References, not training.** Each character has a cast pack: 3–4 views plus a voice sample. Each location has a plate. The pack goes into every generation.
3. **Native audio.** The dialogue is written into the prompt with the speaker named, and the model acts it, lip-sync included.
4. **Board before video.** Cheap images fix composition and identity first. Video comes after: a cheap draft, then the chosen draft is finalized. Money is only spent on approved work.
5. **A strong multi-reference image model for keyframes.** The next shot is usually an edit of the previous image ("same room, camera behind her").
6. **Film language in the prompt,** in each model's own format: timecoded shot lists, lens, camera move, genre.
7. **Variations and a choice.** Two or more drafts per scene; a person or a vision model picks.
8. **A simple cut.** Scenes, a music bed under the dialogue, titles.

## The new design: Scene Studio

Scene Studio is a new, lean path inside RealWright. It does not patch the per-shot pipeline, which stays available as "Advanced". It reuses what is solid: the store, the jobs queue, the character library, VoiceStudio and ElevenLabs voices, provider clients, and ffmpeg export.

```
Story ──► Cast & World ──► Board ──► Scenes ──► Film
 chat      cast packs       1 keyframe  draft ×2 → pick   concat + music
 script    + voice samples  per scene   → finalize        + titles
```

1. **Story.** A chat turns the brief into a script made of **scenes** of 10–30 s. Each scene has a location, cast, beats, spoken lines with speakers, mood, and a timecoded mini shot list ("0–4 s wide…, 4–9 s close on Maryam…").
2. **Cast & World.** A character pack holds front, ¾, profile and full-body images, made from a real photo with an image-edit model or taken from the character library. It also holds a 5–10 s voice sample from VoiceStudio, ElevenLabs or a real recording. A location pack holds 1–2 empty plates. Each pack is made once per project, checked once, then reused everywhere.
3. **Board.** Each scene gets one start keyframe, made by a multi-reference image model from the cast and location packs. There are 2–4 options; Claude's vision review rejects extra people, text, wrong faces and wrong wardrobe. Hakon approves the board, which costs almost nothing.
4. **Scenes.** Each scene is rendered in one generation through a provider adapter:
   - **Main engine: Seedance 2.5 `omni_reference`.** It gets the start keyframe, the cast images, the voice samples and a prompt with the timecoded shots and lines (`generate_audio` on). Two 480p drafts are made; the chosen one is finalized at 720p or 1080p.
   - **Alternative: Kling 3.0 / O3 multi-shot storyboard** with voice-bound elements.
   - **Free local engine: LTX-2.5 22B** (already downloaded, currently unused), which makes video and audio together. Phase 0 measures how close it gets.
   - **Continuity:** the next scene starts from an edit of the previous scene's last frame, or uses `video_extension`.
5. **Film.** Scenes are joined, with a crossfade only where a scene needs one. A music bed (ACE-Step or Suno) is ducked under the dialogue, loudness is normalized, and titles and subtitles are optional. Exported at 720p or 1080p.

The interface has four tabs (Story · Cast · Board · Film) and one **Make film** button. The Director runs it end to end and stops only at two points: board approval and the budget approval before paid renders.

### What we stop doing by default

- Per-shot 1–3 s generation and chained frames.
- InfiniteTalk or LatentSync as the way characters speak. They stay for exact-song lip-sync in music videos only.
- LoRA training as the main identity method. LoRAs stay for the local engine.
- One TTS file per line. Voices become samples the model performs from.
- Remakes that copy the source film's cut pacing and its watermark or outro frames.

## Cost and providers

Seedance-class models cannot run on the 3090, so watchable output costs money per second. Today's quotes and published rates:

| Route | 15 s scene | Notes |
|---|---|---|
| Higgsfield Seedance 2.5, 720p | 105 credits | Quoted today. A 480p draft is 45 credits. The account has 10 credits on the free plan. |
| Higgsfield Kling 3.0 | 30 credits | Quoted today. |
| OpenArt Seedance 2.0, 720p | about 1,200 credits | 80 credits/s; the balance was 6,510 on 2026-12-01. Already wired into the studio (`openart_mcp`). |
| OpenArt Kling 3.0 | about 525 credits | 35 credits/s. |
| Direct API (BytePlus, fal, Atlas) Seedance 2.5 | about $1.4–3.5 | Third-party rates of $0.09/s at 480p and $0.13–0.23/s at 720p. Not verified. |
| Local LTX-2.5 | $0 | GPU time only. Quality unknown until Phase 0. |

A 2-minute film is about 8 scenes of 15 s. With two 480p drafts per scene and one finalize, that is about 8 × (2 × 45 + 105) ≈ **1,560 Higgsfield credits**, or about **$45–50** by direct API.

## Phases

**Phase 0: prove it before building (about a day; needs a spending go).**
Make one 15–30 s scene by hand: the snowbound-doorway standoff with Maryam and Hakon. The steps are cast packs → keyframe → 2 Seedance 2.5 drafts → finalize the better one. Render the same scene locally on LTX-2.5 for comparison. Hakon then decides: is this acceptable? If not, nothing else gets built.

**Phase 1: scene data model and provider adapter.**
- `scene` records (script, cast, location, shot list, lines, keyframe, drafts, final).
- One adapter interface with Seedance (Higgsfield, OpenArt, direct API), Kling and LTX-2.5 local behind it.
- A prompt builder per model.
- Quotes and a budget gate.

**Phase 2: cast packs and board.**
- Pack builder: photo or library → 4 views + voice sample.
- Multi-reference keyframe generation: Qwen 2511 or Flux 2 Klein locally, plus a cloud image model.
- Vision QA on every keyframe.

**Phase 3: scene renders.**
Drafts, pick, finalize; continuity from the previous scene's last frame; a vision review of the drafts (identity, extra people, text, watermark).

**Phase 4: the cut.**
Join scenes, music bed with ducking, loudness, titles and subtitles, export.

**Phase 5: Scene Studio UI and Director autopilot.**
The four tabs, **Make film**, and Director abilities for every step (from the standing rule that every manual fix becomes something the Director can do).

**Phase 6: tidy up.**
The per-shot pipeline moves behind "Advanced" and gets no new features unless Scene Studio needs them.

## Decisions Hakon needs to make

1. **Phase 0 spending.** Choose one:
   - Top up Higgsfield: about 300 credits covers the test scene with drafts.
   - Use OpenArt credits: about 1,200–2,400 for Seedance 2.0.
   - Add a direct API key (BytePlus ModelArk or fal).
2. **A budget per film** once Phase 0 passes.

Sources: higgsfield.ai blog (ai-short-film-pipeline, script-to-ai-storyboard-shot-list); seed.bytedance.com Seedance 2.5 announcement;
blog.fal.ai Kling 3.0 guide; kling.ai Video 3.0 Omni guide; arxiv 2604.14148 (Seedance 2.0); Lightricks LTX-2 release (GlobeNewswire,
2026-01-06); lumalabs.ai Google Flow overview; mindstudio.ai and cometapi.com Seedance 2.5 pricing; primores.org AI video stack (June 2026).
