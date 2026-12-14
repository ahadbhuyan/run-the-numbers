#!/usr/bin/env python3
"""organize_videos: copy every uploaded video into videos/ by form, for the founder to browse.

Usage (from the workspace root):
  organize_videos.py

Reads every episodes/<slug>/uploads.csv and copies each uploaded file from
.tmp/episodes/<slug>/out/ to:
  videos/Shorts/<YYYY-MM-DD> - <title>.mp4       (date = when it went public)
  videos/Long videos/<YYYY-MM-DD> - <title>.mp4
  videos/index.csv                                form, went_public, title, youtube, file, episode
Copies are APFS clones (`cp -c`): no extra disk space, and they survive clearing .tmp.
Safe to rerun: files already there are skipped. It never deletes; a file in videos/ that no
upload log names any more (e.g. after a title fix) is listed as STALE for the founder to remove.
Exit codes: 0 ok, 1 an uploaded file is missing from .tmp.
"""
from __future__ import annotations

import csv
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = {True: "Shorts", False: "Long videos"}
INDEX_FIELDS = ["form", "went_public", "title", "youtube", "file", "episode"]


def target_name(title: str, publish_at: str) -> str:
    title = title.replace(" #shorts", "").strip()
    safe = re.sub(r'[/\\:?"*<>|]', "", title).strip()
    return f"{publish_at[:10]} - {safe}.mp4"


def clone(src: Path, out: Path) -> None:
    try:
        subprocess.run(["cp", "-c", str(src), str(out)], check=True, capture_output=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        shutil.copy2(src, out)


def organize(root: Path = ROOT) -> tuple[list[dict], list[Path], list[Path]]:
    dest = root / "videos"
    rows, missing, wanted = [], [], set()
    for log in sorted((root / "episodes").glob("*/uploads.csv")):
        slug = log.parent.name
        with log.open(newline="") as f:
            for r in csv.DictReader(f):
                if r.get("privacy") == "deleted":      # replaced by a newer upload
                    continue
                is_short = r["file"].startswith("short")
                folder = dest / FOLDERS[is_short]
                out = folder / target_name(r["title"], r["publish_at"])
                wanted.add(out)
                src = root / ".tmp" / "episodes" / slug / "out" / r["file"]
                if not out.exists():
                    if not src.exists():
                        missing.append(src)
                        continue
                    folder.mkdir(parents=True, exist_ok=True)
                    clone(src, out)
                rows.append({"form": "Short" if is_short else "Long",
                             "went_public": r["publish_at"][:16].replace("T", " "),
                             "title": r["title"].replace(" #shorts", "").strip(),
                             "youtube": r["url"], "file": str(out.relative_to(dest)), "episode": slug})
    rows.sort(key=lambda x: (x["form"] != "Long", x["went_public"]))
    if rows:
        with (dest / "index.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=INDEX_FIELDS)
            w.writeheader()
            w.writerows(rows)
    stale = sorted(p for name in FOLDERS.values() for p in (dest / name).glob("*.mp4") if p not in wanted)
    return rows, missing, stale


def main() -> int:
    rows, missing, stale = organize()
    print(f"{len(rows)} videos in {ROOT / 'videos'}")
    for p in missing:
        print(f"MISSING {p.relative_to(ROOT)} (uploaded but not in .tmp; skipped)")
    for p in stale:
        print(f"STALE {p.relative_to(ROOT)} (no upload log names it; remove it if it's an old title)")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
