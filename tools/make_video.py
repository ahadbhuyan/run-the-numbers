#!/usr/bin/env python3
"""make_video: turn an episode script into a finished video, start to end.

Stages (run from the workspace root):
  make_video.py plan   <slug> [--cut script|short1|short2]
        split the script into segments: one per visual marker, with its spoken text
  make_video.py voice  <slug> [--cut ...] [--voice ID]
        Epidemic voiceover per segment (cached: only changed text is regenerated)
  make_video.py render <slug> [--cut ...] [--card-style still|animated|doc]
        visuals + voice + music -> .tmp/episodes/<slug>/out/<cut>.mp4, plus captions
  make_video.py all    <slug> [--cut ...] [--voice ID]   plan, voice and render in one go
  make_video.py chapters <slug>   YouTube chapter times, one per script heading (render also
        writes them to out/<cut>.chapters.txt). Edit the names before pasting into the description.

Inputs:
  episodes/<slug>/<cut>.md       script with {{key}} numbers and visual markers:
        [Shot s1: prompt]   [NASA n1: search words]   [Card: result_key]
  episodes/<slug>/episode.yaml   numbers, plus optional  pronounce: {"YR4": "Y R four"}
  episodes/<slug>/visuals.yaml   which files fill each marker id, and the music:
        voice: <Epidemic voice id>
        music: [music/track1.mp3, music/track2.mp3]    (paths relative to .tmp/episodes/<slug>/)
        s1: higgsfield/s1.mp4
        n1: [footage/a.jpg, footage/b.jpg]
        card_style: animated   (optional, Shorts: cards count up via tools/hf_card.py; doc = documentary look)
        card_hold: 4.5         (optional: a card stays up at most this long when footage follows it)
        n9: [scene:tunnel/open]   (a 3D scene from episodes/<slug>/scenes/tunnel.html, rendered by
                                   tools/hf_scene.py to exactly the time its segment has left)
        n1: [footage/a.mp4@1.8, footage/b.jpg@1.6, footage/c.jpg]   (@secs: show that item at most
                                   that long, for fast openings; the last item fills the rest)
  .tmp/episodes/<slug>/numbers.json   (from whatif_calc.py)

A segment longer than its clips is filled by the next files in its list (stills get a slow
zoom), cycling if needed. Shorts (cuts starting "short") are 1080x1920 with burned captions.
Exit codes: 0 ok, 1 tool or render problem, 2 missing input.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

FPS = 30
RATE = 48000
GAP = 0.35          # silence between segments in the same beat
BEAT_GAP = 0.9      # silence before a new beat
LEAD_IN = 0.6
TAIL = 2.5
MAX_SLOWDOWN = 1.25  # a clip may play up to 25% slower to fill time
MAX_STILL = 8.0      # longest a single still stays on screen before the list repeats
DEFAULT_VOICE = "f6d3eba5-2c38-49dc-8fa4-a27b4fb5eb2a"  # Mike: American, warm, confident

MARKER = re.compile(r"^\[(Shot|NASA|Card)(?:\s+([A-Za-z]\w*))?\s*:\s*(.*?)\]\s*$")
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]\w*)(?:\.(display|number|spoken|metric))?\s*\}\}")
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}


class BuildError(Exception):
    pass


def rel(path: Path) -> str:
    try:
        return str(Path(path).relative_to(ROOT))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------- plan

def _spoken_number(text: str) -> str:
    import whatif_calc
    return whatif_calc._spoken_plain(text)


def speak(line: str, records: dict, pronounce: dict) -> str:
    """Script line -> words for the voice: numbers spelled out, names pronounced, no digits left."""
    def sub(m):
        rec = records.get(m.group(1))
        if rec is None:
            raise BuildError(f"unknown number {{{{{m.group(1)}}}}}; rerun whatif_calc.py")
        field = m.group(2) or "spoken"
        if field == "number":
            return _spoken_number(rec["number"])
        return rec["spoken"]
    out = PLACEHOLDER.sub(sub, line)
    for term in sorted(pronounce, key=len, reverse=True):
        out = re.sub(r"(?<!\w)" + re.escape(term) + r"(?!\w)", pronounce[term], out)
    if re.search(r"\d", out):
        raise BuildError(f"digits left in spoken text (add them to pronounce:): {out}")
    return out.strip()


def show(line: str, records: dict) -> str:
    def sub(m):
        rec = records[m.group(1)]
        return rec.get(m.group(2) or "display") or rec["display"]
    return PLACEHOLDER.sub(sub, line).strip()


def parse_segments(text: str, records: dict, pronounce: dict) -> list[dict]:
    """One segment per visual marker. Text before the first marker joins the first segment."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    segs, cur, new_beat, auto, beat = [], None, True, {}, ""
    pending = []  # spoken lines seen before any marker
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            new_beat, beat = True, line.lstrip("#").strip()
            continue
        m = MARKER.match(line)
        if m:
            kind, mid, arg = m.group(1).lower(), m.group(2), m.group(3).strip()
            if kind == "card":
                mid = mid or f"card:{arg}"
            elif not mid:
                auto[kind] = auto.get(kind, 0) + 1
                mid = f"{kind}{auto[kind]}"
            cur = {"id": mid, "kind": kind, "arg": arg, "beat_start": new_beat, "beat": beat, "spoken": [], "display": []}
            segs.append(cur)
            new_beat = False
            if pending:
                cur["spoken"], cur["display"], pending = [p[0] for p in pending], [p[1] for p in pending], []
            continue
        if line.startswith("[") and line.endswith("]"):
            continue  # other stage notes
        pair = (speak(line, records, pronounce), show(line, records))
        if cur is None:
            pending.append(pair)
        else:
            cur["spoken"].append(pair[0])
            cur["display"].append(pair[1])
    if pending:
        raise BuildError("script has spoken lines but no visual marker")
    out = []
    for s in segs:
        if not s["spoken"]:
            print(f"note: marker {s['id']} has no lines after it, so it is not shown", file=sys.stderr)
            continue
        s["index"] = len(out)
        s["text"] = " ".join(s["spoken"])
        s["hash"] = hashlib.sha1(s["text"].encode()).hexdigest()[:10]
        out.append(s)
    return out


