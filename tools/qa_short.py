#!/usr/bin/env python3
"""qa_short: check finished Shorts before upload, the same way every time.

Usage (from the workspace root):
  qa_short.py <slug> [--cut short1 --cut short2 ...] [--target 60-90]   default: every out/short*.mp4

For each cut it checks .tmp/episodes/<slug>/out/<cut>.mp4:
  - size 1080x1920 with an audio track
  - length: --target 30-45 (default) means 20-60 s, over 45 s a warning;
    --target 60-90 (the longer-Short test, Oct 2026) means 45-120 s, outside 60-90 s a warning
  - loudness -14 LUFS +/- 1.5 (ffmpeg ebur128)
  - caption report captions/voice_<cut>.review.txt: no BLOCKING items, 95%+ of script words matched
  - one-frame glitches: a frame unlike both neighbours while they match each other. 3+ is a FAIL
    (a card that drew every 4th frame at another size, 2026-10-30); 1-2 is a warning (source footage
    sometimes has a single flash frame).
and saves a contact sheet (one frame every few seconds, plus the last second) to
qa/<cut>_sheet.jpg. Look at every sheet before uploading: captions present to the end,
no wrong-looking clip, cards readable.

Exit codes: 0 all pass (warnings allowed), 1 at least one FAIL, 2 missing files.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIZE = (1080, 1920)
# target name -> (hard min, target low, target high, hard max) in seconds
TARGETS = {"30-45": (20.0, 30.0, 45.0, 60.0), "60-90": (45.0, 60.0, 90.0, 120.0)}
LUFS_TARGET, LUFS_TOL = -14.0, 1.5
MATCH_MIN = 0.95
SHEET_FRAMES = 10
THUMB_W = 216
GLITCH_FAIL = 3


def probe(video: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,width,height:format=duration", "-of", "json", str(video)],
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    return {"width": v.get("width"), "height": v.get("height"), "audio": has_audio,
            "duration": float(d.get("format", {}).get("duration", 0))}


def parse_lufs(ebur128_log: str) -> float | None:
    """Integrated loudness from ffmpeg's ebur128 summary (the last 'I:' line)."""
    hits = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", ebur128_log)
    return float(hits[-1]) if hits else None


def loudness(video: Path) -> float | None:
    log = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", str(video), "-af", "ebur128",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    return parse_lufs(log)


def parse_review(text: str) -> dict:
    """Matched ratio, BLOCKING lines and NOTES lines from a make_captions review.txt."""
    m = re.search(r"Matched (\d+)% of script words", text)
    blocking, notes, section = [], [], None
    for line in text.splitlines():
        if line.startswith("BLOCKING"):
            section = "b"
        elif line.startswith("ACCEPTED"):
            section = None
        elif line.startswith("NOTES"):
            section = "n"
        elif line.startswith("Result:"):
            section = None
        elif line.startswith("  ") and line.strip() and line.strip() != "none":
            (blocking if section == "b" else notes if section == "n" else []).append(line.strip())
    return {"matched": int(m.group(1)) / 100 if m else None, "blocking": blocking, "notes": notes}


def judge(info: dict, lufs: float | None, review: dict | None,
          target: str = "30-45") -> list[tuple[str, str]]:
    """Return (level, message) pairs; level is PASS, WARN or FAIL."""
    r = []
    size = (info["width"], info["height"])
    r.append(("PASS" if size == SIZE else "FAIL", f"size {size[0]}x{size[1]}"))
    r.append(("PASS" if info["audio"] else "FAIL", "audio track" if info["audio"] else "no audio track"))
    d = info["duration"]
    lo_hard, lo, hi, hi_hard = TARGETS[target]
    lvl = "FAIL" if not lo_hard <= d <= hi_hard else "PASS" if lo <= d <= hi else "WARN"
    if target == "30-45" and lo_hard <= d < lo:
        lvl = "PASS"  # short Shorts were always fine under the old rule
    r.append((lvl, f"length {d:.1f} s (target {target})"))
    if lufs is None:
        r.append(("FAIL", "loudness not measured"))
    else:
        r.append(("PASS" if abs(lufs - LUFS_TARGET) <= LUFS_TOL else "FAIL", f"loudness {lufs:.1f} LUFS"))
    if review is None:
        r.append(("FAIL", "caption review file missing (render first)"))
    else:
        if review["blocking"]:
            r.append(("FAIL", f"{len(review['blocking'])} BLOCKING caption item(s): "
                              + "; ".join(review["blocking"])))
        mt = review["matched"]
        if mt is None or mt < MATCH_MIN:
            r.append(("FAIL", f"captions matched {'?' if mt is None else f'{mt:.0%}'} of script words"))
        else:
            r.append(("PASS", f"captions matched {mt:.0%}"))
        for n in review["notes"]:
            r.append(("WARN", f"caption note: {n}"))
    return r


