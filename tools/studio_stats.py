#!/usr/bin/env python3
"""studio_stats: read each live video's numbers from the YouTube Analytics API (read-only) and save a
dated table that is compared with the last one.

Per video: views, engaged views, average % watched, average view duration, subscribers gained and the
share of views from the Shorts feed. It uses the same sign-in as youtube_upload.py (the youtube.readonly
scope is enough); the YouTube Analytics API was enabled for the Google Cloud project on 2026-12-08.
Until then this read YouTube Studio pages through the Aside browser, which is no longer installed.

"Engaged %" is engaged views / views. It is the API's nearest number to Studio's "stayed to watch"
and reads 0-10 points lower (checked on 8 Shorts, 2026-12-08), so it isn't compared with the
stayed % in reads made before 2026-12-08.

Usage:
  studio_stats.py                  every live video in episodes/*/uploads.csv
  studio_stats.py --ids a,b,c      only these video ids

Saves .tmp/pulse/studio_<date>.json and .md, and prints the table with the change since the
previous file. Exit codes: 0 ok, 1 some videos failed, 2 the API could not be reached.
Analytics data lags YouTube by about 2 days, so a video live for under 48 h may show nothing yet.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import youtube_upload as yu  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PULSE = ROOT / ".tmp" / "pulse"
START = "2026-10-01"          # before the channel's first upload
METRICS = "views,engagedViews,averageViewPercentage,averageViewDuration,subscribersGained"
CHUNK = 40                    # ids per query (the filter takes a comma-separated list)


def analytics(service=None):
    from googleapiclient.discovery import build
    service = service or yu.build_service()
    return build("youtubeAnalytics", "v2", credentials=service._http.credentials, cache_discovery=False)


def _q(ya, end: str, **kw) -> list:
    return ya.reports().query(ids="channel==MINE", startDate=START, endDate=end, **kw).execute().get("rows") or []


def read_api(ids: list[str], ya, end: str) -> dict:
    """{id: numbers} for every id the API returned rows for."""
    out = {}
    for i in range(0, len(ids), CHUNK):
        for vid, views, eng, pct, dur, subs in _q(ya, end, metrics=METRICS, dimensions="video",
                                                   filters="video==" + ",".join(ids[i:i + CHUNK])):
            out[vid] = {"views": float(views), "engaged_views": float(eng),
                        "engaged_pct": round(100 * eng / views, 1) if views else None,
                        "avg_pct": round(float(pct), 1), "avg_view": f"{int(dur) // 60}:{int(dur) % 60:02d}",
                        "subs": int(subs)}
    for vid, v in out.items():          # traffic sources need one query per video
        rows = _q(ya, end, metrics="views", dimensions="insightTrafficSourceType", filters=f"video=={vid}")
        total = sum(r[1] for r in rows)
        feed = sum(r[1] for r in rows if r[0] == "SHORTS")
        v["shorts_feed_pct"] = round(100 * feed / total, 1) if total else None
    return out


def live_videos(rows: list[dict], now: dt.datetime) -> list[dict]:
    out, seen = [], set()
    for r in rows:
        vid = r.get("video_id")
        live = r.get("privacy") == "public" or (r["_publish"] and r["_publish"] <= now)
        if vid and live and vid not in seen:
            seen.add(vid)
            out.append({"id": vid, "title": r["title"].replace(" #shorts", ""),
                        "short": r["file"].startswith("short"),
                        "live_since": (r["_publish"] or r["_uploaded"]).strftime("%Y-%m-%d %H:%MZ")})
    return out


def previous(today: str, pulse: Path) -> dict:
    olds = sorted(p for p in pulse.glob("studio_*.json") if p.stem != f"studio_{today}")
    return json.loads(olds[-1].read_text()) if olds else {}


def merge_today(path: Path, videos: list[dict]) -> list[dict]:
    """A rerun on the same day adds to today's file instead of replacing it.
    A new failed read never overwrites a good one."""
    if not path.exists():
        return videos
    merged = {v["id"]: v for v in json.loads(path.read_text()).get("videos", [])}
    for v in videos:
        if v.get("failed") and v["id"] in merged and not merged[v["id"]].get("failed"):
            continue
        merged[v["id"]] = v
    return list(merged.values())


def _change(v: dict, p: dict, key: str, fmt: str) -> str:
    return f" ({fmt.format(v[key] - p[key])})" if v.get(key) is not None and p.get(key) is not None else ""


def table(videos: list[dict], prev: dict) -> str:
    head = ("| Video | Live since | Views (+new) | Engaged % (change) | Avg % watched | Avg view | Feed % | Subs |\n"
            "|---|---|---|---|---|---|---|---|")
    out = [head]
    pv = {v["id"]: v for v in prev.get("videos", [])}
    for v in sorted(videos, key=lambda v: -(v.get("views") or 0)):
        p = pv.get(v["id"], {})
        views = (f"{v['views']:,.0f}{_change(v, p, 'views', '+{:,.0f}')}" if v.get("views") is not None
                 else ("NO DATA YET" if v.get("failed") else "-"))
        eng = f"{v['engaged_pct']:.1f}{_change(v, p, 'engaged_pct', '{:+.1f}')}" if v.get("engaged_pct") is not None else "-"
        dash = lambda k: v.get(k) if v.get(k) is not None else "-"  # noqa: E731
        out.append(f"| {v['title'][:52]} | {v['live_since']} | {views} | {eng} | {dash('avg_pct')} | "
                   f"{dash('avg_view')} | {dash('shorts_feed_pct')} | {dash('subs')} |")
    return "\n".join(out)


def main(argv=None, ya=None, now=None, pulse: Path = PULSE, episodes: Path | None = None,
         sync: bool = True) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ids", help="comma-separated video ids (default: every live video)")
    a = ap.parse_args(argv)
    now = now or dt.datetime.now(dt.timezone.utc)
    service = None
    if sync or ya is None:
        try:
            service = yu.build_service()
        except SystemExit as e:
            print(f"Could not sign in to YouTube ({e}). Run: .venv/bin/python tools/youtube_upload.py auth",
                  file=sys.stderr)
            return 2
    if sync:
        try:
            yu.sync_log(service, episodes)  # catches videos made public early
        except Exception as e:  # noqa: BLE001  (stats still work from the logs)
            print(f"note: could not check YouTube for status changes ({e}); using the logs as they are",
                  file=sys.stderr)
    videos = live_videos(yu.read_logs(episodes), now)
    if a.ids:
        want = [x.strip() for x in a.ids.split(",") if x.strip()]
        known = {v["id"]: v for v in videos}
        videos = [known.get(i, {"id": i, "title": i, "short": True, "live_since": "?"}) for i in want]
    if not videos:
        print("No live videos yet.")
        return 0
    try:
        nums = read_api([v["id"] for v in videos], ya or analytics(service), now.strftime("%Y-%m-%d"))
    except Exception as e:  # noqa: BLE001
        print(f"YouTube Analytics API could not be read: {str(e)[:300]}", file=sys.stderr)
        return 2
    failed = 0
    for v in videos:
        if v["id"] in nums:
            v.update(nums[v["id"]])
        else:
            v["failed"] = True
            failed += 1
    today = now.strftime("%Y-%m-%d")
    pulse.mkdir(parents=True, exist_ok=True)
    prev = previous(today, pulse)
    videos = merge_today(pulse / f"studio_{today}.json", videos)
    data = {"read_at": now.strftime("%Y-%m-%dT%H:%MZ"), "source": "analytics_api", "videos": videos}
    (pulse / f"studio_{today}.json").write_text(json.dumps(data, indent=1))
    md = (f"# Video numbers {data['read_at']} (YouTube Analytics API)\n\n"
          + (f"Compared with {prev['read_at']}.\n\n" if prev else "First read, nothing to compare with.\n\n")
          + table(videos, prev) + "\n")
    (pulse / f"studio_{today}.md").write_text(md)
    print(md)
    print(f"saved {(pulse / f'studio_{today}.md').relative_to(ROOT) if pulse.is_relative_to(ROOT) else pulse}")
    if failed:
        print(f"{failed} video(s) have no data yet (Analytics lags about 2 days).", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