def paths(slug: str, cut: str) -> dict:
    ep = ROOT / "episodes" / slug
    tmp = ROOT / ".tmp" / "episodes" / slug
    return {"ep": ep, "tmp": tmp, "script": ep / f"{cut}.md", "yaml": ep / "episode.yaml",
            "visuals": ep / "visuals.yaml", "numbers": tmp / "numbers.json",
            "work": tmp / "build" / cut, "voice": tmp / "voice_audio", "out": tmp / "out"}


def plan(slug: str, cut: str) -> list[dict]:
    p = paths(slug, cut)
    for k in ("script", "yaml", "numbers"):
        if not p[k].exists():
            raise BuildError(f"missing {rel(p[k])}"
                             + (" (run whatif_calc.py first)" if k == "numbers" else ""))
    records = json.loads(p["numbers"].read_text())["numbers"]
    ep = yaml.safe_load(p["yaml"].read_text()) or {}
    segs = parse_segments(p["script"].read_text(), records, ep.get("pronounce") or {})
    p["work"].mkdir(parents=True, exist_ok=True)
    (p["work"] / "segments.json").write_text(json.dumps(segs, indent=1))
    return segs


# ---------------------------------------------------------------- voice

def voice_file(p: dict, seg: dict, voice: str) -> Path:
    return p["voice"] / f"{voice[:8]}_{seg['hash']}"


def make_voice(slug: str, cut: str, voice: str, workers: int = 4) -> list[Path]:
    import epidemic_voice as ev
    p = paths(slug, cut)
    segs = json.loads((p["work"] / "segments.json").read_text())
    p["voice"].mkdir(parents=True, exist_ok=True)

    def existing(seg):
        base = voice_file(p, seg, voice)
        for ext in (".wav", ".mp3"):
            if base.with_suffix(ext).exists():
                return base.with_suffix(ext)
        return None

    todo = [s for s in segs if existing(s) is None]
    chars = sum(len(s["text"]) for s in todo)
    print(f"voice: {len(segs) - len(todo)} cached, {len(todo)} to make ({chars} credits)")

    def one(seg):
        mcp = ev.client()
        path = ev.generate(mcp, voice, seg["text"], voice_file(p, seg, voice))
        print(f"  segment {seg['index']:2d} ({seg['id']}): {len(seg['text'])} chars -> {path.name}")
        return path

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, todo))
    return [existing(s) for s in segs]


# ---------------------------------------------------------------- audio helpers

def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise BuildError(f"{cmd[0]} failed: {' '.join(map(str, cmd))[:300]}\n{r.stderr[-1500:]}")


def probe_duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise BuildError(f"can't read duration of {path}")


def decode(path: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(RATE), "-"],
                       capture_output=True)
    if r.returncode != 0:
        raise BuildError(f"can't decode {path}: {r.stderr.decode()[-300:]}")
    return np.frombuffer(r.stdout, dtype=np.int16)


