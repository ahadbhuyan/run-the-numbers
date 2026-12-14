#!/usr/bin/env python3
"""clip_intake: bring a batch's visuals and music in, check them, log their credits, and make
the contact sheets to look at before anything is used.

Usage:
  clip_intake.py clips <slug>      download Higgsfield clips listed in
                                   .tmp/episodes/<slug>/higgsfield/clips.json, check each one
                                   plays, log it in assets.csv, save clips_sheet.jpg
  clip_intake.py footage <slug>    shrink stills over 4,000 px in footage/, save footage_sheet.jpg
  clip_intake.py music <slug> <epidemic_track_id> --title "Space Whales"
                                   download a track to music/<name>.mp3 and log it
  clip_intake.py cuts <slug>       cut vertical clips out of longer videos (NASA footage, or a
                                   clip paid for in an earlier batch) per episodes/<slug>/cuts.yaml,
                                   log each with its source's credit, save cuts_sheet.jpg.
                                   Zero-credit Shorts are built from these.

clips.json (write it from the jobs_wait result; title is the short shot description):
  {"v1": {"job": "53ea4c61-...", "url": "https://...cloudfront.net/....mp4",
          "title": "Giant Moon over a night ocean"}, ...}

Downloads time out and retry (a plain curl hung on 2026-10-27). Files already on disk are kept,
and a clip that ffprobe can't read is deleted and reported. Re-running is safe: assets.csv
gets one row per id. Exit codes: 0 ok, 1 a download or check failed, 2 usage problem.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nasa_fetch import log_asset  # noqa: E402  (same assets.csv format and de-duplication)

ROOT = Path(__file__).resolve().parents[1]
HF_SOURCE = "Higgsfield (Kling 3.0 Pro)"
HF_LICENCE = "Higgsfield paid plan (Plus), commercial use per Higgsfield help center"
MUSIC_LICENCE = "Epidemic Sound Pro subscription; channel safelisted"
CLIP_TIMES = (1, 5, 9)
MAX_SIDE = 4000
TIMEOUT = (15, 60)  # connect, read
TRIES = 3


def fetch(url: str, dest: Path, session=None, sleep=time.sleep) -> Path:
    """Download to dest via a .part file, with timeouts and retries. Keeps an existing file."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    s = session or requests.Session()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, TRIES + 1):
        try:
            with s.get(url, stream=True, timeout=TIMEOUT) as r:
                r.raise_for_status()
                with part.open("wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            part.rename(dest)
            return dest
        except requests.RequestException:
            part.unlink(missing_ok=True)
            if attempt == TRIES:
                raise
            sleep(2 * attempt)
    raise AssertionError("unreachable")


def duration(video: Path) -> float | None:
    """Seconds of playable video, or None if ffprobe can't read it."""
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(video)], capture_output=True, text=True)
    try:
        d = float(p.stdout.strip())
    except ValueError:
        return None
    return d if p.returncode == 0 and d > 0 else None


def frame(video: Path, t: float, width: int, out: Path) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={width}:-2", str(out)], check=True)
    return out


def clips_sheet(clips: list[tuple[str, Path, float]], out: Path, width: int = 180) -> Path:
    """One column per clip, one row per time (1, 5, 9 s), labelled. Wraps after 8 clips."""
    from PIL import Image, ImageDraw

    with tempfile.TemporaryDirectory() as td:
        cells = []
        for name, video, dur in clips:
            col = []
            for t in CLIP_TIMES:
                t = min(t, max(dur - 0.5, 0))
                col.append(Image.open(frame(video, t, width, Path(td) / f"{name}_{t}.jpg")).convert("RGB"))
            cells.append((name, col))
        h = max(im.size[1] for _, col in cells for im in col)
        per_row = min(len(cells), 8)
        groups = [cells[i:i + 8] for i in range(0, len(cells), 8)]
        block_h = 18 + h * len(CLIP_TIMES)
        sheet = Image.new("RGB", (per_row * width, block_h * len(groups)), "white")
        draw = ImageDraw.Draw(sheet)
        for g, group in enumerate(groups):
            for c, (name, col) in enumerate(group):
                x, y = c * width, g * block_h
                draw.text((x + 4, y + 3), f"{name}  ({'/'.join(map(str, CLIP_TIMES))} s)", fill="black")
                for r, im in enumerate(col):
                    sheet.paste(im, (x, y + 18 + r * h))
        out.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out, quality=80)
    return out


