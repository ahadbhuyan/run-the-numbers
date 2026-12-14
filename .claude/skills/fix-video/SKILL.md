---
name: fix-video
description: Find and fix a problem the founder (or a viewer) sees or hears in a finished "Run The Numbers Math" Short - flicker or glitch, something growing and shrinking, an animation cut off or interrupted, a white flash, text or labels under the captions, wrong or missing sound, a picture that contradicts the line - then re-render, re-check and swap it if already uploaded. Use when the user reports anything wrong with a video.
---

# Fix a problem in a finished Short

Free: picture and sound fixes re-render without new voice credits. Spoken words can't change after upload
(the script fix gets a `<!-- uploaded audio says ...; fixed here -->` comment; see /channel-pulse).

## 1. Pin down WHERE before guessing WHAT
On 2026-10-30 the "small and big again and again" report was first fixed on the wrong thing (the 3D dot);
the real fault was the animated text card before it. So:
- If the report has no time, ask which moment ("around which line?") or find it: the segment list is in
  the script, the timings in `.tmp/episodes/<slug>/captions/voice_<cut>.srt`.
- Pull frames around it from the final mp4, every frame when it is about flicker:
  `ffmpeg -ss <t-1> -t 2 -i out/<cut>.mp4 -vf "fps=30,scale=180:-1,tile=10x6" -frames:v 1 sheet.jpg`, and Read it.
- `.venv/bin/python tools/qa_short.py <slug>` flags one-frame glitches with their seconds.
- Identify the piece: footage cut, still, animated card, or 3D scene (visuals.yaml lists them in order).

## 2. Known causes
| Symptom | Usual cause | Fix |
|---|---|---|
| Text pumps bigger/smaller every few frames | a card measured before its fonts/images loaded in one of the parallel renderers | `hf_card.py` waits for fonts and image decode (VERSION 3); same rule for any new HTML |
| One bright or odd frame at a cut | the footage clip's first or last frame (fade, flash) | move `start`/`end` in `cuts.yaml` by 0.1 s, delete that `footage/cut_*.mp4`, `clip_intake.py cuts <slug>` |
| Animation stops mid-motion | the scene is longer than its timing or the segment cuts it | end the scene on a moment (flash, landing, final number), time key moments from `dur`, or split with `scene:x/part@secs` |
| A 2D canvas scene pumps smaller every few frames | canvas zoom/alpha carried over between frames in one of the parallel renderers | reset `setTransform` and `globalAlpha` at the start of every frame (tunnel2d_v2, 2026-11-08) |
| Glow grows and shrinks | glow sprites piling up as the trail slows | depthTest false, fade trail glows by their distance to the head |
| Subject missing or cut off in a 3D scene | narrow lens plus a sideways camera move | `hf_scene.py <slug> <scene> --seconds N --at ...` and reframe (see /scene-3d) |
| Label or number unreadable | low contrast on a busy background (HyperFrames `check` fails under 3:1) | dark panel behind the text |
| No sound / sound too loud | level or timing of a cue | /sound-fx |
| A clip contradicts the line | wrong footage for that segment | change that marker's list in visuals.yaml |
| Slow start / dull opening | one still held for the whole first sentence | a moving shot or 3D scene of the payoff first, then calm cuts every 3-5 s (workflow "Calm cuts"; fast 1.5-2.5 s cuts kept fewer viewers and felt gimmicky); new clips from the source video via `cuts.yaml` |

## 3. Fix at the source, never in .tmp
Templates in `episodes/<slug>/scenes/`, cuts in `cuts.yaml`, visuals in `visuals.yaml`, shared logic in
`tools/`. A fix in shared code gets a test, and a line in the workflow's "Known quirks".

## 4. Re-render and prove it
1. `.venv/bin/python tools/make_video.py render <slug> --cut <cut>`: no WARNING (sound clearance 6+ dB).
2. `qa_short.py <slug>`: PASS, no glitches. Pull the same frames again and compare with before.
3. Tell the founder the second to look at, and open the file for them.

## 5. Already uploaded?
- Still queued: nothing to do; the queue uploads the file as it is at upload time.
- Uploaded (private/scheduled or live): needs the founder's OK, then /uploads "swap" (hold, then
  `upload --replaces`). A live video with views is usually better left alone: ask.
