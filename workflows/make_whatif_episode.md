# Workflow: make a "what if" episode

**Objective:** Shorts (and, later, long videos) for **Run The Numbers Math** (@runthenumbersmath).
- Every number is computed by Python and checked by a human.
- Every clip is licensed and logged.
- Production is automated from script to scheduled upload.

**Who does what:** Claude drafts, generates and runs every tool. **The founder** does the parts marked **(founder)**.

The `/make-episode` and `/make-shorts` skills point here. This file is the single source of truth.
Old styles, test results and the topic log are kept privately and are not part of this repo.

**Folders:**
- `episodes/<slug>/`: hand-written inputs (kept in git): `episode.yaml`, `short1.md` …, `visuals.yaml`, `cuts.yaml`, `assets.csv`, descriptions, `upload*.yaml`, `uploads.csv`.
- `.tmp/episodes/<slug>/`: everything regenerable: `numbers.json`, `factcheck.md`, `sources.md`, `cards/`, `footage/`, `higgsfield/`, `music/`, `voice_audio/`, `build/`, `captions/`, `out/`.

**Worked examples:** `episodes/apophis-shorts/` (Shorts batch), `episodes/asteroid-yr4-moon/` (long video). Copy their files. All commands run from the workspace root with `.venv/bin/python`.

---