def intake_clips(slug: str, root: Path = ROOT, session=None, say=print, sleep=time.sleep) -> int:
    tmp = root / ".tmp" / "episodes" / slug
    manifest = tmp / "higgsfield" / "clips.json"
    if not manifest.exists():
        say(f"error: {manifest.relative_to(root)} not found. Write it from the jobs_wait result: "
            '{"v1": {"job": "<id>", "url": "<result url>", "title": "<shot>"}}')
        return 2
    entries = json.loads(manifest.read_text())
    good, code = [], 0
    for name, e in entries.items():
        if not isinstance(e, dict) or not e.get("url"):
            say(f"  {name}: FAIL  no url in clips.json (copy it from jobs_wait)")
            code = 1
            continue
        dest = tmp / "higgsfield" / f"{name}.mp4"
        try:
            fetch(e["url"], dest, session, sleep)
        except requests.RequestException as err:
            say(f"  {name}: FAIL  download failed after {TRIES} tries ({err})")
            code = 1
            continue
        dur = duration(dest)
        if dur is None:
            dest.unlink(missing_ok=True)
            say(f"  {name}: FAIL  not a playable video; deleted, download it again")
            code = 1
            continue
        log_asset(root / "episodes" / slug / "assets.csv", {
            "added": date.today().isoformat(),
            "file": str(dest.relative_to(root)),
            "source": HF_SOURCE,
            "id": e.get("job") or name,
            "title": e.get("title", ""),
            "page_url": "", "download_url": "",
            "credit": "AI-generated (Higgsfield)",
            "licence": HF_LICENCE,
        })
        good.append((name, dest, dur))
        say(f"  {name}: ok  {dur:.1f} s  {e.get('title', '')}")
    if good:
        sheet = clips_sheet(good, tmp / "clips_sheet.jpg")
        say(f"sheet {sheet.relative_to(root)}  (look at it: right subject, no logos, no text, nothing that "
            "contradicts the line)")
    return code


