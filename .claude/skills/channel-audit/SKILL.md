---
name: channel-audit
description: Weekly deep look at how "Run The Numbers Math" videos perform in YouTube Studio - stayed-to-watch vs swiped away per Short, traffic sources, subscribers per video, the long video's impressions and click-through - compared with the last audit, turned into 2-3 plain-language actions. Read-only. Use when the user asks for an audit, what's working, why a video stalled, which hooks win, or once a week before planning the next batches.
---

# Channel audit (read-only)

`/channel-pulse` is the quick check before each batch (views, comments, mistakes to fix).
This is the slower look at *why*: which opening lines keep viewers, what the feed is doing, and
what to change in the next batch. It changes nothing on YouTube. Free: the YouTube Analytics API
(enabled 2026-12-08, same sign-in as uploads) plus about 5 YouTube API units.

The founder is new to YouTube. The final report is a few plain sentences, not a data dump.

## Steps
1. **Video numbers:** `.venv/bin/python tools/studio_stats.py` (a few seconds).
   - It first corrects the upload logs from YouTube (videos made public early), then reads views,
     engaged %, average % watched, feed % and subscribers per video from the YouTube Analytics API,
     and saves `.tmp/pulse/studio_<date>.md` / `.json` with the change since the last file.
   - Engaged % (engaged views / views) stands in for Studio's "stayed to watch" and reads 0-10 points
     lower, so don't compare it with stayed % from reads before 2026-12-08.
   - Exit 2 means the API couldn't be read: an expired sign-in (`tools/youtube_upload.py auth`)
     or the API switched off in Google Cloud. Analytics lags about 2 days. Impressions and
     click-through rate aren't in the API: for the long video, read them in Studio by hand.
   - The baseline from before this tool is `.tmp/pulse/audit_2026-10-27.md`.
2. **Likes and comments:** `.venv/bin/python tools/channel_pulse.py` (also saves its own file).
3. **Opening lines:** for each Short with about 200+ views, read the first spoken line in
   `episodes/<slug>/shortN.md` and its engaged % and average % watched. Line them up best to worst. Check
   them against the workflow's "Opening line" rules: does the best one follow them, does the
   worst break them? Note any new pattern (it needs at least 3 Shorts that agree before it
   becomes a rule).
4. **Spacing and timing:** from `episodes/*/uploads.csv` (`publish_at` = when it went public),
   check whether any Short went public within 4 h of another and whether that one stalled
   (views far below the others). Stalls under 50 views with feed % under 50 usually mean the
   feed didn't test it.
5. **Long videos:** impressions and click-through rate. Under about 100 impressions there isn't
   enough data to judge the thumbnail or title; say so instead of guessing.
6. **Write `.tmp/pulse/audit_<date>.md`:** the studio table, the opening-line ranking, and the
   findings, each with the numbers behind it.
7. **Rules:** if a finding is backed by 3+ Shorts, propose the exact wording to add to the
   workflow's "Opening line" section or `/make-shorts`. Ask the founder before editing a workflow.

## Report to the founder
- Start with the single most important finding in one plain sentence, with its number
  ("Shorts that open with the payoff kept 66% of viewers; the date-first one kept 46%").
- Then at most 3 actions for the next batch, each one line.
- Then one line on anything that needs them (sign in again, verify the channel, approve a
  workflow change).
- No jargon: say "kept watching" not "retention", "shown in the Shorts feed" not "traffic source".

## Never
- Click, save or change anything in Studio. Mutating actions need the founder's explicit OK
  (the `/browse` rules), and this skill doesn't need any.
- Spend vidIQ credits here; vidIQ has no channel linked.
- Read or print cookies, tokens or anything from `.env`.
