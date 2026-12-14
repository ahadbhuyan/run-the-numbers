#!/usr/bin/env python3
"""Find what's working on YouTube for a niche: outlier videos and fast-growing channels.

Usage:
  yt_research.py scan --queries FILE [--days 365] [--out .tmp/research/scan.csv] [--top 40]
        FILE: one search phrase per line (# comments allowed). Each phrase costs 100 of the
        10,000 free daily API units, so ~30 phrases is a comfortable scan.
  yt_research.py report <scan.csv> [--top 40] [--kind long|short|all]
        re-print the rankings from a saved scan without using any quota.

For every video found it records views, age, the channel's subscribers and age, and an
"outlier" score = views / channel subscribers (min 1,000). A high score means the topic
pulled the views, not the channel's existing audience, which is the signal we want when
picking topics. Videos of 3 min or less count as Shorts.

Uses the uploader's saved sign-in (token.json, youtube.readonly). Read only.
Exit codes: 0 ok, 2 usage or setup problem.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["video_id", "title", "channel", "channel_id", "published", "age_days", "duration_s", "kind",
          "views", "views_per_day", "likes", "comments", "subs", "outlier", "channel_age_days",
          "channel_videos", "channel_views", "queries", "url"]
SHORT_MAX_S = 180
MIN_SUBS = 1000


def parse_duration(iso: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _date(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def _chunks(xs: list, n: int = 50):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def read_queries(path: Path) -> list[str]:
    qs = [ln.strip() for ln in path.read_text().splitlines()]
    return [q for q in qs if q and not q.startswith("#")]


def search(service, query: str, after: dt.datetime) -> list[str]:
    resp = service.search().list(
        part="id", q=query, type="video", order="viewCount", maxResults=50,
        publishedAfter=after.strftime("%Y-%m-%dT%H:%M:%SZ"), regionCode="US", relevanceLanguage="en",
    ).execute()
    return [it["id"]["videoId"] for it in resp.get("items", []) if it.get("id", {}).get("videoId")]


def scan(service, queries: list[str], days: int, now: dt.datetime | None = None, say=print) -> list[dict]:
    now = now or dt.datetime.now(dt.timezone.utc)
    found: dict[str, list[str]] = {}
    for q in queries:
        ids = search(service, q, now - dt.timedelta(days=days))
        say(f"  {len(ids):>2} videos  {q}")
        for vid in ids:
            found.setdefault(vid, []).append(q)

    videos = []
    for batch in _chunks(list(found)):
        videos += service.videos().list(part="snippet,statistics,contentDetails", id=",".join(batch),
                                        maxResults=50).execute().get("items", [])
    chan_ids = sorted({v["snippet"]["channelId"] for v in videos})
    chans = {}
    for batch in _chunks(chan_ids):
        for c in service.channels().list(part="snippet,statistics", id=",".join(batch),
                                         maxResults=50).execute().get("items", []):
            chans[c["id"]] = c

    rows = []
    for v in videos:
        sn, st = v["snippet"], v.get("statistics", {})
        ch = chans.get(sn["channelId"], {})
        cst = ch.get("statistics", {})
        views = int(st.get("viewCount", 0))
        age = max((now - _date(sn["publishedAt"])).days, 1)
        subs = 0 if cst.get("hiddenSubscriberCount") else int(cst.get("subscriberCount", 0))
        dur = parse_duration(v.get("contentDetails", {}).get("duration", ""))
        ch_pub = ch.get("snippet", {}).get("publishedAt")
        rows.append({
            "video_id": v["id"], "title": sn["title"], "channel": sn["channelTitle"],
            "channel_id": sn["channelId"], "published": sn["publishedAt"][:10], "age_days": age,
            "duration_s": dur, "kind": "short" if dur <= SHORT_MAX_S else "long",
            "views": views, "views_per_day": round(views / age), "likes": int(st.get("likeCount", 0)),
            "comments": int(st.get("commentCount", 0)), "subs": subs,
            "outlier": round(views / max(subs, MIN_SUBS), 2),
            "channel_age_days": (now - _date(ch_pub)).days if ch_pub else "",
            "channel_videos": int(cst.get("videoCount", 0)), "channel_views": int(cst.get("viewCount", 0)),
            "queries": " | ".join(found[v["id"]]), "url": f"https://youtu.be/{v['id']}",
        })
    rows.sort(key=lambda r: r["outlier"], reverse=True)
    return rows


def write_csv(rows: list[dict], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def read_csv(path: Path) -> list[dict]:
    with path.open() as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in ("age_days", "duration_s", "views", "views_per_day", "subs", "channel_videos", "channel_views"):
            r[k] = int(r[k] or 0)
        r["outlier"] = float(r["outlier"])
        r["channel_age_days"] = int(r["channel_age_days"]) if r["channel_age_days"] else None
    return rows


def channel_summary(rows: list[dict]) -> list[dict]:
    """One line per channel; 'young' = channel under 2 years old."""
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["channel_id"], []).append(r)
    out = []
    for vids in by.values():
        r0 = vids[0]
        out.append({
            "channel": r0["channel"], "subs": r0["subs"], "hits": len(vids),
            "hit_views": sum(v["views"] for v in vids),
            "median_outlier": statistics.median(v["outlier"] for v in vids),
            "views_per_video": r0["channel_views"] // max(r0["channel_videos"], 1),
            "channel_age_days": r0["channel_age_days"],
            "young": bool(r0["channel_age_days"] and r0["channel_age_days"] < 730),
        })
    out.sort(key=lambda c: c["hit_views"], reverse=True)
    return out


def _n(x: int) -> str:
    for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if x >= div:
            return f"{x / div:.1f}{unit}"
    return str(x)


def report(rows: list[dict], top: int = 40, kind: str = "all", say=print) -> None:
    pick = [r for r in rows if kind == "all" or r["kind"] == kind]
    say(f"\nTOP {min(top, len(pick))} OUTLIERS ({kind})  views / subs, highest first")
    for r in pick[:top]:
        say(f"{r['outlier']:>7.1f}x  {_n(r['views']):>6} views  {_n(r['subs']):>6} subs  "
            f"{r['kind']:<5} {r['published']}  {r['channel'][:22]:<22}  {r['title'][:70]}  {r['url']}")
    say("\nCHANNELS BY VIEWS IN THIS SCAN  (young = under 2 years old)")
    for c in channel_summary(pick)[:25]:
        age = f"{c['channel_age_days'] // 365}y" if c["channel_age_days"] else "?"
        say(f"{_n(c['hit_views']):>6} views  {c['hits']:>2} hits  {_n(c['subs']):>6} subs  age {age:<3}"
            f"{' YOUNG' if c['young'] else '      '}  med {c['median_outlier']:.1f}x  {c['channel']}")


def main(argv=None, service=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--queries", type=Path, required=True)
    s.add_argument("--days", type=int, default=365)
    s.add_argument("--out", type=Path, default=ROOT / ".tmp/research/scan.csv")
    s.add_argument("--top", type=int, default=40)
    r = sub.add_parser("report")
    r.add_argument("csv", type=Path)
    r.add_argument("--top", type=int, default=40)
    r.add_argument("--kind", choices=["long", "short", "all"], default="all")
    a = ap.parse_args(argv)

    if a.cmd == "report":
        if not a.csv.exists():
            print(f"yt_research: no such file {a.csv}", file=sys.stderr)
            return 2
        report(read_csv(a.csv), a.top, a.kind)
        return 0

    if not a.queries.exists():
        print(f"yt_research: no such file {a.queries}", file=sys.stderr)
        return 2
    queries = read_queries(a.queries)
    if not queries:
        print("yt_research: the queries file is empty", file=sys.stderr)
        return 2
    if service is None:
        sys.path.insert(0, str(ROOT / "tools"))
        from youtube_upload import build_service
        service = build_service()
    print(f"Searching {len(queries)} phrases (~{len(queries) * 100 + 50} API units)...")
    rows = scan(service, queries, a.days)
    write_csv(rows, a.out)
    print(f"Saved {len(rows)} videos to {a.out}")
    report(rows, a.top, "long")
    report(rows, a.top // 2, "short")
    return 0


if __name__ == "__main__":
    sys.exit(main())
