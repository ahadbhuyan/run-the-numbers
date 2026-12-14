#!/usr/bin/env python3
"""Pull every upload of a few competitor channels and rank what worked. Read only.

Usage:
  competitor_pull.py pull [--subscriptions] [--channel ID_OR_@HANDLE ...] [--out DIR]
        channel stats + all uploads (title, date, length, views, likes, comments) into DIR/raw.json
        (default .tmp/research/competitors/<today>/). --subscriptions = every channel our account
        subscribes to. About 1 API unit per 50 videos: a few dozen units for 3 channels.
  competitor_pull.py report <raw.json> [--top 10]
        per channel: subscribers, uploads, Shorts share, median Short length and views; then the top
        videos by views and by views/day with length and age. No API use.

Uses the uploader's saved sign-in (token.json, youtube.readonly). Shorts = 3 min or less.
Exit codes: 0 ok, 2 usage or setup problem.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
SHORT_MAX = 180


def seconds(iso: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def resolve(service, ref: str) -> str:
    """Channel ID from an ID (UC...) or an @handle."""
    if ref.startswith("UC"):
        return ref
    items = service.channels().list(part="id", forHandle=ref.lstrip("@")).execute().get("items") or []
    if not items:
        raise SystemExit(f"no channel for {ref}")
    return items[0]["id"]


def subscriptions(service) -> list[str]:
    ids, tok = [], None
    while True:
        r = service.subscriptions().list(part="snippet", mine=True, maxResults=50, pageToken=tok).execute()
        ids += [i["snippet"]["resourceId"]["channelId"] for i in r.get("items", [])]
        tok = r.get("nextPageToken")
        if not tok:
            return ids


def pull_channel(service, cid: str) -> dict:
    ch = service.channels().list(part="snippet,statistics,contentDetails,topicDetails,brandingSettings", id=cid).execute()["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    vids, tok = [], None
    while True:
        r = service.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=tok).execute()
        vids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        tok = r.get("nextPageToken")
        if not tok:
            break
    videos = []
    for i in range(0, len(vids), 50):
        r = service.videos().list(part="snippet,contentDetails,status,statistics", id=",".join(vids[i:i + 50])).execute()
        videos += r.get("items", [])
    return {"channel": ch, "videos": videos}


def rows(data: dict, now: dt.datetime) -> list[dict]:
    out = []
    for name, x in data.items():
        for v in x["videos"]:
            pub = dt.datetime.fromisoformat(v["snippet"]["publishedAt"].replace("Z", "+00:00"))
            age = max((now - pub).total_seconds() / 86400, 0.5)
            views = int(v["statistics"].get("viewCount", 0))
            secs = seconds(v["contentDetails"].get("duration", ""))
            out.append({"channel": name, "id": v["id"], "title": v["snippet"]["title"], "published": pub.date().isoformat(),
                        "age_days": age, "secs": secs, "short": secs <= SHORT_MAX, "views": views,
                        "per_day": views / age, "likes": int(v["statistics"].get("likeCount", 0)),
                        "comments": int(v["statistics"].get("commentCount", 0))})
    return out


def report(data: dict, top: int = 10, now: dt.datetime | None = None, say=print):
    now = now or dt.datetime.now(dt.timezone.utc)
    rs = rows(data, now)
    say("Channel | subs | uploads | Shorts | median Short length | median Short views | best video")
    for name, x in data.items():
        mine = [r for r in rs if r["channel"] == name]
        sh = [r for r in mine if r["short"]]
        best = max(mine, key=lambda r: r["views"], default=None)
        subs = x["channel"]["statistics"].get("subscriberCount", "?")
        say(f"{name} | {subs} | {len(mine)} | {len(sh)} | "
            f"{st.median([r['secs'] for r in sh]) if sh else '-'} s | {int(st.median([r['views'] for r in sh])) if sh else '-'} | "
            + (f"{best['views']:,} \"{best['title'][:60]}\"" if best else "-"))
    for label, key in (("views", "views"), ("views per day", "per_day")):
        say(f"\nTop {top} by {label}:")
        for r in sorted(rs, key=lambda r: -r[key])[:top]:
            say(f"  {r['views']:>10,}  {r['per_day']:>9,.0f}/day  {r['secs']:>4}s  {r['age_days']:>5.0f}d  "
                f"{r['channel'][:14]:14}  {r['title'][:70]}  https://youtu.be/{r['id']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull")
    p.add_argument("--subscriptions", action="store_true")
    p.add_argument("--channel", nargs="*", default=[])
    p.add_argument("--out", type=Path)
    r = sub.add_parser("report")
    r.add_argument("raw", type=Path)
    r.add_argument("--top", type=int, default=10)
    a = ap.parse_args(argv)
    if a.cmd == "report":
        if not a.raw.exists():
            print(f"{a.raw}: not found", file=sys.stderr)
            return 2
        report(json.loads(a.raw.read_text()), a.top)
        return 0
    from youtube_upload import build_service
    s = build_service()
    ids = [resolve(s, c) for c in a.channel] + (subscriptions(s) if a.subscriptions else [])
    if not ids:
        print("give --channel ... or --subscriptions", file=sys.stderr)
        return 2
    data = {}
    for cid in dict.fromkeys(ids):
        x = pull_channel(s, cid)
        data[x["channel"]["snippet"]["title"]] = x
        print(f"{x['channel']['snippet']['title']}: {len(x['videos'])} videos")
    out = a.out or ROOT / ".tmp" / "research" / "competitors" / dt.date.today().isoformat()
    out.mkdir(parents=True, exist_ok=True)
    (out / "raw.json").write_text(json.dumps(data))
    print(f"wrote {out / 'raw.json'}\n")
    report(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
