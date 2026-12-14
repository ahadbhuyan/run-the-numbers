#!/usr/bin/env python3
"""nasa_fetch: search NASA's image and video library, download picks, and log the
licence of every download in the episode's assets.csv automatically.

Usage:
    # 1. search (prints numbered results; third-party items are listed as skipped)
    .venv/bin/python tools/nasa_fetch.py "earth rotation" --episode <slug> [--media video|image|both]
    # 2. download picks from that search, by number or by NASA id
    .venv/bin/python tools/nasa_fetch.py "earth rotation" --episode <slug> --pick 1,3
    .venv/bin/python tools/nasa_fetch.py --episode <slug> --pick GSFC_20150729_Yarkovsky_m11964_Effect

Rule (design: footage licensing): only NASA-produced media. An item is skipped
when any credit on it (photographer, secondary creator, or a "Credit:" /
"courtesy" / © line in the description) is not NASA, e.g. "SpaceX" or
"NASA/ESA". When a credit is unclear we skip it rather than guess.

Downloads go to .tmp/episodes/<slug>/footage/. Each download appends one row to
episodes/<slug>/assets.csv (URL, credit, licence). Never use NASA logos or imply
endorsement. Free API, no key needed.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
API = "https://images-api.nasa.gov"
LICENCE = ("NASA media, not copyrighted in the US; per NASA Images and Media Usage Guidelines "
           "(https://www.nasa.gov/nasa-brand-center/images-and-media/). No NASA logo, no endorsement implied.")
CSV_FIELDS = ["added", "file", "source", "id", "title", "page_url", "download_url", "credit", "licence"]

# credits that count as NASA (NASA itself, its centers, JPL, the visualization studio)
NASA_CREDIT = re.compile(
    r"^\(?\s*(NASA\b|JPL\b|Jet Propulsion Laboratory|Goddard|GSFC\b|JSC\b|KSC\b|MSFC\b|"
    r"Scientific Visualization Studio|SVS\b)", re.IGNORECASE)
# names inside an otherwise-NASA credit that make it third party or shared
THIRD_PARTY = re.compile(
    r"\b(ESA|CSA|JAXA|Roscosmos|SpaceX|Boeing|Lockheed|Northrop|Blue Origin|ULA|Rocket Lab|Axiom|"
    r"Sierra Space|Airbus|Getty|AP Photo|Associated Press|Reuters|AFP|University|Univ\.|Inc\b|Corp\b|"
    r"Ltd\b|LLC\b|Institute)", re.IGNORECASE)
DESC_CREDIT = re.compile(r"(?i)(?:image |photo |video )?credits?\s*:\s*\(?([^)\n]{1,80})|"
                         r"(courtesy of [^.\n]{1,80})|(©[^.\n]{0,80})|(copyright [^.\n]{0,80})")
VIDEO_ORDER = ["~orig.mp4", "~large.mp4", "~orig.mov", "~medium.mp4", "~mobile.mp4"]
IMAGE_ORDER = ["~orig.jpg", "~orig.png", "~orig.tif", "~large.jpg", "~large.png", "~medium.jpg"]


def credits_of(data: dict) -> list[str]:
    out = [data[k].strip() for k in ("photographer", "secondary_creator") if data.get(k)]
    for m in DESC_CREDIT.finditer(data.get("description", "") or ""):
        out.append(next(g for g in m.groups() if g).strip().rstrip(")"))
    return out


def third_party_reason(data: dict) -> str | None:
    """None if the item is NASA-only, else why it's skipped."""
    for c in credits_of(data):
        if c.lower().startswith(("courtesy", "©", "copyright")):
            return f"credited '{c[:60]}'"
        if not NASA_CREDIT.match(c) or THIRD_PARTY.search(c):
            return f"credited '{c[:60]}'"
    return None


def clean_credit(c: str) -> str:
    """Keep only the credit itself: some descriptions run on into HTML links and 'For more
    information...' text after the credit (2026-10-30, Blue Marble 2012 items)."""
    c = re.split(r"<|\s{2,}|\bFor more\b", c, maxsplit=1)[0]
    return c.strip().rstrip(".,;")


def credit_line(data: dict) -> str:
    for c in credits_of(data):
        c = clean_credit(c)
        return c if c.upper().startswith("NASA") else f"NASA/{c}"
    center = data.get("center")
    return f"NASA/{center}" if center else "NASA"


def search(query: str, media: str = "video", page_size: int = 20, session=None) -> list[dict]:
    s = session or requests.Session()
    media_type = "image,video" if media == "both" else media
    r = s.get(f"{API}/search", params={"q": query, "media_type": media_type, "page_size": page_size},
              timeout=30)
    r.raise_for_status()
    return [it["data"][0] | {"_href": it.get("href")} for it in r.json()["collection"]["items"]]


def lookup(nasa_id: str, session=None) -> dict:
    s = session or requests.Session()
    r = s.get(f"{API}/search", params={"nasa_id": nasa_id}, timeout=30)
    r.raise_for_status()
    items = r.json()["collection"]["items"]
    if not items:
        raise LookupError(f"no NASA item with id '{nasa_id}'")
    return items[0]["data"][0] | {"_href": items[0].get("href")}


