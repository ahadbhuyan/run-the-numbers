---
name: scene-3d
description: Build a 3D explainer scene (Three.js, rendered by HyperFrames) with sound effects for a "Run The Numbers Math" Short, put it in the video, and check it - or add 3D scenes to Shorts that are already made or already uploaded (swap the uploaded copy). Use when the user asks for a 3D animation, a 3D scene, "make it 3D", sound effects on an animation, or to upgrade or swap existing Shorts with 3D scenes.
---

# 3D scene for a Short (with sound)

Free: no Higgsfield, voice or vidIQ credits. A scene is one HTML file per Short,
`episodes/<slug>/scenes/<name>.html`, drawn from time alone and rendered at the exact length of its
segment by `tools/hf_scene.py`. Workflow: "3D explainer scenes" and "Sound" in
`workflows/make_whatif_episode.md`. Use the `/threejs-*` skills for Three.js questions.

Worked examples (copy the nearest one, don't start blank):
- `earth-physics-shorts/scenes/tunnel.html`: cutaway of Earth, 3 parts, a clock, a moving glow with trail
- `moon-crater-shorts/scenes/laser.html`: two bodies at true scale with a long lens, a real-time pulse and clock
- `moon-crater-shorts/scenes/crater.html`: ground that deforms (polar grid), fireball, dust, a ball-count part
- `space-impacts-shorts/scenes/dart.html`: chase camera at real speed, impact flash and debris cone
- `space-impacts-shorts/scenes/bennu.html`: approach with time sped up (said on screen), camera brakes
- `space-impacts-shorts/scenes/sl9.html`: textured planet, repeated hits with counters, a size comparison

## 1. Pick the beat
- One scene per Short (1-2 parts), on a line where moving geometry explains better than footage:
  a speed, a size comparison, a path, a count. Replace a reused AI clip or a repeated still first;
  keep real NASA openers and real NASA footage of the event.
- Time it from `.tmp/episodes/<slug>/captions/voice_<cut>.srt`. In visuals.yaml:
  `n8: [scene:sl9/hits]` (the scene takes the whole segment), `n2: [footage/a.jpg, scene:laser]`
  (the still goes first, the scene fills the rest), `card:x: [scene:crater/ratio]` (after the card),
  `scene:name/part@3.0` (plays 3 s, the next items fill the rest).
- When a scene follows a still, time its key moment from the end (`dur - 3.25`), so it lands on the word.

## 2. Truth rules (non-negotiable)
- Every number on screen comes from `SC.numbers` (numbers.json), never typed in.
- "True scale" only where it is: sizes and distances from numbers or a cited source in the header comment.
- Real speed where it fits; otherwise put "Time sped up" on screen. Made-up shapes are called stand-ins
  in the header comment and in the description.
- New textures: public domain only (NASA), into `tools/textures/` with a line in `SOURCES.md`.
- Add a credit line to the description ("The 3D ... is our own animation, ..."), then `/proofread` it.

## 3. Build
- Keep the contract from the `tools/hf_scene.py` docstring: `__DURATION__`, `/*__SCENE__*/null`,
  `data-no-timeline`, the hf-seek listener, `buildReady.scene`, local assets only.
- Frame for a 1080x1920 Short: keep everything important above y 1250 (captions live below).
  `camera.setViewOffset(W, H, 0, 200, W, H)` moves the whole picture up 200 px. Clamp DOM labels
  inside the frame.
- Glow sprites: additive, `depthTest: false`, `fog: false`; size them in pixels with a `pxScale` helper so
  they read the same at any depth. Trails: many sprites a few ms apart, or they look like beads.
- Round things on a grid (craters, scars) need a polar grid or a decal, or the edge stair-steps.
- Narrow lenses: a small sideways camera move pushes the subject out of frame; check after each change.
- End on a moment (a flash, a landing, a final number), never mid-motion.

## 4. Look while you build (seconds, no render)
`.venv/bin/python tools/hf_scene.py <slug> <name>/<part> --seconds <segment length> --at 0.3,1.5,3,4.5`
then Read `.tmp/episodes/<slug>/scenes_anim/<name>-<part>.snap.jpg`. Repeat until every frame is clear:
subject in frame and big enough, nothing washed out, labels readable, nothing under the captions.

## 5. Sound
A `<script type="application/json" id="sfx">` block, one list per part. Each cue needs a role
(hit, whoosh, swell, pop, tick): levels, ducking under the voice and the true-peak cap are automatic
(`tools/sfx.py`). Times may use `dur`; they must follow the scene's own timing (say so in a comment).
Levels, clearance warnings and new library sounds: /sound-fx. Few, exact sounds: one hit per impact, a whoosh into it, a pop when a label or number lands, a tick
while a counter runs. Sounds in `tools/sfx/` (`SOURCES.md`); more from Epidemic with
`tools/epidemic_voice.py sfx "term"` and `sfx-get` (subscription, no credits), logged in assets.csv.

## 6. Render and check
1. `.venv/bin/python tools/make_video.py render <slug> --cut <cut>` (picture and mix only, no voice credits).
   If it prints a clearance WARNING, trim (`"trim": -3`) the cue it names and render again.
2. `.venv/bin/python tools/qa_short.py <slug>`: every FAIL fixed (glitch check included).
3. Pull 20+ frames across each scene from the final mp4 and look; listen to the scene once.

## 7. Swap a Short that is already scheduled on YouTube (details: /uploads; problems in a finished video: /fix-video)
YouTube can't replace a video's file. Ask the founder first (it deletes the old upload), then:
1. `youtube_upload.py publish <old_id> --ai yes --hold`: off the schedule, still private, so it can't go
   live while the new one waits.
2. `youtube_upload.py upload <new.mp4> <upload_shortN.yaml> --slot next --replaces <old_id>`: the old
   video is deleted only after the new upload works (now, or later from the queue: start it with
   `queue start`). `--now` skips our own daily cap for one urgent upload (YouTube may still refuse).
3. `queue list`, then `sync-log` and `organize_videos.py` once uploads are done.
