---
name: sound-fx
description: Add, level or fix sound effects in a "Run The Numbers Math" Short - effects on 3D scenes and animated cards, effects too loud over the narration or too quiet to hear, a missing or wrong sound, or a new sound from Epidemic Sound for the library. Use when the user says there is no sound, the sound is too loud or quiet, it overpowers the voice, or asks for sound effects on an animation.
---

# Sound effects

Free (Epidemic subscription, no credits). Rules: `.claude/skills/hyperframes/references/sound.md`
(few and exact; the peak one frame after the picture; rotate takes) and the workflow's "Sound" bullet.
The founder's rule: effects must be clearly heard but never overpower the dialogue.

## How levels work (don't hand-set volumes)
- Every cue has a **role** - hit, whoosh, swell, pop or tick - and `tools/sfx.py` sets its level from the
  voice's loudness (`ROLE_DB`), caps true peak and spiky sounds, and ducks effects under speech
  (pops and ticks lightly, the rest strongly). Files are measured once into `tools/sfx/levels.json`.
- After each render, `make_video.py` measures how far the voice stays above the effects while it speaks.
  It must be **6 dB or more**. Under that it prints `WARNING ... too close at <seconds>` and
  `cues there: <sound> at <time>`: trim that cue, not everything.
- Early levels of 8-12 dB under the voice were inaudible to the founder (2026-10-30): don't go back there.

## Where cues live
- **3D scenes:** the `<script type="application/json" id="sfx">` block in `episodes/<slug>/scenes/<name>.html`,
  one list per part: `{"sound": "boom_deep", "at": "dur-0.9", "role": "hit", "trim": -7, "len": 1.4}`.
  `at`/`until` may use `dur`, + - * / and min/max, and must follow the scene's own timing (keep a comment
  saying so). Options: `peak` (seconds into the file), `from`/`len` (cut the file), `until` (fade out there),
  `trim` (dB on top of the role).
- **Animated cards:** automatic in `tools/hf_card.py` (`card_sfx`): a tick while the number counts (-3 dB),
  a pop when it lands (pop_glass -2 dB), rotated by card. Change these only for a rule that fits every card.
- Sound edits don't re-render the picture (the cache key ignores the sfx block), so re-renders are quick.

## Fixing
1. "No sound / can't hear it": check the cue exists for that part and lands inside the scene, then raise
   with `trim` (+2 to +4) on that cue. Listen to that second of the final mp4.
2. "Too loud / drowns the voice": render, read `cues there:`, trim that cue -3 to -8 dB, or shorten a long tail
   with `len`. A hit right on a spoken word: move it to a pause if the picture allows, else trim.
3. Re-render: `.venv/bin/python tools/make_video.py render <slug> --cut <cut>`. Repeat until no WARNING.
4. `.venv/bin/python tools/qa_short.py <slug>` (loudness about -14 LUFS), then listen once.

## A new sound for the library
1. `.venv/bin/python tools/epidemic_voice.py sfx "deep impact"`: pick by length and title.
2. `.venv/bin/python tools/epidemic_voice.py sfx-get <ID> --out tools/sfx/<short_name>.mp3`
3. Add a row to `tools/sfx/SOURCES.md` (file, Epidemic id, title, use) and to the episode's `assets.csv`.
   `levels.json` updates itself on the next render.
