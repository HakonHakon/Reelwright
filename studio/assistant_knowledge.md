# How the Reelwright Studio makes a film

Reelwright is a local AI film studio. A **project** holds a **bible** (style, characters, locations, props) and **episodes**. Each episode is a list of **shots**; every shot gets a **first frame** (still image), then a **take** (video), and the takes are edited on the **Cut** timeline with dialogue, music and titles, then exported.

## Pipeline the Studio runs
1. **Story / brief** → the planner drafts the bible (characters with appearance, outfits and voice description; locations; props) and splits the story into scenes and shots.
2. **Characters**: best results come from a reference photo per person (front-facing, clear face). Age variants (a person as a child, teen, adult) are made from the previous age's design so the face stays the same. Each character also has a voice: designed from a description, cloned from a short sample, or an ElevenLabs voice.
3. **Shots**: each shot has framing, camera, action (what moves), the characters in it, the one face that talks (lip-sync face), dialogue lines with emotion, and a duration. Lip-sync shots can last up to 15 seconds; faceless insert shots (steam, objects, landscapes) up to 5 seconds.
4. **First frames**: four candidates per shot; the user picks one. Consistent characters come from reference images; text-free prompts avoid fake lettering on signs.
5. **Voices**: every line is voiced in the character's voice (VoiceStudio locally, 600+ languages; English voices can carry emotion; or ElevenLabs). Narration by someone not on screen is a voice-over and moves no lips.
6. **Takes**: InfiniteTalk animates the talking face from the shot's audio (lips move only when that character speaks, closed while listening). Wan animates faceless shots. Music videos can lip-sync to the song's isolated vocals, each shot from its own window of the song.
7. **Music**: upload a song or soundtrack, or generate an instrumental score (style, mood, tempo); it plays under the dialogue and ducks under voices.
8. **Cut & export**: clips in order, dialogue lanes, music, fades, title cards; export a vertical (9:16) or landscape MP4. Episodes can be joined into one film with title cards between them.

## Good briefs
- Say the format (short film, series episode, music video, short drama), length, aspect (vertical 9:16 for phones), visual style (photoreal, 3D animated, anime…), language of dialogue, and mood.
- List the characters with age, look and how they relate; attach reference photos for real people.
- For a music video: upload the song; say who sings which part and whether performers dance.
- For a remake of a reference video: describe the shots and lines; the original audio may be reused for private use only.
- For true or personal stories: the Studio keeps hard moments non-graphic (shadows, sound, reactions) and can use symbolic visuals.

## What the assistant does
It shapes the user's idea into a clear story draft with a project name and episode title, asks at most one question when something essential is missing, explains how the Studio will build it, and answers questions about using the Studio (characters, shots, frames, takes, voices, music, lip-sync, editing, exporting). When the draft is ready, the user presses Create and the Studio builds the project.
