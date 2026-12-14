---
name: uploads
description: Check and manage "Run The Numbers Math" YouTube uploads - what is queued, scheduled or live, whether the overnight queue ran, publish a video now, move its release time, hold it, swap an uploaded video for a new version, restart the queue runner, fix the upload logs and copy finished videos into videos/Shorts. Use when the user asks about uploads, the schedule, "did it upload", "post it now", "reschedule", "replace the video", or when a queued batch should have gone up.
---

# Uploads and schedule

All through `tools/youtube_upload.py` (free, YouTube API). Rules in the workflow's upload section:
release slots 15:00/19:00/23:00 UTC, at least 4 h apart; at most 6 uploads per rolling 24 h (YouTube
refused more on a new channel); the AI label is always sent (`--ai yes`), because YouTube never reports
it back and an update without it clears it. Deleting a video can't be undone: ask the founder first.

## Status
- `youtube_upload.py queue list`: what waits, after when, which slot mode, what it replaces, and whether
  the runner is alive. `tail -30 .tmp/upload_queue.log` shows what it did.
- `youtube_upload.py sync-log`: makes every `episodes/*/uploads.csv` match YouTube (early publishes,
  moved times). Then `episodes/*/uploads.csv` is the schedule.
- Sign-in: the Google app is in Testing mode, so sign-in expires after 7 days. On an auth error run
  `youtube_upload.py auth` and tell the founder (it opens a browser).

## Do things
- **Upload:** `upload <mp4> <upload_shortN.yaml> --slot next` (`--dry-run` first). Over the cap it is
  queued (exit 3). Then `queue start`.
- **Publish now:** `publish <id> --ai yes`. **Move the time:** `publish <id> --ai yes --at 2026-11-08T15:00:00Z`.
  **Hold** (private, off the schedule): `publish <id> --ai yes --hold`.
- **Post one right now despite the cap:** set `privacy: public` and remove `publish_at` in its yaml, take it
  out of `.tmp/upload_queue.json` if it is queued, then `upload ... --now`. YouTube may still refuse;
  then it is queued.
- **Swap an uploaded video for a new version** (YouTube can't replace the file): founder's OK, then
  `publish <old_id> --ai yes --hold`, then `upload <new.mp4> <yaml> --slot next --replaces <old_id>`. The old
  one is deleted only after the new upload works, also later from the queue; its log row becomes `deleted`.
- **Fix live metadata:** edit the yaml or description, `/proofread` it, then `update <id> <yaml>`.
- **Runner:** `queue start` (detached, under caffeinate, survives Claude Code restarts). Never use a Claude
  background job for `queue run --wait`: it dies with the session. After changing `youtube_upload.py`, stop
  the old runner (`kill <pid>` from `queue list`; it is safe while it sleeps) and `queue start` again, or it
  keeps running the old code. The Mac must stay awake with the lid open.

## After uploads land
1. `queue list` shows them gone; the log says `UPLOADED ... goes public <time>` (and `deleted old version`).
2. `sync-log`, then `.venv/bin/python tools/organize_videos.py`. It copies new videos into `videos/Shorts/`
   and lists STALE copies (old titles or replaced versions): delete those after a quick look.
3. Note the links and release times in the project memory.
