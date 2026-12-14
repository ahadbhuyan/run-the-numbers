---
name: competitor-audit
description: Study what is working for rival YouTube science channels ("Run The Numbers Math" competitors) - every upload's views, length and age, the breakout videos, their hooks (transcripts), thumbnails and visual style - and turn it into 2-4 proposals for the founder. Read only. Use when the user asks to look at competitors, other channels, "what are they doing", why a rival's video blew up, or before changing the format (length, style, topics).
---

# Competitor audit

Read only, free (YouTube API, a few dozen units). The first one (2026-10-30, Space Nexus, The Last Day,
Orbit Lens) led to the 60-90 s test and the 3D scenes; its doc is linked in the workflow. Findings are
proposals: format changes need the founder's OK before they go in the workflow.

## Steps
1. **Pull the numbers.**
   `.venv/bin/python tools/competitor_pull.py pull --subscriptions` (the channels our account follows),
   or `--channel @handle UC...`. It writes `.tmp/research/competitors/<date>/raw.json` and prints the
   per-channel table and the top videos by views and by views per day. Re-print later with
   `competitor_pull.py report <raw.json> --top 15` (no API).
2. **Find the breakouts:** videos far above their channel's median, especially recent ones high on views
   per day. Note length (Short vs long), topic type, title shape, and how many days they took to take off.
3. **Hooks:** transcripts of the 5-10 breakouts. yt-dlp is not in the project venv; put it in a scratch venv:
   `python3 -m venv <scratchpad>/venv && <scratchpad>/venv/bin/pip -q install yt-dlp`, then per video
   `yt-dlp -q --skip-download --write-auto-subs --sub-langs "en-orig,en" --sub-format vtt -o "%(id)s.%(ext)s" <url>`
   into `.tmp/research/competitors/<date>/tx/`. Turn the VTT into plain text (strip timing lines and the
   rolling duplicates; `.tmp/research/competitors/vtt2txt.py` from the first audit does it). Sleep 5-8 s
   between videos, or YouTube rate-limits the subtitles. Read the first 10-15 seconds of each: what claim or
   question opens it?
4. **Look:** thumbnails of the top 6 and bottom 3 per channel tiled into one sheet (from the
   `snippet.thumbnails` URLs in raw.json), and the first 75 s of the top 3-4 Shorts at 480p, video only
   (`-f "135/134" --download-sections "*0-75"`), as a 1-frame-per-3-s sheet with ffmpeg. Read the sheets:
   diagrams or footage? numbers on screen? how fast are the cuts?
5. **Write it up** as a Claude doc (findings in the doc, not the chat): table of channels, the breakouts with
   why they likely worked, what we do differently, and 2-4 concrete proposals, each with a test and how to
   judge it (`/channel-audit` at day 5). Never copy a title, script or footage. Their videos are for study only.
6. **Report:** the doc link, the 3 biggest takeaways, the proposals that need the founder's yes. Save the
   doc link and approved changes in the project memory.