def timeline(voice_lengths: list[float], beat_starts: list[bool]) -> list[tuple[float, float]]:
    """(start, duration) of each segment's screen time. Voice starts at `start`; the gap after it
    belongs to the segment, so pictures change just before the next line is spoken."""
    out, t = [], 0.0
    n = len(voice_lengths)
    for i, L in enumerate(voice_lengths):
        start = t
        if i == 0:
            L += LEAD_IN
        if i == n - 1:
            gap = TAIL
        else:
            gap = BEAT_GAP if beat_starts[i + 1] else GAP
        out.append((start, L + gap))
        t = start + L + gap
    return out


def voice_stem(files: list[Path], beat_starts: list[bool], out: Path) -> list[tuple[float, float]]:
    clips = [decode(f) for f in files]
    tl = timeline([len(c) / RATE for c in clips], beat_starts)
    total = int(round((tl[-1][0] + tl[-1][1]) * RATE))
    buf = np.zeros(total, dtype=np.int16)
    for i, (c, (start, _)) in enumerate(zip(clips, tl)):
        s = int(round((start + (LEAD_IN if i == 0 else 0)) * RATE))
        buf[s:s + len(c)] = c[: max(0, total - s)]
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(buf.tobytes())
    return tl


# ---------------------------------------------------------------- visuals

def plan_fill(items: list[tuple], duration: float) -> list[dict]:
    """Share `duration` seconds among items: (path, clip_length) for videos, (path, None) for stills,
    optionally with a third value: the most seconds that item may stay on screen (fast cuts).
    Items are used in order, so later ones only fill what the first ones can't cover.
    Videos play at natural speed; the last video in the list may slow down (at most MAX_SLOWDOWN)
    to cover the rest. Stills stay up to MAX_STILL each, shared evenly when several stills
    follow. The list repeats if it runs out. Returns pieces: {path, dur, speed, still}."""
    if not items:
        raise BuildError("no visuals to fill a segment")
    pieces, left, i = [], duration, 0
    while left > 0.04:
        j = i % len(items)
        path, length = items[j][0], items[j][1]
        hold = items[j][2] if len(items[j]) > 2 else None
        if hold and not str(path).startswith("scene:"):
            # "@secs" on footage: a fast cut. Video plays at natural speed (never slowed), a still
            # gets its own quick zoom. Never leave a sliver under 0.6 s for the next item.
            d = min(left, hold) if length is None else min(left, hold, length)
            if left - d < 0.6 and (length is None or length >= left):
                d = left
            pieces.append({"path": path, "dur": d, "speed": 1.0, "still": length is None})
            left -= d
            i += 1
            continue
        if str(path).startswith("scene:"):
            import hf_scene
            want = hf_scene.scene_length(str(path))
            d = left if want is None or left - want < 1.0 else want
            pieces.append({"path": path.split("@")[0], "dur": d, "speed": 1.0, "still": False, "scene": True})
        elif length is not None:
            speed, d = 1.0, min(left, length)
            if left > length and (j == len(items) - 1 or left - length < 1.0) and left <= length * MAX_SLOWDOWN:
                speed, d = left / length, left
            pieces.append({"path": path, "dur": d, "speed": speed, "still": False})
        else:
            stills = sum(1 for _, L in items[j:] if L is None)
            d = min(left, MAX_STILL, max(2.5, left / stills))
            if left - d < 1.5:
                d = left  # don't leave a sliver for the next item
            pieces.append({"path": path, "dur": d, "speed": 1.0, "still": True})
        left -= pieces[-1]["dur"]
        i += 1
    return pieces


def resolve_visuals(seg: dict, vis: dict, base: Path, vertical: bool) -> list[tuple[str, float | None]]:
    if seg["kind"] == "card":
        key = seg["arg"]
        f = base / "cards" / f"{key}_{'9x16' if vertical else '16x9'}.png"
        if not f.exists():
            raise BuildError(f"card {rel(f)} not found; make {key} a headline result in episode.yaml")
        files = [f] + [base / x for x in _as_list(vis.get(f"card:{key}"))]
    else:
        listed = vis.get(seg["id"])
        if not listed:
            raise BuildError(f"visuals.yaml has no files for {seg['id']} ({seg['kind']}: {seg['arg'][:50]})")
        files = [base / x for x in _as_list(listed)]
    out = []
    for f in files:
        spec = f.relative_to(base).as_posix() if f.is_relative_to(base) else ""
        hold = None
        if not spec.startswith("scene:") and "@" in f.name:
            name, _, secs = f.name.rpartition("@")
            try:
                hold = float(secs)
            except ValueError:
                raise BuildError(f"bad time in {spec!r} in visuals.yaml (use footage/a.jpg@1.8)")
            if hold < 0.5:
                raise BuildError(f"{spec!r}: shots under 0.5 s flicker; use at least @0.5")
            f = f.with_name(name)
        if spec.startswith("scene:"):
            import hf_scene
            parsed = hf_scene.parse_spec(spec)
            if not parsed:
                raise BuildError(f"bad scene item {spec!r} in visuals.yaml (use scene:name or scene:name/part)")
            tpl = hf_scene.template_path(base.name, parsed[0])
            if not tpl.exists():
                raise BuildError(f"scene template missing: {rel(tpl)}")
            out.append((spec, None))
            continue
        if not f.exists():
            raise BuildError(f"visual file missing: {rel(f)}")
        length = None if f.suffix.lower() in IMAGE_EXT else probe_duration(f)
        out.append((str(f), length, hold) if hold else (str(f), length))
    # card_hold: the most seconds a card stays up when footage follows it (calm cuts, 3-5 s a shot)
    cap = vis.get("card_hold")
    if seg["kind"] == "card" and cap and len(out) > 1:
        out[0] = (out[0][0], None, float(cap))
    return out