def sample_times(duration: float, n: int = SHEET_FRAMES) -> list[float]:
    """n evenly spaced times from 1 s, the last one about a second before the end."""
    last = max(duration - 1.0, 0.0)
    if n < 2 or last <= 1.0:
        return [min(1.0, last)]
    step = (last - 1.0) / (n - 1)
    return [round(1.0 + i * step, 2) for i in range(n)]


def contact_sheet(video: Path, duration: float, out: Path) -> Path:
    from PIL import Image, ImageDraw

    times = sample_times(duration)
    with tempfile.TemporaryDirectory() as td:
        frames = []
        for i, t in enumerate(times):
            f = Path(td) / f"{i}.jpg"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", str(video), "-frames:v", "1",
                            "-vf", f"scale={THUMB_W}:-2", str(f)], check=True)
            frames.append((t, Image.open(f).convert("RGB")))
        w, h = frames[0][1].size
        sheet = Image.new("RGB", (w * len(frames), h + 18), "white")
        draw = ImageDraw.Draw(sheet)
        for i, (t, im) in enumerate(frames):
            sheet.paste(im, (i * w, 18))
            draw.text((i * w + 4, 3), f"{t:.0f}s", fill="black")
        out.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out, quality=80)
    return out


def find_glitches(frames) -> list[int]:
    """Indexes of frames that differ from both neighbours while the neighbours match each other.
    frames: (n, h, w) array of small grey frames."""
    import numpy as np
    f = frames.astype(np.int16)
    out = []
    for i in range(1, len(f) - 1):
        a = np.abs(f[i] - f[i - 1]).mean()
        b = np.abs(f[i] - f[i + 1]).mean()
        c = np.abs(f[i + 1] - f[i - 1]).mean()
        if a > 2.0 and b > 2.0 and c < 0.35 * min(a, b):
            out.append(i)
    return out


def glitches(video: Path, fps: int = 30) -> list[float]:
    """Seconds of one-frame glitches in the video (decoded small and grey, so it is quick)."""
    import numpy as np
    w, h = 108, 192
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps={fps},scale={w}:{h}",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8)[: len(raw) // (w * h) * w * h].reshape(-1, h, w)
    return [round(i / fps, 2) for i in find_glitches(frames)]


def judge_glitches(times: list[float]) -> tuple[str, str]:
    if not times:
        return ("PASS", "no one-frame glitches")
    where = ", ".join(f"{t:.1f}s" for t in times[:6]) + (" ..." if len(times) > 6 else "")
    return ("FAIL" if len(times) >= GLITCH_FAIL else "WARN", f"{len(times)} one-frame glitch(es) at {where}: look")


def check(slug: str, cut: str, say=print, target: str = "30-45") -> bool:
    tmp = ROOT / ".tmp" / "episodes" / slug
    video = tmp / "out" / f"{cut}.mp4"
    if not video.exists():
        raise FileNotFoundError(video)
    info = probe(video)
    rv = tmp / "captions" / f"voice_{cut}.review.txt"
    review = parse_review(rv.read_text()) if rv.exists() else None
    results = judge(info, loudness(video), review, target) + [judge_glitches(glitches(video))]
    sheet = contact_sheet(video, info["duration"], tmp / "qa" / f"{cut}_sheet.jpg")
    ok = not any(lvl == "FAIL" for lvl, _ in results)
    say(f"== {cut}: {'PASS' if ok else 'FAIL'}")
    for lvl, msg in results:
        say(f"  {lvl:4}  {msg}")
    say(f"  sheet {sheet.relative_to(ROOT)}  (look at it)")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--cut", action="append", help="short1, short2 ... (repeatable); default: all Shorts")
    ap.add_argument("--target", choices=sorted(TARGETS), default="30-45", help="length target in seconds")
    a = ap.parse_args(argv)
    out = ROOT / ".tmp" / "episodes" / a.slug / "out"
    cuts = a.cut or sorted(p.stem for p in out.glob("short*.mp4"))
    if not cuts:
        print(f"no Shorts found in {out.relative_to(ROOT)}", file=sys.stderr)
        return 2
    try:
        results = [check(a.slug, c, target=a.target) for c in cuts]
    except FileNotFoundError as e:
        print(f"missing {e}", file=sys.stderr)
        return 2
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
