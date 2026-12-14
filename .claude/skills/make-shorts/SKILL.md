---
name: make-shorts
description: Produce and publish the next batch of 3 "Run The Numbers Math" Shorts autonomously in the Shorts-only phase - topic and vidIQ check, sourced numbers, scripts, tense check and cold proofread, Higgsfield clips, NASA images, Epidemic voice and music, render, video checks, public upload with the AI label. Use when the user asks for the next Shorts, a new batch, or "make and upload Shorts".
---

# Make a Shorts batch (autonomous)

`workflows/make_whatif_episode.md` is the source of truth (see "Current phase: Shorts only").
This skill is the run order, the budget and the hand-off rules for one batch of 3 Shorts.
Worked examples: `episodes/sun-shorts/` (newest) and `episodes/apophis-shorts/`.

## Budget and stop rules (the founder approved running without stopping inside these)
- **Higgsfield (lean format from batch 4):** 1 clip per Short, for the opening shot, so 3 clips
  (52.5 credits) per batch plus at most 2 redos. Fill the rest of each Short with NASA stills and
  video, cards, and the batch's other clips (never another Short's opener as an opener). Check
  `balance` first; if fewer than 200 credits would be left afterwards, use NASA openers instead.
  Go back to 2 clips a Short only if `/channel-audit` shows lean Shorts clearly losing viewers.
- **Zero-credit format** (Higgsfield under about 200 credits): no new clips. Real NASA footage opens
  every Short; cut clean vertical clips with `tools/clip_intake.py cuts <slug>` from
  `episodes/<slug>/cuts.yaml`, and reuse earlier paid clips mid-Short only. Details in the workflow's
  "Zero-credit format". Worked example: `episodes/earth-physics-shorts/`.