def _as_list(x) -> list:
    return [] if x is None else (x if isinstance(x, list) else [x])


def render_piece(piece: dict, out: Path, size: tuple[int, int], n: int, gentle: bool = False) -> None:
    W, H = size
    frames = max(1, int(round(piece["dur"] * FPS)))
    if not piece["still"]:
        vf = (f"setpts={piece['speed']:.4f}*PTS,scale={W}:{H}:force_original_aspect_ratio=increase,"
              f"crop={W}:{H},fps={FPS},setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709,format=yuv420p")
        run(["ffmpeg", "-v", "error", "-y", "-i", piece["path"], "-vf", vf, "-frames:v", str(frames),
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(out)])
        return
    # still: fit inside a blurred copy of itself when the shape differs a lot, else fill; slow zoom
    with Image.open(piece["path"]) as im:
        im = im.convert("RGB")
        im.thumbnail((W * 2, H * 2)) if max(im.size) > 4 * max(W, H) else None
        ratio = (im.width / im.height) / (W / H)
        big = (W * 2, H * 2)
        if 0.8 <= ratio <= 1.25 or gentle:
            canvas = _cover(im, big) if not gentle else _fit_on_blur(im, big)
        else:
            canvas = _fit_on_blur(im, big)
    # Each frame is resampled at sub-pixel precision (PIL affine, bicubic). ffmpeg's zoompan snaps the crop to
    # whole pixels, which made slow zooms wobble ("shaky, looks AI-made", founder 2026-11-08).
    zmax = 1.04 if gentle else 1.12
    src = canvas.resize((round(W * 1.25), round(H * 1.25)), Image.LANCZOS)
    run_frames(still_frames(src, (W, H), frames, zmax, zoom_in=(n % 2 == 0), pan=n % 3), out, (W, H))


def still_frames(src: Image.Image, size: tuple[int, int], frames: int, zmax: float, zoom_in: bool, pan: int):
    """Frames of a slow zoom over a still: zoom 1 -> zmax (or back), pan 0 = centred, 1 = left to right,
    2 = right to left, same motion the zoompan version had, but smooth."""
    W, H = size
    for i in range(frames):
        u = i / frames
        z = 1 + (zmax - 1) * (u if zoom_in else 1 - u)
        w, h = src.width / z, src.height / z
        x0 = [(src.width - w) / 2, (src.width - w) * u, (src.width - w) * (1 - u)][pan]
        y0 = (src.height - h) / 2
        yield src.transform((W, H), Image.AFFINE, (w / W, 0, x0, 0, h / H, y0), resample=Image.BICUBIC)


