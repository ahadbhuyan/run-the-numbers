# run-the-numbers

A Claude Code pipeline that makes science YouTube Shorts from topic to scheduled upload. It runs a
real channel, [Run The Numbers Math](https://www.youtube.com/@runthenumbersmath), which answers "what would actually happen if…?" questions with
real numbers.

**Results so far (27 Oct – 15 Dec 2026):**
- 49 Shorts published
- about 32,000 views in total
- 20 Shorts with more than 1,000 views each

## Background

I started this project to learn Claude Code and agentic workflows. I have no engineering background, and I
wanted to learn on a real project instead of tutorials. A YouTube Shorts channel made a good test. Every
Short goes through the same steps: topic, numbers, script, voice, visuals, render and upload. A mistake at
any step is one that viewers will notice.

On 26 October 2026 the project was a folder of small Python tools and one written workflow for Claude to
follow. The first Shorts went out the next day. That same day, a viewer left a two-word comment: "Past
tense?" They were right: a script described a 2029 asteroid flyby as if it had already happened. I didn't
just fix that one video. I added a rule to the workflow, a check that stops a script with the same mistake
before any voice is recorded, and tests built from the exact line the viewer caught. Most of the pipeline
grew this way. When something went wrong, the fix became a rule, a check or a test.

Seven weeks later, the learning project runs a real channel. Most of the time Claude runs whole batches
from topic to scheduled upload, inside fixed rules. The workflow still asks me first about three things:
paid credits, the voice and the upload. Run The Numbers Math now has 49 Shorts and about 32,000 views. What
I learned along the way is under "Lessons from running it" below.

## What it does

One topic becomes a batch of three or four Shorts. Claude runs each step with the tools in `tools/`,
inside the rules described under "How it's supervised".

| Step | Tool | What happens |
|---|---|---|
| 1. Topic | `yt_research.py`, `competitor_pull.py` | Finds outlier videos in the niche and ranks what worked for similar channels. |
| 2. Numbers | `whatif_calc.py` | Every number on screen comes from a sourced assumption and a formula. Units are checked, the result is cross-checked, and the step writes a fact-check report. |
| 3. Script | `/proofread`, `/grammar-check` skills | The voice isn't recorded until the numbers check is clean and a cold proofread passes. |
| 4. Visuals | `nasa_fetch.py`, `clip_intake.py`, `hf_scene.py`, `hf_card.py` | Real NASA photos and video, with each licence logged automatically. 3D explainer scenes are drawn in Three.js, and animated number cards count up to the exact result. |
| 5. Voice and sound | `epidemic_voice.py`, `sfx.py` | AI voiceover and licensed music. Sound effects are levelled by role, and the render warns when the voice is less than 6 dB above the effects. |
| 6. Render | `make_video.py` | Script to finished 1080x1920 video: plan, voice, render. |
| 7. Captions | `make_captions.py` | Wording from the approved script, timing from Whisper on the real audio. |
| 8. Check | `qa_short.py` | Size, length, audio and the same checks on every Short before upload. |
| 9. Upload | `youtube_upload.py` | Uploads as private with the AI-content label and schedules into the next free slot, never two Shorts within 4 hours. |
| 10. After | `channel_pulse.py`, `studio_stats.py` | Read-only stats and comments. Comments that look like a viewer correcting a fact are flagged. |

The full run order and rules are in [`workflows/make_whatif_episode.md`](workflows/make_whatif_episode.md).

## How it's supervised

The workflow has three points where the agent asks first: paid credits, the voice and the upload.
Since 27 Oct I've let whole batches run without stopping, inside fixed rules. The numbers and
language checks are never skipped. Paid AI clips stay off. Shorts upload as private and go public on
a schedule, never two within 4 hours.

## Try it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
npm install                            # HyperFrames, GSAP and Three.js for the animated cards and scenes
.venv/bin/python -m pytest -q          # 305 tests pass with no keys
.venv/bin/python tools/whatif_calc.py episodes/example-earth-stops/episode.yaml
```

The last command turns an example episode into checked numbers, a fact-check report and math cards
with no API keys. Voice, upload and stats need your own keys in `.env` (see `.env.example`).

Not included: the licensed sound effects (`tools/sfx/SOURCES.md` lists them by Epidemic Sound ID, and the
3 tests that need them skip) and the NASA textures (public domain; `tools/textures/SOURCES.md` lists the
source of each one).

## Lessons from running it

- **Footage decides the topic.** After paid AI clips stopped, views dropped: the median Short went from
  1,055 views (23 Shorts with AI clips) to 212 (24 with NASA footage only). The cheaper format stayed,
  and topics are now picked by how strong NASA's real footage of the event is.
- **The numbers get their own gate.** A science channel loses trust with one wrong number, so nothing
  on screen is typed in by hand. Every number comes from `whatif_calc.py`.
- **Comments get read as corrections.** `channel_pulse.py` flags any comment that might be a viewer
  pointing out a mistake.

## About

I build AI-agent workflows with Claude Code, with no engineering background.
More: [astack](https://github.com/ahadbhuyan/astack)

## Licence

MIT, see [LICENSE](LICENSE). The sound effects, voice and footage used in the videos have their own
licences, listed in each episode's `assets.csv`.
