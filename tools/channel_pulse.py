#!/usr/bin/env python3
"""channel_pulse: how are recent uploads doing, and did a viewer spot a mistake?

Usage (from the workspace root):
  channel_pulse.py [--limit 15]

Read-only (about 20 API units of the 10,000 a day). For the channel's latest uploads it prints
views, likes and comments, the change in views since the last run, and every comment. Comments
are marked NEW if this script hasn't seen them before, and FLAG if they look like a correction
("past tense?", "that's wrong", "actually", a "?" reply, ...). Flags are a hint, not a verdict:
read every comment.

Writes:
  .tmp/pulse/pulse_<date>.md   the report
  .tmp/pulse/views.csv         one row per video per run (time, id, views, likes, comments)
  .tmp/pulse/seen.json         comment ids already reported
It never posts, replies or changes anything on YouTube.
Exit codes: 0 ok, 2 setup problem.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".tmp" / "pulse"
VIEW_FIELDS = ["checked", "video_id", "title", "views", "likes", "comments"]

FLAG_RE = re.compile(
    r"\b(tense|grammar|typo|spelling|mistake|wrong|incorrect|error|actually|not true|false|"
    r"misleading|inaccurate|you mean|should be|it's not|isn't|wasn't|math is|calculation|source)\b"
    r"|^\W*\w+(\s+\w+){0,3}\s*\?\s*$",  # a very short question such as "Past tense?"
    re.IGNORECASE)


def flag(text: str) -> bool:
    return bool(FLAG_RE.search(text.strip()))


def recent_uploads(service, limit: int) -> list[str]:
    ch = service.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = service.playlistItems().list(part="contentDetails", playlistId=pl,
                                         maxResults=min(limit, 50)).execute().get("items", [])
    return [i["contentDetails"]["videoId"] for i in items]


def video_stats(service, ids: list[str]) -> list[dict]:
    if not ids:
        return []
    items = service.videos().list(part="snippet,statistics,status", id=",".join(ids)).execute().get("items", [])
    by_id = {}
    for it in items:
        s = it.get("statistics", {})
        by_id[it["id"]] = {
            "video_id": it["id"], "title": it["snippet"]["title"],
            "published": it["snippet"].get("publishedAt", ""),
            "privacy": it.get("status", {}).get("privacyStatus", ""),
            "views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
            "comments": int(s.get("commentCount", 0)),
        }
    return [by_id[i] for i in ids if i in by_id]


def comments(service, video_id: str) -> list[dict]:
    try:
        resp = service.commentThreads().list(part="snippet,replies", videoId=video_id, maxResults=50,
                                             textFormat="plainText").execute()
    except Exception as e:  # comments off, or video still private
        return [{"id": "", "author": "", "text": f"(comments unavailable: {type(e).__name__})",
                 "likes": 0, "published": "", "replies": 0, "error": True}]
    out = []
    for t in resp.get("items", []):
        c = t["snippet"]["topLevelComment"]["snippet"]
        out.append({"id": t["id"], "author": c.get("authorDisplayName", ""), "text": c.get("textDisplay", ""),
                    "likes": c.get("likeCount", 0), "published": c.get("publishedAt", ""),
                    "replies": t["snippet"].get("totalReplyCount", 0)})
    return out


def last_views(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    last = {}
    with path.open() as f:
        for row in csv.DictReader(f):
            last[row["video_id"]] = int(row["views"])
    return last


def append_views(path: Path, now: str, videos: list[dict]) -> None:
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=VIEW_FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        for v in videos:
            w.writerow({"checked": now, **v})


def report(videos: list[dict], threads: dict[str, list[dict]], before: dict[str, int], seen: set[str],
           now: str) -> tuple[str, int, int]:
    """Markdown report, number of NEW comments, number of FLAG comments."""
    lines = [f"# Channel pulse {now}", "", "| Video | Views | Change | Likes | Comments | Status |",
             "|---|---|---|---|---|---|"]
    for v in videos:
        d = v["views"] - before[v["video_id"]] if v["video_id"] in before else None
        change = "first check" if d is None else f"{d:+,}"
        lines.append(f"| [{v['title']}](https://youtu.be/{v['video_id']}) | {v['views']:,} | {change} | "
                     f"{v['likes']:,} | {v['comments']:,} | {v['privacy']} |")
    n_new = n_flag = 0
    lines += ["", "## Comments", ""]
    for v in videos:
        cs = [c for c in threads.get(v["video_id"], []) if not c.get("error")]
        if not cs:
            continue
        lines.append(f"### {v['title']} ({v['video_id']})")
        for c in cs:
            marks = []
            if c["id"] not in seen:
                marks.append("NEW")
                n_new += 1
            if flag(c["text"]):
                marks.append("FLAG")
                n_flag += 1
            tag = f"**{' '.join(marks)}** " if marks else ""
            extra = f" ({c['replies']} replies)" if c["replies"] else ""
            lines.append(f"- {tag}{c['author']}, {c['published'][:10]}, {c['likes']} likes{extra}: "
                         f"{c['text'].strip()}")
        lines.append("")
    if not n_new and not n_flag and lines[-1] == "":
        lines.append("No comments yet.")
    return "\n".join(lines) + "\n", n_new, n_flag


def main(argv=None, service=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=15, help="how many recent uploads (max 50)")
    a = ap.parse_args(argv)
    if service is None:
        sys.path.insert(0, str(ROOT / "tools"))
        import youtube_upload
        service = youtube_upload.build_service()
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    videos = video_stats(service, recent_uploads(service, a.limit))
    threads = {v["video_id"]: comments(service, v["video_id"]) for v in videos if v["comments"]}
    seen_path, views_path = OUT / "seen.json", OUT / "views.csv"
    seen = set(json.loads(seen_path.read_text())) if seen_path.exists() else set()
    text, n_new, n_flag = report(videos, threads, last_views(views_path), seen, now)
    out = OUT / f"pulse_{now[:10]}.md"
    out.write_text(text)
    append_views(views_path, now, videos)
    seen |= {c["id"] for cs in threads.values() for c in cs if c.get("id")}
    seen_path.write_text(json.dumps(sorted(seen)))
    print(text)
    print(f"{len(videos)} videos, {n_new} new comment(s), {n_flag} flagged. Saved {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
