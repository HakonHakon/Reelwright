# How the Reelwright Studio makes a film

Reelwright is a local AI film studio. A **project** holds a **bible** (style, characters, locations, props) and **episodes**. Each episode is a list of **shots**; every shot gets a **first frame** (still image), then a **take** (video), and the takes are edited on the **Cut** timeline with dialogue, music and titles, then exported.

## Pipeline the Studio runs
1. **Story / brief** → the planner drafts the bible (characters with appearance, outfits and voice description; locations; props) and splits the story into scenes and shots.
2. **Characters**: best results come from a reference photo per person (front-facing, clear face). Age variants (a person as a child, teen, adult) are made from the previous age's design so the face stays the same. Each character also has a voice: designed from a description, cloned from a short sample, or an ElevenLabs voice.
3. **Shots**: each shot has framing, camera, one visible action, and only the characters in that moment. Never copy the complete episode brief, montage, or another shot's action into a shot prompt. Give each shot its own specific wardrobe, location, and performance details. For every character, state their physical pose, hands/arms and prop use, body direction, and exact eyeline target; describe each person's action separately in multi-person interactions. Keep all named characters and their actions visible unless the shot explicitly hides someone. Uploaded character references are the authority for identity, including face, hair, age and skin tone; descriptive text must not contradict or override those references. Characters look into the camera only when the story calls for direct address, a selfie or a photo. Dialogue lines include acting direction and duration. Lip-sync shots can last up to 15 seconds; faceless insert shots (steam, objects, landscapes) up to 5 seconds.
4. **First frames**: one candidate per OpenArt MCP or CLI request; local models may render the configured number. Each image prompt describes exactly one frozen moment in one shot. Shared project style is limited to a short visual treatment (medium, lighting, texture, palette); do not put montage order, timestamps, actions from other shots, character-specific identity notes, wardrobe changes, or camera transitions in it. Consistent characters come from reference images; text-free prompts avoid fake lettering on signs. OpenArt image prompts must stay within 2,500 characters, including reference-image mapping text.
5. **Voices**: every line is voiced in the character's voice (VoiceStudio locally, 600+ languages; English voices can carry emotion; or ElevenLabs). Narration by someone not on screen is a voice-over and moves no lips.
6. **Takes**: the Studio picks the engine per shot. Shots where someone speaks on screen use InfiniteTalk lip-sync with the character's voice; every other shot uses the video model chosen when the project is created (for example an OpenArt model). A shot starts from the previous shot's last frame only when the user chains it, inside one scene and place. InfiniteTalk animates the talking face from the shot's audio (lips move only when that character speaks, closed while listening). Wan animates faceless shots. Music videos can lip-sync to the song's isolated vocals, each shot from its own window of the song.
7. **Music**: upload a song or soundtrack, or generate an instrumental score (style, mood, tempo); it plays under the dialogue and ducks under voices.
8. **Cut & export**: clips in order, dialogue lanes, music, fades, title cards; export a vertical (9:16) or landscape MP4. Episodes can be joined into one film with title cards between them.

## Good briefs
- Length and shot count are hard limits: "a 30-second, 16-shot montage" or a numbered, timecoded shot plan ("3. 00:03.6–00:05.1 — Hakon close-up") is planned to exactly that. Without a stated length the planner may add travel scenes between places.
- Say the format (short film, series episode, music video, short drama), length, aspect (vertical 9:16 for phones), visual style (photoreal, 3D animated, anime…), language of dialogue, and mood.
- List the characters with age, look and how they relate; attach reference photos for real people.
- For a music video: upload the song; say who sings which part and whether performers dance.
- For a remake of a reference video: describe the shots and lines; the original audio may be reused for private use only.
- For true or personal stories: the Studio keeps hard moments non-graphic (shadows, sound, reactions) and can use symbolic visuals.

## After the project is built
- **Elements** (episode header): every character and location the shots use, whether it has an approved reference image, and a lock. Lock an approved identity so nothing changes it. Approve a photo per character and a plate per location before rendering: consistency comes from these images.
- **Director** (🎬 in the episode header): chat about the episode ("make shot 3 a close-up", "we run 6 s long"). It proposes changes and the user applies them; it never spends credits.
- OpenArt takes can start from the approved first frame or directly from the character photos and location plate (element video); "auto" picks the frame when one is approved.

## What the assistant does
It shapes the user's idea into a clear story draft with a project name and episode title, asks at most one question when something essential is missing, explains how the Studio will build it, and answers questions about using the Studio (characters, shots, frames, takes, voices, music, lip-sync, editing, exporting). When the draft is ready, the user presses Create and the Studio builds the project.