def shrink(path: Path, max_side: int = MAX_SIDE) -> bool:
    """Resize in place so the long side is at most max_side. Returns True if it changed."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None  # some NASA stills are 200+ megapixels
    with Image.open(path) as im:
        if max(im.size) <= max_side:
            return False
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        fmt = im.format or "JPEG"
        out = im.convert("RGB") if fmt == "JPEG" and im.mode not in ("RGB", "L") else im
        out.save(path, format=fmt, quality=92)
    return True


def footage_sheet(images: list[Path], out: Path, width: int = 300, per_row: int = 4) -> Path:
    from PIL import Image, ImageDraw

    thumbs = []
    for p in images:
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((width, width * 2))
            thumbs.append((p.name, im.copy()))
    cell_h = 18 + max(im.size[1] for _, im in thumbs)
    rows = (len(thumbs) + per_row - 1) // per_row
    sheet = Image.new("RGB", (min(len(thumbs), per_row) * width, rows * cell_h), "white")
    draw = ImageDraw.Draw(sheet)
    for i, (name, im) in enumerate(thumbs):
        x, y = (i % per_row) * width, (i // per_row) * cell_h
        draw.text((x + 4, y + 3), name[:44], fill="black")
        sheet.paste(im, (x, y + 18))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=80)
    return out


def intake_footage(slug: str, root: Path = ROOT, say=print) -> int:
    tmp = root / ".tmp" / "episodes" / slug
    images = sorted(p for p in (tmp / "footage").glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff"))
    if not images:
        say(f"no stills in {(tmp / 'footage').relative_to(root)}")
        return 0
    for p in images:
        if shrink(p):
            say(f"  shrank {p.name} to {MAX_SIDE} px")
    sheet = footage_sheet(images, tmp / "footage_sheet.jpg")
    say(f"sheet {sheet.relative_to(root)}  (look at it: no NASA/ESA logos or insignia, tall enough for 9:16)")
    return 0


def music_name(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "track"


def intake_music(slug: str, track_id: str, title: str, root: Path = ROOT, get=None, say=print) -> int:
    dest = root / ".tmp" / "episodes" / slug / "music" / f"{music_name(title)}.mp3"
    if not dest.exists():
        if get is None:
            import epidemic_voice as ev

            def get(tid, out):
                return ev.download_music(ev.client(), tid, out)
        dest.parent.mkdir(parents=True, exist_ok=True)
        get(track_id, dest)
    log_asset(root / "episodes" / slug / "assets.csv", {
        "added": date.today().isoformat(),
        "file": str(dest.relative_to(root)),
        "source": "Epidemic Sound",
        "id": track_id,
        "title": title,
        "page_url": "", "download_url": "",
        "credit": "Epidemic Sound",
        "licence": MUSIC_LICENCE,
    })
    say(f"saved {dest.relative_to(root)}  (logged in episodes/{slug}/assets.csv)")
    return 0


def box_916(box, w: int, h: int) -> tuple[int, int, int, int]:
    """Largest 9:16 crop (x, y, cw, ch) that fits inside box (fractions x0, y0, x1, y1 of the
    frame), centred on it. Default box is the whole frame."""
    x0, y0, x1, y1 = box or (0, 0, 1, 1)
    bw, bh = (x1 - x0) * w, (y1 - y0) * h
    ch = min(bh, bw * 16 / 9)
    cw = ch * 9 / 16
    cx, cy = (x0 + x1) / 2 * w, (y0 + y1) / 2 * h
    cw, ch = int(cw) // 2 * 2, int(ch) // 2 * 2
    x = int(min(max(cx - cw / 2, 0), w - cw))
    y = int(min(max(cy - ch / 2, 0), h - ch))
    return x, y, cw, ch


def source_row(src: Path, root: Path) -> dict | None:
    """The assets.csv row (any episode) logged for this file, so a cut keeps its credit."""
    import csv

    rel_src = str(src.resolve().relative_to(root.resolve()))
    for f in sorted((root / "episodes").glob("*/assets.csv")):
        with f.open(newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("file") == rel_src:
                    return r
    return None


def intake_cuts(slug: str, root: Path = ROOT, say=print, run=subprocess.run) -> int:
    """Cut vertical 1080x1920 clips out of longer videos (NASA footage, or clips paid for in an
    earlier batch) as listed in episodes/<slug>/cuts.yaml, log each with its source's credit, and
    save cuts_sheet.jpg. The output is footage/cut_<name>.mp4, silent; an existing cut is kept
    (delete it to make it again)."""
    import yaml

    spec_file = root / "episodes" / slug / "cuts.yaml"
    if not spec_file.exists():
        say(f"error: episodes/{slug}/cuts.yaml not found. Format:\n"
            "  dart_final: {src: footage/DART_Recap_Video.mp4, start: 56.8, end: 59.8, box: [0.2, 0, 0.8, 0.82]}\n"
            "  (src is relative to .tmp/episodes/<slug>/; box = x0, y0, x1, y1 as fractions, optional)")
        return 2
    tmp = root / ".tmp" / "episodes" / slug
    spec = yaml.safe_load(spec_file.read_text()) or {}
    good, code = [], 0
    for name, c in spec.items():
        src = (tmp / c["src"]).resolve()
        if not src.exists():
            say(f"  {name}: FAIL  source {c['src']} not found")
            code = 1
            continue
        row = source_row(src, root)
        if row is None:
            say(f"  {name}: FAIL  {c['src']} isn't logged in any assets.csv, so its credit is unknown")
            code = 1
            continue
        if src.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
            # a still: crop a 9:16 window (e.g. tight on a small crater) and save it as a jpg
            from PIL import Image

            Image.MAX_IMAGE_PIXELS = None
            out = tmp / "footage" / f"cut_{name}.jpg"
            with Image.open(src) as im:
                x, y, cw, ch = box_916(c.get("box"), *im.size)
                im.convert("RGB").crop((x, y, x + cw, y + ch)).save(out, quality=92)
            log_asset(root / "episodes" / slug / "assets.csv", {
                **row, "added": date.today().isoformat(), "file": str(out.relative_to(root)),
                "id": f"{row['id']}@crop", "title": f"{row.get('title', '')} (crop {cw}x{ch})"})
            say(f"  {name}: ok  still, crop {cw}x{ch} of {im.size[0]}x{im.size[1]}"
                + ("  (small: will look soft)" if ch < 960 else ""))
            continue
        p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", str(src)], capture_output=True, text=True)
        # first line only: some files print the size twice (2026-11-03, a re-encoded SVS .mov)
        w, h = (int(v) for v in p.stdout.strip().splitlines()[0].split(",")[:2])
        x, y, cw, ch = box_916(c.get("box"), w, h)
        start, end = float(c["start"]), float(c["end"])
        out = tmp / "footage" / f"cut_{name}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists() and duration(out):  # delete a cut to make it again after changing its line
            good.append((name, out, duration(out)))
            continue
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{end - start:.3f}",
             "-an", "-vf", f"crop={cw}:{ch}:{x}:{y},scale=1080:1920:flags=lanczos,setsar=1,fps=30",
             "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p", str(out)], check=True)
        dur = duration(out)
        if dur is None:
            out.unlink(missing_ok=True)
            say(f"  {name}: FAIL  ffmpeg made no playable video")
            code = 1
            continue
        log_asset(root / "episodes" / slug / "assets.csv", {
            **row,
            "added": date.today().isoformat(),
            "file": str(out.relative_to(root)),
            "id": f"{row['id']}@{start:g}-{end:g}",
            "title": f"{row.get('title', '')} (cut {start:g}-{end:g} s, crop {cw}x{ch})",
        })
        good.append((name, out, dur))
        say(f"  {name}: ok  {dur:.1f} s from {c['src']} (crop {cw}x{ch} of {w}x{h})")
    if good:
        sheet = clips_sheet(good, tmp / "cuts_sheet.jpg")
        say(f"sheet {sheet.relative_to(root)}  (look at it: no captions, logos or people that don't fit the line)")
    return code


def main(argv=None, root: Path = ROOT, session=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("clips").add_argument("slug")
    sub.add_parser("footage").add_argument("slug")
    sub.add_parser("cuts").add_argument("slug")
    mu = sub.add_parser("music")
    mu.add_argument("slug")
    mu.add_argument("track_id")
    mu.add_argument("--title", required=True, help="track title, also used for the file name")
    a = ap.parse_args(argv)
    if not (root / "episodes" / a.slug).is_dir():
        print(f"error: episodes/{a.slug}/ not found", file=sys.stderr)
        return 2
    if a.cmd == "clips":
        return intake_clips(a.slug, root, session)
    if a.cmd == "footage":
        return intake_footage(a.slug, root)
    if a.cmd == "cuts":
        return intake_cuts(a.slug, root)
    return intake_music(a.slug, a.track_id, a.title, root)


if __name__ == "__main__":
    sys.exit(main())