## Current phase: Shorts only (from 2026-10-27, founder's decision)
Long videos are paused until the founder says otherwise.
- **Batch = one topic folder with 3–4 Shorts:** `episodes/<topic>-shorts/`. No `script.md`, no thumbnail.
- **Run a batch with `/make-shorts`** (run order, credit caps, retry rules). Start each batch with `/channel-pulse`.
- **Topics:** from step 1. Done so far: see `ls episodes/`. Unused ideas: Tambora 1815 (year without a summer), Pinatubo cooling Earth, Earth with no Moon / twice as big / with rings / with no tilt, "how long would it take" scale math, the "...and couldn't stop" title, "Earth's story as one day" clock.
- **Higgsfield cancelled (founder, 2026-11-12):** use the zero-credit format below for every batch. The lean format is kept for the record.
- **Lean format (from batch 4):** one beat, 30–45 s, **1 new Higgsfield clip (9:16) for the opening shot**; the rest is NASA stills and video, math cards and reused clips (never another Short's opener as its own opener). About 17.5 credits a Short.
- **Zero-credit format (from 2026-10-30; founder approved):** use when Higgsfield is under about 200 credits. No new Higgsfield clips.
  - **Topic first:** pick topics where NASA has strong real footage of the event. The footage decides the topic.
  - **Opener:** real NASA video or a tight still. Cut vertical clips that crop out captions, dates and logos: list them in `episodes/<slug>/cuts.yaml`, run `tools/clip_intake.py cuts <slug>` (1080x1920, logged with credit, `cuts_sheet.jpg`). Check the sheet for faded dates and "Artist Rendering" labels. To find clean seconds, make a 1 fps center-crop sheet with ffmpeg first.
  - **Mid-Short:** the same cuts, stills, animated cards and old paid clips (`src: ../<old-slug>/higgsfield/vN.mp4`; never as an opener). Keep the AI-visuals line in the description when any old clip is used.
  - **Downloads:** add `--max-mb 300` to `nasa_fetch.py` for huge videos. For multi-GB videos, find the seconds on a preview, then `ffmpeg -ss <t> -t <dur> -i "<~large url>" -an -c:v libx264 -crf 18 footage/ev_<name>.mp4` and log it in `assets.csv` with the ~large URL.
  - **NASA visualization site (svs.gsfc.nasa.gov):** use an item only when its "Please give credit for this item to" line names only NASA. Download with curl, log it by hand in `assets.csv` (source "NASA Scientific Visualization Studio", page URL, file URL, exact credit, NASA licence text) before `clip_intake.py cuts`, and credit it the same way in the description.
  - **Earth turning:** build it from a day of DSCOVR EPIC images (`https://epic.gsfc.nasa.gov/api/natural/date/YYYY-MM-DD`, then `.../archive/natural/YYYY/MM/DD/jpg/<image>.jpg`), then `ffmpeg -r 2.2 -pattern_type glob -i 'epic/*.jpg' -vf "scale=1040:1040,pad=1080:1920:20:240:black,minterpolate=fps=30:mi_mode=mci:mc_mode=aobmc:vsbmc=1,format=yuv420p"`. Credit "NASA EPIC Team". Example: `episodes/earth-physics-shorts/`.
- **Length:** 30–45 s is the default. 60–90 s is allowed (read 2026-11-05: length didn't hurt). Check with `qa_short.py <slug> --target 60-90`.
- **Competitor audits:** `/competitor-audit`. Findings are proposals until the founder approves.

### Documentary style (from 2026-11-08, founder approved; the current look)
Real NASA photos as white-bordered prints taped on graph paper, black film-grain background, dark grade, big gold serif numbers (Playfair Display), hard cuts, payoff picture from the first frame.
- **Annotate like a field notebook:** red marker strokes (a line, circle, cross-out, short handwritten tag), drawn in as the voice names each thing.
- **Places:** zoom into the Blue Marble map to the real spot, then a taped tag.
- **Size:** draw it to scale next to something familiar, then land the share as a big gold number.
- **People:** the tiny orange astronaut (from `tunnel2d_v2`) stands in for "you".
- **Cards:** `card_style: doc` (gold number counts up, formula on a taped note). Try on an old Short: `make_video.py render <slug> --cut shortN --card-style doc`.
- **Sound:** marker, paper and tape for drawing (`tools/sfx/marker_short`, `marker_long`, `paper_rustle`, `tape_rip`), a boom on hard cuts, a whoosh on moves.
- **Reference:** `earth-physics-shorts/scenes/doc_tunnel.html`.
- **Learned:** a card always plays first in its slot, so if a picture must land on a word *before* the number, make that line a scene. Still photos zoom with sub-pixel frames (`make_video.still_frames`). Close the video player before a re-render and give each test version a new filename.

### Scenes (rules that apply to every scene, rendered by `tools/hf_scene.py`)
- **Where:** on the line where a picture explains more than footage would. In visuals.yaml: `n9: [scene:tunnel/open]`, or after a card `card:x: [scene:tunnel/real]`. One template can have parts (`/open`, `/real`).
- **Template:** `episodes/<slug>/scenes/<name>.html` (contract at the top of `hf_scene.py`). Draw from `hf-seek` time only, seeded randomness. Scale timings to `SCENE.duration`; every on-screen number comes from `SCENE.numbers`, never typed in. Keep everything inside y 200–1240, clear of the captions.
- **Canvas scenes:** start every frame with `x.setTransform(1,0,0,1,0,0); x.globalAlpha = 1;` (parallel rendering leaked a zoom between frames, 2026-11-08).
- **Physics must be right:** simulate it and check the simulation reproduces the sourced number before animating. Real sizes where sizes are shown.
- **Sound:** every effect has a cause on screen, peaks one frame after its picture, rotates takes, few and exact. Each scene lists cues in its `sfx` block with a **role** (`hit`, `whoosh`, `swell`, `pop`, `tick`), not a volume; `tools/sfx.py` sets levels and dips effects under the voice. **After every render `make_video.py` prints how far the voice stays above the effects; it must be 6 dB or more.** If it warns, give that cue `"trim": -4` or move it into a pause. New sounds: `epidemic_voice.py sfx "term"`, then `sfx-get ID --out tools/sfx/NAME.mp3`, a row in `tools/sfx/SOURCES.md` and the episode's `assets.csv`.
- **End on a moment, not mid-motion.** Finish the motion or end on a beat; if the voice tells the rest later, show it: `card:x: [scene:tunnel/past@3.0, footage/...]`. Time parts from `captions/voice_<cut>.srt`.
- **Check:** `tools/hf_scene.py <slug> <name>/<part> --seconds N` (MP4 + 6-frame sheet), then look at the rendered Short's frames around the scene. Log textures in `assets.csv` and credit the animation in the description.

### Rules in this phase
- **Gates:** the founder approved making and publishing Shorts without stopping (2026-10-27). Claude still checks every clip and frame.
- **Language gate is never skipped:** whatif_calc clean (including tense), then the step 3b proofreader says PASS, then voice.
- **Space out the Shorts.** Never two Shorts public within 4 hours. Don't judge a Short before 48 h. Upload a whole batch at once as `privacy: private` with `ai_disclosure: true`; `youtube_upload.py upload ... --slot next` picks the next free slot out of **15:00Z, 19:00Z, 23:00Z** across every `uploads.csv`.
- **Checkpoint:** when a Short clearly beats the rest (about 10K+ views), make the long version of that topic (mostly NASA images, cards and the Shorts' clips, 4–6 new clips, about 70–105 credits).

---

## Gates: Claude stops and asks the founder
1. **Before spending Higgsfield credits.** Show the shot list, the cost and the current `balance`.
2. **Before recording the voice.** The script must have had the authorship pass (step 4).
3. **Before upload.** Uploads go up `private` with a `publish_at` time.

Re-running anything paid after a failure (Higgsfield or Epidemic voice) also needs the founder's OK.

---

## 1. Topic (founder + Claude, ~30 min)
- Pick a "what if" whose answer is a number you can compute. A real event in the news gives the best hook.
- See what pulls views (free, ~100 API units per phrase of 10,000/day):
  `.venv/bin/python tools/yt_research.py scan --queries .tmp/research/queries.txt --out .tmp/research/scan_<date>.csv`, then `report <csv> --kind long|short`. Rank by **outlier** (views ÷ channel subs).
- Look at the top 3–5 videos on the topic. The thing they got wrong, skipped, or didn't show the math for is the angle.
- vidIQ only for keyword volume on final titles (its calls can cost credits).
- Pick a slug and create `episodes/<slug>/`.

## 2. Numbers (Claude drafts, ~1 h)
`episodes/<slug>/episode.yaml`:
- `assumptions:` each with `value`, `unit`, `source` URL (optional `symbol:`, `label:`, `display_unit:`).
- `results:` each with a `formula` (allowed: `+ - * / **`, `pi`, `sqrt`, `exp`, `log`, `sin`, `cos`, `min`, `max`).
- **Headline results** (get a card): `headline: true`, `title`, `assumptions:` (plain-English list), `crosscheck:` (value, unit, URL) or `crosscheck: {none: "<why>"}`.
- `literal:` years and counts in the script, e.g. `{value: 1969, kind: year}`. `terms:` names with digits. `pronounce:` how the voice says them.

Run `tools/whatif_calc.py episodes/<slug>/episode.yaml`:
- **Exit 1** names the yaml key at fault. Fix and rerun.
- **Cross-check warning** (more than ±25% off): find out why. Never widen `tolerance:` to silence it.

## 3. Script draft (Claude)
- Shorts (`short1.md` …): one beat each. Long video (`script.md`): 1,300–1,450 words (8.5–9.5 min, allows mid-rolls); each `# Heading` becomes a chapter.
- Every spoken line sits under a visual marker: `[Shot s1: …]` Higgsfield (s1 hero, x1 B-roll, v1 in Shorts), `[NASA n1: …]`, `[Card: result_key]` (headline results only).
- **Never type a number.** Write `{{key}}` (or `.number`, `.metric`, `.spoken`). whatif_calc flags bare digits and number words ("one" and "half" are allowed).
- `<!-- comments -->` and `[stage notes]` aren't spoken. Make no claim about the channel that isn't true.

### Opening line
95%+ of Shorts views come from the feed, where people stay or swipe in the first second or two.
- **Pick topics where something in space hits or passes something.** Audit 2026-11-08: impact Shorts pushed 10 of 15, others 5 of 17. Batch 10 (3 impacts) all stalled, so an impact topic alone doesn't guarantee a push.
- **Open with a concrete claim and a number in the first line.** The 4 best openers all had one (68–73% stayed); the 4 worst had none (36–42%).
- **A date first is fine when the event is real and near.**
- **Avoid a long "If … had …" clause or a bare label** ("Apophis versus the dinosaur asteroid" kept 36%, the worst). No "Did you know" frame.
- The first shot shows the event itself, not a setup shot.
- **Calm cuts, about one shot every 4–6 s** (founder 2026-11-08: fast cuts look gimmicky). Payoff picture from the first frame; no shot under 4 s, none still over ~8 s. Check: `ffmpeg -t 15 -i out/<cut>.mp4 -vf "select='gt(scene,0.08)',showinfo" -f null -` (count the cuts, ignore a scene's own motion).
- **Keep the number on the picture:** a running counter or pinned label over the moving picture. Cut-away cards only for a number with no picture; at most 2 cards per Short.

### Tense and grammar
- **Anchor every script in time:** `<!-- time: today YYYY-MM-DD; <event> <date> = FUTURE|PAST -->` under the first heading (today = upload date).
- **Future events:** "will pass", "won't hit". "What if it doesn't miss?"; consequences use "would".
- **Past events:** past verbs. "What if it had hit?"; consequences use "would have".
- **Never mix the two in one question** (not "what if it didn't miss" for 2029). Stay in one mode per stretch.
- **Titles, headings and descriptions follow the same rules.**
- Agreement and plain speech: no sentence a person wouldn't say aloud, no dangling "it" with two objects in play.
- **whatif_calc blocks on:** a future `{{year}}` sentence without will/'ll/won't/would, and a future-event "what if" line using didn't/had/was. A checked, correct line can carry `<!-- tense-ok: reason -->`.
- Rerun until clean, then `tools/make_video.py plan <slug>` (and `--cut shortN`): free, prints segments, characters and minutes.

### 3b. Language check by a fresh proofreader agent (Claude, required, free)
Runs before any voice is recorded.
- Spawn one fresh `general-purpose` subagent with no session context.
- Give it the rendered scripts in `.tmp/episodes/<slug>/`, the titles from `upload_short*.yaml`, each description's first line, today's date and each event's date.
- Prompt: the fill-in brief in `.claude/skills/proofread/SKILL.md` (`/proofread`). It ends with PASS or FAIL.
- Fix every error, rerun whatif_calc, rerun the agent until PASS.

## 4. Authorship pass (founder, required)
Defence against YouTube's inauthentic-content policy. Never skip it.
- Write the hook and one "my take" line per beat in your own words. Read aloud; rewrite anything you wouldn't say.
- No voice until this is done (gate 2).

## 5. Fact-check gate (founder)
- Rerun whatif_calc, open `.tmp/episodes/<slug>/factcheck.md`, open every source URL, read every cross-check row, tick the checklist.
- After any value change, rerun whatif_calc and redo this step (the inputs hash shows a stale report).

## 6. Visuals (Claude)
**NASA images (free):** `tools/nasa_fetch.py "<words>" --episode <slug> --media image`, then `--pick 1,4`. Third-party items are skipped automatically; each download is logged in `assets.csv`. Reject anything with a visible NASA/ESA logo or insignia.

**Higgsfield clips (paid, gate 1):**
- `generate_video_batch`, `kling3_0`, `mode: pro`, `sound: off`, `duration: 10`. Shorts: `9:16`, prompt starts "Vertical framing:"; long: `16:9`.
- Prompt: subject, action, camera move, then "Cinematic scientific visualization, slightly stylized, high contrast, subtle film grain, no text." Add "no people"/"no logos, no flags" where needed; state exact counts ("exactly one Earth and one Moon in frame").
- At most 12 per batch. "Preset recommended": resubmit with `declined_preset_id`. "Out of credits" while credits remain: wait and resubmit.
- Wait with `jobs_wait`, write `.tmp/episodes/<slug>/higgsfield/clips.json`, run `tools/clip_intake.py clips <slug>` (downloads, logs, saves `clips_sheet.jpg`). Look at the sheet; a redo needs gate 1 again.
- AI shots of events that didn't happen are allowed but always disclosed: `ai_disclosure: true` and the credit line "Some visuals are AI-generated illustrations (Higgsfield) of events that did not happen".

**`visuals.yaml`:** maps each marker to files under `.tmp/episodes/<slug>/`; extra files play when a segment runs long (give long segments 2–4, never the same image twice in a row). Cards hold up to 8 s; `card:<key>: [...]` sets what follows.
- `card_style: animated` (`tools/hf_card.py`): the number counts up, then metric, formula and assumptions. Preview: `tools/hf_card.py <slug> <key> --seconds 7`. On failure the build prints `WARNING: animated card <key> failed` and uses the still: fix and re-render. Long videos use still cards.
- `voice:` Mike, `f6d3eba5-2c38-49dc-8fa4-a27b4fb5eb2a` (same narrator every episode). `music:` 2 tracks (long), `music_short:` 1 track, `music_<cut>` for one Short's own track.

**Music (free on Epidemic Pro):** `tools/epidemic_voice.py music "<mood>" --min 180`, then `music-get <id> --out .tmp/episodes/<slug>/music/<name>.mp3`. Log each in `assets.csv`. The channel is on Epidemic's Safelist.

## 7. Voice, render and captions (Claude)
```
tools/make_video.py all <slug> --cut short1     # each Short
tools/make_video.py all <slug>                  # long video
```
- Voice per segment (~1 credit per character, cached per line), visuals, music ducked under the voice, −14 LUFS, captions (Shorts get them burned in, numbers in brand orange).
- Picture-only fixes: `render` instead of `all` (no voice credits).
- Outputs in `.tmp/episodes/<slug>/out/`: `shortN.mp4`, `script.mp4`, `script.srt`, `script.chapters.txt`.
- **Caption review:** on `captions need review`, open `captions/voice_<cut>.review.txt`. **BLOCKING** = a number in the audio doesn't match the script: fix it, or after listening `make_captions.py <stem> <script> --accept <id>`. **NOTES** = wording; scan them.
- **Check before upload:** `tools/qa_short.py <slug>`; fix every FAIL and look at each `qa/<cut>_sheet.jpg`. Look at frames for logos, repeats and cut-off cards; captions run to the end; about −14 LUFS.

## 8. Thumbnail (long video only)
- Background: `generate_image`, `gpt_image_2_5`, high, `2k`, `16:9`, `count: 2`; subject on the RIGHT, "The LEFT 45% of the frame is mostly clean deep black space … No text, no letters, no logos, no watermark."
- Text: `tools/make_thumbnail.py <bg.png> --out episodes/<slug>/thumbnail.jpg --line "IT ALMOST/small" --line "HIT THE" --line "MOON/yellow" --tag "<number>" --preview .tmp/episodes/<slug>/thumb/preview_small.jpg`. It must read at phone size.

## 9. Descriptions and upload files (Claude)
- **Shorts** (`description_shortN.md`): a hook, 2–3 key sources, the AI and music credit line, `#shorts`.
- **Long** (`description.md`, copy episode 1's): hook, what we computed, "Every number in this video is computed in Python from the sources below. Spot a mistake? Tell us in the comments.", chapters (first 0:00, at least 3), SOURCES (`sources.md`), CREDITS (NASA images + "NASA does not endorse this channel", AI visuals line, "Narration: AI voice (Epidemic Sound)", music), 3 hashtags.
- **`upload*.yaml`:** `title` (Shorts end with `#shorts`), `description_file`, `tags`, `category: 28`, `privacy: private`, `publish_at` or `--slot next`, `ai_disclosure: true`, `thumbnail` (long only).

## 10. Upload (Claude, gate 3)
```
tools/youtube_upload.py upload .tmp/episodes/<slug>/out/short1.mp4 episodes/<slug>/upload_short1.yaml --slot next
tools/youtube_upload.py upload .tmp/episodes/<slug>/out/script.mp4 episodes/<slug>/upload.yaml --dry-run
tools/youtube_upload.py captions <long_video_id> .tmp/episodes/<slug>/out/script.srt
```
- Each upload is logged in `episodes/<slug>/uploads.csv`.
- After every batch: `tools/organize_videos.py` copies uploads into `videos/Shorts/` or `videos/Long videos/` with `videos/index.csv` (never deletes; lists renamed files as STALE).
- **Swap a scheduled upload:** `publish <id> --ai yes --hold`, then `upload <new.mp4> <yaml> --slot next --replaces <id>` (the old one is deleted only after the new one works). Restart `queue start` after changing the uploader.
- **Publish now / move the date:** `publish <id> --ai yes [--at <ISO time>]`. Always pass `--ai`; leaving it out clears the AI label.
- **Replace a thumbnail:** `thumbnail <id> <jpg>`. **Fix a live title or description:** edit the yaml, then `update <id> <yaml>`.
- After upload: check `assets.csv` covers every clip, image and track; update project memory with links and credits spent; commit only when the founder asks.

---

## Costs
| Item | Cost |
|---|---|
| Higgsfield video (Kling 3.0 pro, 10 s) | 17.5 credits |
| Higgsfield thumbnail background | 2.75 credits |
| Epidemic voice | ≈1 credit per character (250k a month, shared with other projects) |
| Epidemic music, NASA images | free |

Higgsfield Plus gives about 1,200 credits a month.

## One-time setup (done)
- **YouTube:** `credentials.json` + `token.json` from `tools/youtube_upload.py auth` (sign in as the channel's Brand Account). While the Google app is in "Testing", rerun `auth` every 7 days.
- **Epidemic:** `EPIDEMIC_SOUND_MCP_API_KEY` in `.env` via `tools/set_secret.py` (keys last 1 year).
- **HyperFrames:** `npm install` in the workspace root (Node 22+, ffmpeg, Chrome; `npx hyperframes doctor`). The `/hyperframes` skills are vetted copies: never run `hyperframes skills update`; re-vet with `/vet-skill`.

## Known quirks
- **Scene sounds must last only as long as their motion (2026-11-12):** give every marker cue `until` = stroke end + 0.1, cut long files with `from`/`len` around their peak, put a whoosh's `at` mid-motion, one pop per counter step. Check each cue's start and length (`hf_scene.scene_sfx`) against the scene's `T()` windows before rendering.
- **Caption spelling-only differences:** Whisper's "cannonfire"/"Rodriguez" vs the script's "cannon fire"/"Rodrigues" count as matched (`make_captions.same_sound`).
- **Upload limit on a new channel:** after 10 uploads in ~15 h YouTube refused more (`uploadLimitExceeded`); don't retry right away. `youtube_upload.py` caps at 6 per rolling 24 h and queues the rest: `queue start` (under `caffeinate -i`, log `.tmp/upload_queue.log`), `queue list` to see if the runner is alive. A Claude background job dies when the session restarts, and a closed lid sleeps the Mac.
- **Studio numbers with comma decimals:** "1,2K" was read as 12K. `studio_stats._num` handles it. If Studio views look 10x the API count, suspect number formatting.
- **Upload logs:** `publish_at` in `uploads.csv` is UTC; `youtube_upload.py sync-log` fixes rows from YouTube.
- **Library pin:** `faster-whisper 1.2.1` breaks on PyAV 19; keep `av==16.1.0`.
- **Caption number check:** compares by value within display rounding ("ten forty" matches 1,040; "about a thousand" doesn't). Whisper splits "29,100"; `merge_split_numbers` rejoins it.
- **Burned captions:** every piece gets `setparams` (bt709) and the final pass uses `-reinit_filter 0`, or captions drop after ~13 s. Captions are PNGs drawn with PIL (no drawtext/libass in this ffmpeg).
- **TNT label:** `megaton_TNT` is spoken as just "megatons"; scripts say "of TNT".
- **Long card numbers** shrink to fit 860 px on 9:16 cards.
- **Card text lives in one place:** `whatif_calc.card_text()`. Colours and fonts in `tools/brand.py`. **Bump `VERSION` in `hf_card.py` for any template change**, or old cached renders are reused.
- **Tests:** `.venv/bin/pytest` (fast); `-m slow` adds audio and render tests.
- **Changed a number? Run `all`** (or `plan` then `voice`); `voice` alone reuses the last plan and keeps old spoken numbers.
- **Saved caption approvals:** confirmed BLOCKING ids go in `.tmp/episodes/<slug>/captions/voice_<cut>.accept.txt`.
- **Cards that subtract two numbers:** give enough significant figures that the card's arithmetic adds up.
- **nasa_fetch:** `--pick` refuses to run without `--media`. Then `tools/clip_intake.py footage <slug>` shrinks stills over 4,000 px and saves `footage_sheet.jpg`.
- **Wide NASA diagrams** are unreadable in 9:16. Use them in long videos only.
- **"Two objects for scale" prompts:** ask for "jagged, irregular, elongated, NOT round, NOT a moon".
- **whatif_calc skips** `description*.md` and `README.md` (descriptions contain real digits).
- **Spoken audio can't change after upload**, so catch errors before voice.
- **Animated card glitch:** `hf_card.py` waits for fonts and images before measuring (VERSION 3). `qa_short.py` fails a Short with 3+ one-frame glitches.
- **Scene cache:** `hf_scene.py` keys on template text, length, part and numbers. Bump its `VERSION` only when shared assets change. A failed scene stops the render: fix it or put footage back.