- **vidIQ:** at most 25 credits per batch. Check the balance first (free).
- **Epidemic voice:** about 1 credit per character; a batch is about 1.5K.
- **Retries:** a transient error (network reset, Higgsfield "preset recommended", false "out of
  credits") gets one automatic retry. Anything else, or a second failure, means stop that item,
  finish the rest and report it. CLAUDE.md: no repeated paid runs without asking.
- **Language gate is never skipped:** whatif_calc clean, then `/proofread` PASS, then voice.

## Hand-offs (keep this context lean)
Give these to `general-purpose` subagents with self-contained briefs. Each returns a short report
and edits no files:
- vidIQ angle and title check (hard credit cap in the brief, read-only tools only)
- sourcing the numbers (each value: number, unit, source URL, exact quote)
- the cold proofread (`/proofread`)
Run the first two in parallel. Fill-in briefs for both are in `briefs.md` next to this file.

## Run order
1. **Pulse:** run `/channel-pulse` first. Fix anything a viewer caught before making more.
2. **Topic:** take the next item from the workflow's queue, or a stronger one from the
   `tools/yt_research.py` scan. Pick 3 angles with one computable number each. vidIQ agent:
   outliers plus title scores (aim for 80+).
3. **Numbers:** sourcing agent, then write `episodes/<slug>-shorts/episode.yaml` (copy the newest
   batch). YAML exponents need a sign (`5.9722e+24`). Give results a `symbol:` so cards don't
   show raw keys. Add crosschecks where a source gives the answer directly.
4. **Scripts:** `short1.md` to `short3.md`, one beat each, 30-45 s (or 60-90 s, 3-4 beats, for the
   physics test batches: see the workflow's "60–90 s physics test"), with the time anchor
   `<!-- time: today YYYY-MM-DD; <event> <date> = FUTURE|PAST -->`. Follow the workflow's "Opening line"
   rules: payoff first in 10 words or fewer, no date or long "If ... had" opener, first shot shows the event.
   Then descriptions and `upload_shortN.yaml` (`privacy: private` + `publish_at` slot, `ai_disclosure: true`,
   `category: 28`, title ends `#shorts`).
5. **Check:** `whatif_calc.py` clean, `make_video.py plan <slug> --cut shortN` for each cut, then
   `/proofread` until PASS.
6. **Visuals:** Higgsfield `generate_video_batch` for the 3 openers only (kling3_0, pro, sound off, 10 s, 9:16), with the
   jagged-asteroid and no-logo prompt rules from the workflow. After `jobs_wait`, write
   `.tmp/episodes/<slug>/higgsfield/clips.json` (`{"v1": {"job", "url", "title"}}`) and run
   `tools/clip_intake.py clips <slug>`: it downloads with timeouts, logs `assets.csv` and saves
   `clips_sheet.jpg`. Look at the sheet. NASA stills: `tools/nasa_fetch.py --media image --pick`
   (numbered picks refuse to run without `--media`), then `tools/clip_intake.py footage <slug>`
   (shrinks big stills, saves `footage_sheet.jpg`). Music: `tools/epidemic_voice.py music` to search,
   then `tools/clip_intake.py music <slug> <id> --title "..."` (downloads and logs;
   `music_<cut>` in visuals.yaml gives one Short its own track). Write `visuals.yaml` with
   `card_style: doc` (gold number counts up, formula on a taped paper note; free, cached).
   **Calm cuts:** one moving shot every 4-6 s, none under 4 s, payoff picture from the first frame; no `@secs`
   fast caps (workflow "Calm cuts"; founder 2026-11-08: fast cuts look bad). Keep numbers on the picture as
   counters or labels in the scenes; at most 2 cut-away cards per Short.
   **Documentary scenes (from 2026-11-08, replaces 2D):** one per Short, in the workflow's "Documentary style":
   NASA prints on graph paper, red marker annotations, map zooms to real places, drawn-to-scale comparisons,
   gold numbers, the tiny astronaut for "you". Copy `earth-physics-shorts/scenes/doc_tunnel.html` (through
   `hf_scene.py`). Hard cuts, payoff in the first frame. Marker, paper and tape sounds are in `tools/sfx/`.
   No new Three.js scenes. `/scene-3d` still holds the truth rules, framing, sound cues and `hf_scene.py --at`
   quick looks; skip its 3D parts.
   Cards get their sounds automatically. Free.
7. **Make:** `make_video.py all <slug> --cut shortN` for each cut. It prints how far the voice stays above the
   sound effects; under 6 dB it warns with the seconds: trim that cue (`"trim": -4`) and re-render. Picture-only fixes use `render`
   (no voice credits). If it prints `WARNING: animated card ... failed`, the still was used: fix and
   re-render (`npx hyperframes doctor` first).
8. **Check each video:** `.venv/bin/python tools/qa_short.py <slug>` (add `--target 60-90` for 60-90 s
   batches). Every FAIL must be fixed.
   Then open each `qa/<cut>_sheet.jpg` and look: captions present to the end, cards readable, no
   logos, no clip that contradicts the line. For documentary scenes, grab frames across the scene and check
   that labels and numbers land on the words that name them, look at 20+ consecutive frames of any
   moving glow (size flicker hides between sheet frames), and listen for the sounds.
9. **Upload:** `tools/youtube_upload.py upload .tmp/episodes/<slug>/out/shortN.mp4
   episodes/<slug>/upload_shortN.yaml --slot next` (`--dry-run` first), time-sensitive Short first.
   `--slot next` picks the next 15:00/19:00/23:00 UTC slot at least 4 h from every other video and
   writes it into the yaml. Over 6 uploads in 24 h, or if YouTube says `uploadLimitExceeded`, the
   upload is queued (exit 3): run `.venv/bin/python tools/youtube_upload.py queue start` (detached,
   keeps the Mac awake, survives Claude Code restarts; log in `.tmp/upload_queue.log`). Never start
   `queue run --wait` as a Claude background job: it dies when the session restarts. `queue list`
   says whether the runner is alive. Confirm each upload is scheduled and processed.
10. **Wrap up:** check `assets.csv` and `uploads.csv`, run
    `.venv/bin/python tools/organize_videos.py` (copies the new videos into `videos/Shorts/` for the
    founder to browse; a queued upload lands there on the next run once it's in `uploads.csv`), run the
    fast tests, add the links and the credits spent to the project memory, and update the workflow's
    topic queue. Commit only if the founder asks.

## Final report to the founder
Lead with the links. Then what the proofreader caught, credits spent and left (Higgsfield,
vidIQ, Epidemic), any warnings (length, caption notes), and anything skipped or retried.