def run_frames(frames, out: Path, size: tuple[int, int]) -> None:
    """Encode PIL frames to an MP4 at FPS, same settings as the other pieces."""
    W, H = size
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-vf", "setsar=1,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709,format=yuv420p",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in frames:
            proc.stdin.write(f.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        raise BuildError(f"ffmpeg failed encoding frames: {err[-600:]}")


def _cover(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    W, H = size
    s = max(W / im.width, H / im.height)
    r = im.resize((max(W, round(im.width * s)), max(H, round(im.height * s))), Image.LANCZOS)
    x, y = (r.width - W) // 2, (r.height - H) // 2
    return r.crop((x, y, x + W, y + H))


def _fit_on_blur(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    from PIL import ImageFilter, ImageEnhance
    W, H = size
    bg = _cover(im, (W // 8, H // 8)).filter(ImageFilter.GaussianBlur(6)).resize((W, H), Image.BICUBIC)
    bg = ImageEnhance.Brightness(bg).enhance(0.45)
    s = min(W / im.width, H / im.height) * 0.94
    fg = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    return bg


# ---------------------------------------------------------------- captions (burned, for Shorts)

CAPTION_FONT = "/System/Library/Fonts/Avenir Next Condensed.ttc"


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        if len(lines) < 3:
            continue
        m = re.match(r"(\d+):(\d+):(\d+),(\d+) --> (\d+):(\d+):(\d+),(\d+)", lines[1])
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        cues.append((a, b, " ".join(lines[2:])))
    return cues


# Numbers in captions are drawn in the brand's orange, like the answer on the math cards. A scale or
# percent word right after a number joins it ("1.1 BILLION", "27 PERCENT"); the unit stays white.
NUMBER_JOINERS = {"HUNDRED", "THOUSAND", "MILLION", "BILLION", "TRILLION", "QUADRILLION", "PERCENT"}
_EDGE = re.compile(r"^([\"'(\[\u201c\u2018]*)(.*?)([.,!?;:\"')\]\u201d\u2019]*)$")


def number_spans(line: str) -> list[tuple[int, int]]:
    """(start, end) character spans of the numbers in one caption line. Punctuation around a number
    (quotes, brackets, a trailing comma or full stop) stays white."""
    spans, prev_number = [], False
    for m in re.finditer(r"\S+", line):
        lead, core, trail = _EDGE.match(m.group()).groups()
        is_number = bool(re.search(r"\d", core)) or (prev_number and core.upper() in NUMBER_JOINERS)
        if is_number and core:
            a = m.start() + len(lead)
            b = a + len(core)
            if spans and prev_number and line[spans[-1][1]:a].strip() == "":
                spans[-1] = (spans[-1][0], b)          # "1.1 BILLION" is one span
            else:
                spans.append((a, b))
        prev_number = is_number and not trail        # "2029, MILLION" doesn't join across the comma
    return spans


def caption_png(text: str, size: tuple[int, int], out: Path) -> None:
    from brand import SIGNAL, rgb
    W, H = size
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if text:
        d = ImageDraw.Draw(img)
        f = ImageFont.truetype(CAPTION_FONT, 76, index=8)
        words, lines, cur = text.upper().split(), [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if d.textlength(trial, font=f) > W * 0.84 and cur:
                lines.append(cur); cur = w
            else:
                cur = trial
        lines.append(cur)
        lh = 88
        y = int(H * 0.75) - lh * len(lines) // 2
        # outline first, then the fill through a mask, so a number's fill can be orange with no white edge
        fill_mask = Image.new("L", (W, H), 0)
        m = ImageDraw.Draw(fill_mask)
        colour = Image.new("RGBA", (W, H), (255, 255, 255, 255))
        cd = ImageDraw.Draw(colour)
        spans, start = number_spans(" ".join(lines)), 0   # whole caption, so "1.1 / BILLION" still joins
        for ln in lines:
            x = (W - d.textlength(ln, font=f)) / 2
            d.text((x, y), ln, font=f, fill=(0, 0, 0, 255), stroke_width=7, stroke_fill=(0, 0, 0, 255))
            m.text((x, y), ln, font=f, fill=255)
            _, top, _, bottom = d.textbbox((x, y), ln, font=f)
            for a, b in spans:
                a, b = max(a - start, 0), min(b - start, len(ln))
                if a < b:
                    cd.rectangle([x + d.textlength(ln[:a], font=f) - 1, top - 2,
                                  x + d.textlength(ln[:b], font=f) + 1, bottom + 2], fill=rgb(SIGNAL) + (255,))
            start += len(ln) + 1
            y += lh
        img.paste(colour, (0, 0), fill_mask)
    img.save(out)


def caption_track(cues, total: float, size, work: Path) -> Path:
    """A concat list of caption PNGs (blank between cues) for ffmpeg's overlay."""
    d = work / "captions_png"
    d.mkdir(exist_ok=True)
    blank = d / "blank.png"
    caption_png("", size, blank)
    lines, t = [], 0.0
    for i, (a, b, text) in enumerate(cues):
        if a > t:
            lines += [f"file '{blank}'", f"duration {a - t:.3f}"]
        f = d / f"c{i:03d}.png"
        caption_png(text, size, f)
        lines += [f"file '{f}'", f"duration {b - max(a, t):.3f}"]
        t = b
    lines += [f"file '{blank}'", f"duration {max(0.1, total - t):.3f}", f"file '{blank}'"]
    lst = work / "captions.txt"
    lst.write_text("\n".join(lines) + "\n")
    return lst


# ---------------------------------------------------------------- render

def voice_files(p: dict, segs: list[dict], voice: str) -> list[Path]:
    files = []
    for s in segs:
        base = voice_file(p, s, voice)
        f = next((base.with_suffix(e) for e in (".wav", ".mp3") if base.with_suffix(e).exists()), None)
        if f is None:
            raise BuildError(f"no voice for segment {s['index']} ({s['id']}); run the voice stage")
        files.append(f)
    return files


def chapters(segs: list[dict], tl: list[tuple[float, float]]) -> list[tuple[float, str]]:
    """YouTube chapters: one per script heading, the first at 0:00."""
    out = []
    for s, (start, _) in zip(segs, tl):
        if s.get("beat_start"):
            title = re.sub(r"^beat\s*\d+\s*[:.-]\s*", "", s.get("beat") or "", flags=re.I).strip()
            out.append((0.0 if not out else start, (title[:1].upper() + title[1:]) or "Intro"))
    return out


def format_chapters(chs: list[tuple[float, str]]) -> str:
    return "".join(f"{int(t // 60)}:{int(t % 60):02d} {name}\n" for t, name in chs)


def show_chapters(slug: str, cut: str, voice: str) -> str:
    """Chapter times from the cached voice files, without rendering."""
    p = paths(slug, cut)
    segs = json.loads((p["work"] / "segments.json").read_text())
    lengths = [len(decode(f)) / RATE for f in voice_files(p, segs, voice)]
    return format_chapters(chapters(segs, timeline(lengths, [s["beat_start"] for s in segs])))


def render(slug: str, cut: str, voice: str | None = None, card_style: str | None = None) -> Path:
    p = paths(slug, cut)
    segs = json.loads((p["work"] / "segments.json").read_text())
    vis = yaml.safe_load(p["visuals"].read_text()) if p["visuals"].exists() else None
    if not vis:
        raise BuildError(f"missing {rel(p['visuals'])}")
    voice = voice or vis.get("voice") or DEFAULT_VOICE
    vertical = cut.startswith("short")
    size = (1080, 1920) if vertical else (1920, 1080)
    work = p["work"]
    files = voice_files(p, segs, voice)

    stem = work / f"voice_{cut}.wav"
    tl = voice_stem(files, [s["beat_start"] for s in segs], stem)
    total = tl[-1][0] + tl[-1][1]
    print(f"{cut}: {len(segs)} segments, {total / 60:.1f} min")
    if not vertical:
        p["out"].mkdir(parents=True, exist_ok=True)
        (p["out"] / f"{cut}.chapters.txt").write_text(format_chapters(chapters(segs, tl)))

    # pictures
    pieces_dir = work / "pieces"
    if pieces_dir.exists():
        shutil.rmtree(pieces_dir)
    pieces_dir.mkdir()
    concat, n = [], 0
    vbase = p["tmp"]
    # card_style: animated -> [Card: key] segments become HyperFrames animations (Shorts only)
    # card_style: doc -> the same animation in the documentary-collage look (hf_card.doc_page)
    style = card_style or vis.get("card_style")
    animated = vertical and style in ("animated", "doc")
    card_src = _card_source(slug) if animated else None
    # keep cumulative frame count exact so picture and voice never drift
    frame_t = 0
    cards_done = 0                # rotates the card sounds, so no two cards in a row sound the same
    sfx = []                      # sound cues from 3D scenes and animated cards, at their time in the video
    for s, (start, dur) in zip(segs, tl):
        items = resolve_visuals(s, vis, vbase, vertical)
        target_end = int(round((start + dur) * FPS))
        seg_frames = target_end - frame_t
        pieces = plan_fill(items, seg_frames / FPS)
        used = 0
        for k, pc in enumerate(pieces):
            fr = int(round(pc["dur"] * FPS)) if k < len(pieces) - 1 else seg_frames - used
            if fr <= 0:
                continue
            pc["dur"] = fr / FPS
            out = pieces_dir / f"{n:04d}.mp4"
            if card_src and s["kind"] == "card" and k == 0:
                pc = _animated_card(slug, s["arg"], pc, card_src, take=cards_done, style=style)
                cards_done += 1
            if pc.get("scene"):
                pc = _scene(slug, pc)
            at = (frame_t + used) / FPS
            sfx += [{**c, "t": at + c["t"]} for c in pc.get("sfx", [])]
            render_piece(pc, out, size, n, gentle=(s["kind"] == "card" and k == 0))
            concat.append(f"file '{out}'")
            used += fr
            n += 1
        frame_t = target_end
    (work / "pieces.txt").write_text("\n".join(concat) + "\n")
    picture = work / "picture.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(work / "pieces.txt"),
         "-c", "copy", str(picture)])

    # captions (Shorts get them burned in; the long video gets an SRT to upload)
    srt = _captions(stem, p, cut)

    # music bed under the voice, ducked while speaking
    # music_<cut> (e.g. music_short3) overrides the shared bed for one cut
    music = [vbase / m for m in _as_list((cut and vis.get(f"music_{cut}"))
                                         or vis.get("music_short" if vertical else "music") or vis.get("music"))]
    for m in music:
        if not m.exists():
            raise BuildError(f"music file missing: {rel(m)}")
    p["out"].mkdir(parents=True, exist_ok=True)
    final = p["out"] / f"{cut}.mp4"
    # -reinit_filter 0: never rebuild the filter graph mid-video (that drops burned captions)
    cmd = ["ffmpeg", "-v", "error", "-y", "-reinit_filter", "0", "-i", str(picture), "-i", str(stem)]
    filt = []
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music[0])] if len(music) == 1 else []
        if len(music) > 1:
            for m in music:
                cmd += ["-i", str(m)]
            ins = "".join(f"[{2 + i}:a]" for i in range(len(music)))
            filt.append(f"{ins}concat=n={len(music)}:v=0:a=1,aloop=loop=-1:size=2e9[mraw]")
        else:
            filt.append("[2:a]anull[mraw]")
        filt.append(f"[mraw]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aformat=sample_rates={RATE}:channel_layouts=stereo,"
                    f"volume=0.32,afade=t=in:d=1.5,afade=t=out:st={max(0, total - 3):.3f}:d=3[m]")
        filt.append("[m][vm]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[mduck]")
    # sound effects: each at its role's level under the voice, the whole bus ducked while the voice speaks
    import sfx as sfxlib
    vlufs = sfxlib.voice_lufs(stem) if sfx else None
    ins, sf = sfxlib.filters(sfx, cmd.count("-i"), total, vlufs) if sfx else ([], [])
    cmd += ins
    filt += sf + sfxlib.bus([c["role"] for c in sfxlib.kept(sfx, total)], "[vs]")
    taps = ["[v1]"] + (["[vm]"] if music else []) + (["[vs]"] if sf else [])
    split = f"asplit={len(taps)}" if len(taps) > 1 else "anull"
    filt.insert(0, f"[1:a]aformat=sample_rates={RATE}:channel_layouts=stereo,{split}{''.join(taps)}")
    bus = ["[v1]"] + (["[mduck]"] if music else []) + (["[sduck]"] if sf else [])
    mix = f"amix=inputs={len(bus)}:normalize=0," if len(bus) > 1 else ""
    filt.append(f"{''.join(bus)}{mix}loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    vmap = "0:v"
    if vertical and srt:
        lst = caption_track(parse_srt(srt.read_text()), total, size, work)
        cmd += ["-f", "concat", "-safe", "0", "-i", str(lst)]
        cap_in = len([c for c in cmd if c == "-i"]) - 1
        filt.append(f"[{cap_in}:v]fps={FPS},format=rgba[cap];[0:v][cap]overlay=0:0:eof_action=repeat,format=yuv420p[vout]")
        vmap = "[vout]"
    cmd += ["-filter_complex", ";".join(filt), "-map", vmap, "-map", "[a]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", str(RATE), "-t", f"{total:.3f}", "-movflags", "+faststart", str(final)]
    run(cmd)
    if sf:
        c = sfxlib.clearance(stem, sfx, total, vlufs)
        if c["min_db"] is not None:
            ok = c["min_db"] >= sfxlib.CLEARANCE_MIN
            print(f"{'' if ok else 'WARNING: '}sound effects: {len(sf)}, voice stays {c['min_db']:.1f} dB above them "
                  f"where it speaks (worst at {c['at']:.1f}s; want {sfxlib.CLEARANCE_MIN:.0f}+)"
                  + ("" if ok else f"; too close at {', '.join(f'{x:.1f}s' for x in c['close'][:12])}"),
                  file=sys.stdout if ok else sys.stderr)
            if not ok:   # name the cues sounding at the close moments, so the right one gets trimmed
                near = {(q["sound"], round(q["t"], 2)) for x in c["close"] for q in sfx
                        if q["t"] - 0.2 <= x <= q["t"] + (q.get("len") or 1.5)}
                print("  cues there: " + ", ".join(f"{n} at {t:.2f}s" for n, t in sorted(near, key=lambda z: z[1])),
                      file=sys.stderr)
    if srt and not vertical:
        shutil.copy(srt, p["out"] / f"{cut}.srt")
    print(f"wrote {rel(final)} ({probe_duration(final) / 60:.2f} min)")
    return final


def _card_source(slug: str) -> tuple[dict, dict]:
    """(episode, numbers) for animated cards, loaded once per render."""
    import whatif_calc
    p = paths(slug, "script")
    return whatif_calc.load_episode(p["yaml"]), json.loads(p["numbers"].read_text())["numbers"]


def _animated_card(slug: str, key: str, piece: dict, src: tuple[dict, dict], take: int = 0,
                   style: str = "animated") -> dict:
    """Swap a card's still for its HyperFrames animation, rendered at exactly this piece's length.
    Falls back to the still (with a loud warning) so one failed card never stops a batch."""
    import hf_card
    import whatif_calc
    try:
        card = whatif_calc.card_text(key, *src)
        mp4 = hf_card.render_card_video(card, piece["dur"], hf_card.cache_dir(slug), style)
        cues = hf_card.card_sfx(card, piece["dur"], take, style)
        print(f"  card {key}: animated ({piece['dur']:.2f}s, {len(cues)} sounds)")
        return {**piece, "path": str(mp4), "still": False, "speed": 1.0, "sfx": cues}
    except Exception as e:  # noqa: BLE001 - any failure means "use the still"
        print(f"WARNING: animated card {key} failed, using the still card: {e}", file=sys.stderr)
        return piece


def _scene(slug: str, piece: dict) -> dict:
    """Render a scene: item at exactly this piece's length. No fallback: a scene that fails stops the
    render, because nothing else was planned for that time."""
    import hf_scene
    try:
        mp4 = hf_scene.render_scene(slug, piece["path"], piece["dur"])
        cues = hf_scene.scene_sfx(slug, piece["path"], piece["dur"])
    except Exception as e:  # noqa: BLE001
        raise BuildError(f"scene {piece['path']} failed: {e}") from e
    print(f"  {piece['path']}: 3D scene ({piece['dur']:.2f}s, {len(cues)} sounds)")
    return {**piece, "path": str(mp4), "still": False, "speed": 1.0, "sfx": cues}


def _captions(stem: Path, p: dict, cut: str) -> Path | None:
    rendered = p["tmp"] / f"{cut}.md"
    if not rendered.exists():
        print(f"captions skipped: {rel(rendered)} missing (run whatif_calc.py)")
        return None
    cmd = [sys.executable, str(ROOT / "tools" / "make_captions.py"), str(stem), str(rendered)]
    # Blocking items confirmed after listening: one id per line in captions/voice_<cut>.accept.txt
    accept_file = rendered.parent / "captions" / f"{stem.stem}.accept.txt"
    if accept_file.exists():
        for line in accept_file.read_text().splitlines():
            if line.split("#")[0].strip():
                cmd += ["--accept", line.split("#")[0].strip()]
    r = subprocess.run(cmd, capture_output=True, text=True)
    srt = rendered.parent / "captions" / f"{stem.stem}.srt"
    if r.returncode != 0 or not srt.exists():
        print(f"captions need review ({cut}): see {rel(rendered.parent)}/captions/{stem.stem}.review.txt\n"
              f"{(r.stdout + r.stderr)[-800:]}")
        return None
    return srt


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["plan", "voice", "render", "all", "chapters"])
    ap.add_argument("slug")
    ap.add_argument("--cut", default="script")
    ap.add_argument("--voice", default=None, help="Epidemic voice id (default: visuals.yaml voice, else Mike)")
    ap.add_argument("--card-style", choices=["still", "animated", "doc"], default=None,
                    help="override visuals.yaml card_style for this run (animated: HyperFrames cards, Shorts only)")
    a = ap.parse_args(argv)
    try:
        vis_path = paths(a.slug, a.cut)["visuals"]
        vis = (yaml.safe_load(vis_path.read_text()) or {}) if vis_path.exists() else {}
        voice = a.voice or vis.get("voice") or DEFAULT_VOICE
        if a.stage in ("plan", "voice", "render", "all"):
            # always re-read the script: a saved plan from before an edit would voice or show old text
            segs = plan(a.slug, a.cut)
            chars = sum(len(s["text"]) for s in segs)
            print(f"{a.cut}: {len(segs)} segments, {chars} characters "
                  f"(~{chars / 15.6 / 60:.1f} min of voice)")
            if a.stage == "plan":
                for s in segs:
                    print(f"  {s['index']:2d} {s['id']:<22} {len(s['text']):4d} ch  {s['text'][:60]}")
        if a.stage in ("voice", "all"):
            make_voice(a.slug, a.cut, voice)
        if a.stage in ("render", "all"):
            render(a.slug, a.cut, voice, a.card_style)
        if a.stage == "chapters":
            print(show_chapters(a.slug, a.cut, voice), end="")
    except BuildError as e:
        print(f"make_video: {e}", file=sys.stderr)
        return 2 if "missing" in str(e) or "no voice" in str(e) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