def best_file(data: dict, session=None, max_bytes: int | None = None) -> str:
    """Best rendition in quality order. With max_bytes, the best one no bigger than that
    (2026-10-30: NASA's ~orig videos can be 0.5-8 GB; ~large is usually enough for a 9:16 cut)."""
    s = session or requests.Session()
    r = s.get(f"{API}/asset/{data['nasa_id']}", timeout=30)
    r.raise_for_status()
    urls = [i["href"] for i in r.json()["collection"]["items"]]
    order = VIDEO_ORDER if data.get("media_type") == "video" else IMAGE_ORDER
    sizes = []
    for suffix in order:
        for u in urls:
            if u.lower().endswith(suffix):
                u = u.replace("http://", "https://", 1)
                if max_bytes is None:
                    return u
                if suffix == "~mobile.mp4":
                    # 2026-10-30: the size limit fell through to ~mobile, which is 320x180: useless
                    # for a 1080x1920 cut. Cut the seconds you need from the ~large URL instead.
                    continue
                h = s.head(u, timeout=30, allow_redirects=True)
                size = int(h.headers.get("content-length", 0) or 0)
                if 0 < size <= max_bytes:
                    return u
                sizes.append(f"{suffix} {size / 1e6:.0f} MB")
    if sizes:
        raise LookupError(f"every usable file of {data['nasa_id']} is over the size limit ({', '.join(sizes)}); "
                          "cut just the seconds you need from the ~large URL with ffmpeg -ss/-t")
    raise LookupError(f"no downloadable {data.get('media_type')} file for {data['nasa_id']}")


def safe_name(nasa_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", nasa_id).strip("_")


def log_asset(csv_path: Path, row: dict) -> bool:
    """Append a row unless this id is already logged. Returns True if written."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    exists = csv_path.exists() and csv_path.stat().st_size > 0
    if exists:
        with csv_path.open(newline="") as f:
            if any(r.get("id") == row["id"] and r.get("source") == row["source"] for r in csv.DictReader(f)):
                return False
    with csv_path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if not exists:
            w.writeheader()
        w.writerow(row)
    return True


def download(data: dict, slug: str, root: Path = ROOT, session=None, max_bytes: int | None = None) -> Path:
    reason = third_party_reason(data)
    if reason:
        raise PermissionError(f"{data['nasa_id']} skipped: {reason} (not NASA-only)")
    s = session or requests.Session()
    url = best_file(data, s, max_bytes)
    ext = Path(url.split("?")[0]).suffix
    dest = root / ".tmp" / "episodes" / slug / "footage" / f"{safe_name(data['nasa_id'])}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        part = dest.with_suffix(dest.suffix + ".part")
        with s.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            with part.open("wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        part.rename(dest)
    log_asset(root / "episodes" / slug / "assets.csv", {
        "added": date.today().isoformat(),
        "file": str(dest.relative_to(root)),
        "source": "NASA Image and Video Library",
        "id": data["nasa_id"],
        "title": data.get("title", ""),
        "page_url": f"https://images.nasa.gov/details/{requests.utils.quote(data['nasa_id'])}",
        "download_url": url,
        "credit": credit_line(data),
        "licence": LICENCE,
    })
    return dest


def main(argv=None, session=None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("query", nargs="?", help="search words")
    ap.add_argument("--episode", required=True, help="episode slug (folder name under episodes/)")
    ap.add_argument("--media", choices=["video", "image", "both"],
                    help="what to search for (default video). REQUIRED with numbered --pick: the "
                         "numbers refer to the list you saw, and a different --media gives a different list")
    ap.add_argument("--pick", help="comma-separated result numbers or NASA ids to download")
    ap.add_argument("--limit", type=int, default=20, help="results to show (default 20)")
    ap.add_argument("--max-mb", type=float, help="download the best file no bigger than this many MB "
                                                 "(e.g. 300 takes ~large when ~orig is gigabytes)")
    args = ap.parse_args(argv)
    if not args.query and not args.pick:
        ap.error("give a search query, or --pick with NASA ids")
    numbered = bool(args.pick) and any(x.strip().isdigit() for x in args.pick.split(","))
    if numbered and args.query and not args.media:
        # 2026-10-27: "--pick 1,2" without "--media image" re-ran the search for videos and
        # downloaded 1.4 GB of the wrong files.
        print("error: numbered --pick needs the same --media as the search you picked from, "
              "e.g. --media image. Nothing downloaded.", file=sys.stderr)
        return 2
    args.media = args.media or "video"
    s = session or requests.Session()

    try:
        results = search(args.query, args.media, args.limit, s) if args.query else []
    except requests.RequestException as e:
        print(f"error: NASA search failed ({e}). The API may be down; try again later.", file=sys.stderr)
        return 1
    allowed = [d for d in results if not third_party_reason(d)]

    if not args.pick:
        for n, d in enumerate(allowed, 1):
            print(f"{n:>2}. [{d.get('media_type')}] {d.get('title', '')[:70]}\n"
                  f"    id: {d['nasa_id']}  credit: {credit_line(d)}  date: {d.get('date_created', '')[:10]}")
        skipped = [d for d in results if third_party_reason(d)]
        for d in skipped:
            print(f" -- skipped {d['nasa_id']}: {third_party_reason(d)}")
        if not allowed:
            print("no NASA-only results; try other words or --media both")
        else:
            print(f"\nDownload with: --pick 1,2  (numbers above) or --pick <id>")
        return 0

    code = 0
    for p in [x.strip() for x in args.pick.split(",") if x.strip()]:
        try:
            if p.isdigit():
                if not 1 <= int(p) <= len(allowed):
                    raise LookupError(f"pick {p} isn't in the list (1-{len(allowed)}); rerun the search")
                data = allowed[int(p) - 1]
            else:
                data = next((d for d in results if d["nasa_id"] == p), None) or lookup(p, s)
            dest = download(data, args.episode, root, s,
                            int(args.max_mb * 1e6) if args.max_mb else None)
            print(f"saved {dest.relative_to(root)}  (logged in episodes/{args.episode}/assets.csv)")
        except (LookupError, PermissionError) as e:
            print(f"error: {e}", file=sys.stderr)
            code = 1
        except requests.RequestException as e:
            print(f"error: download of {p} failed ({e})", file=sys.stderr)
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
