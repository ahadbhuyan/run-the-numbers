---
name: channel-pulse
description: Check how "Run The Numbers Math" uploads are doing - views since last check, likes, new comments, and comments that point out a mistake - then fix titles or descriptions on live videos and draft replies for the founder. Use when the user asks how the videos or channel are doing, mentions a comment, asks to check comments or views, or before starting a new batch.
---

# Channel pulse

Read-only check of the channel, then fixes that don't need new audio. Free (YouTube API, about
20 units). It never posts comments or replies: replies are drafted for the founder to post.

## Steps
1. Run `.venv/bin/python tools/channel_pulse.py`. It prints the table and comments and saves
   `.tmp/pulse/pulse_<date>.md`. If it fails on sign-in, run `tools/youtube_upload.py auth`
   (Testing-mode sign-ins expire after 7 days) and tell the founder.
2. **Read every comment, not only the FLAG ones.** For each one that says or hints at a mistake
   ("This is 2026" was a tense hint too):
   - Find the line in `episodes/<slug>/shortN.md`, the title in `upload_shortN.yaml` or the description.
   - Decide whether the viewer is right. Check the date anchors and the rules in workflow step 3.
     For a number, check `episode.yaml` and its source.
3. **If the viewer is right:**
   - Title or description: edit the file, run `/proofread` on the new text, then
     `.venv/bin/python tools/youtube_upload.py update <id> episodes/<slug>/upload_shortN.yaml`.
     It prints the new title; confirm it.
   - Spoken audio can't be changed after upload. Fix the script file anyway and add a
     `<!-- uploaded audio says ...; fixed here -->` comment, so any reuse is right.
   - If the cause is a rule gap, add the rule to the workflow ("Tense and grammar" or
     "Known quirks"), and to `whatif_calc.check_tense` if a regex can catch it, with a test.
4. **Draft replies** for the founder: short, friendly, owns the mistake, says what was fixed.
   Example: "Good catch, thank you! The flyby is in 2029, so it should be 'doesn't miss'. Title fixed."
   Questions get a one-line answer with the number and its source.
5. **Kept watching:** run `.venv/bin/python tools/studio_stats.py` (read-only, YouTube Analytics API, from
   2026-12-08; Aside is no longer installed). It reads engaged %, average % watched, feed % and subscribers for every live video and compares with the last
   read. For the deeper weekly look (which opening lines win and why), use `/channel-audit`.
6. **Check the checkpoint:** a Short at roughly 10K+ views that clearly beats the rest means the
   workflow's "make the long version" checkpoint is hit. Say so.
7. **Report:** views table (with change since last check), what was fixed live, drafted replies,
   and any checkpoint. Update the project memory only for durable facts (fixes, checkpoint hits).
