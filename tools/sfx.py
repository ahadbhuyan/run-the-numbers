#!/usr/bin/env python3
"""sfx: the sound-effect library (tools/sfx/) and how loud each effect plays under the voice.

Rules (from the /hyperframes skill, references/sound.md, plus dialogue-first mixing):
  - every effect has a cause on screen; few and exact
  - its peak lands one frame after its picture (light arrives before sound)
  - a repeated sound rotates two or three takes
  - effects never cover the dialogue: each plays at a level set by its ROLE relative to the voice,
    the whole effects bus dips while someone speaks (sidechain, like the music), and every render
    measures how far the voice stays above the effects (clearance())

Levels are automatic. Each file is measured once (`hyperframes audio --json` for where it peaks,
ffmpeg ebur128 for its loudest 0.4 s) and cached in tools/sfx/levels.json. Its gain is then
    voice loudness + ROLE_DB[role] - the file's loudest 0.4 s  (+ trim, - whatever would clip)
so a quiet file and a loud file of the same role sound equally loud in the Short.

Measure the library (prints the table; new files are measured automatically on first use too):
    .venv/bin/python tools/sfx.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "tools" / "sfx"
LEVELS = LIB / "levels.json"
RATE = 48000
FRAME = 1 / 30

# loudest 0.4 s of each role, in dB relative to the voice's average loudness (integrated LUFS).
# The voice's own loudest 0.4 s sits about 4 dB above its average, so even a hit stays under the
# voice's peaks, and 3-6 dB over the ducked music bed. (2026-10-30: hits at +7 over the voice
# average were heard but covered the dialogue; at -10 to -14 under it nothing was heard on a phone.)
ROLE_DB = {
    "hit": 0.0,       # an impact: something lands, cracks, opens
    "whoosh": -5.0,   # fast motion, a cut
    "swell": -8.0,    # a build into a moment
    "pop": -7.0,      # a number or label landing
    "tick": -10.0,    # a running sound under speech: a clock, a counter rolling
}
TRUE_PEAK_MAX = -1.0  # dBTP for any single effect after gain
# a spiky file (a glass pop: peak 22 dB over its loudest 0.4 s) cuts through speech more than its
# loudness says, so no effect's peak may sit more than PEAK_OVER dB above its role's level
PEAK_OVER = 14.0
FADE = 0.15           # seconds of fade where a cue is cut short
# the effects bus dips while the voice speaks (about 10-15 dB on speech, fast enough to catch a hit)
DUCK = "sidechaincompress=threshold=0.02:ratio=6:attack=5:release=250"
# short bright sounds (pops, ticks) cover words far less than broadband ones, so they dip gently
# (about 5 dB): with the strong dip, card pops under speech sat 20 dB down and went unheard
DUCK_LIGHT = "sidechaincompress=threshold=0.05:ratio=2:attack=15:release=300"
LIGHT_ROLES = ("pop", "tick")
CLEARANCE_MIN = 6.0   # dB the voice must stay above the effects wherever it speaks

ENV = {"HYPERFRAMES_NO_TELEMETRY": "1", "HYPERFRAMES_SKIP_SKILLS": "1",
       "HYPERFRAMES_NO_UPDATE_CHECK": "1", "DO_NOT_TRACK": "1"}


class SfxError(Exception):
    pass


def path_of(name: str) -> Path:
    p = LIB / f"{name}.mp3"
    if not p.exists():
        raise SfxError(f"missing sound tools/sfx/{name}.mp3 (download with epidemic_voice.py sfx-get)")
    return p


def _momentary_max(path: Path) -> float:
    """Loudest 400 ms (EBU momentary loudness), LUFS."""
    # pad with silence so a sound shorter than 400 ms is still measured over a full window
    r = subprocess.run(["ffmpeg", "-nostats", "-i", str(path), "-af",
                        "apad=pad_dur=0.5,ebur128=metadata=1,ametadata=print:key=lavfi.r128.M", "-f", "null", "-"],
                       capture_output=True, text=True)
    vals = [float(v) for v in re.findall(r"lavfi\.r128\.M=(-?[\d.]+)", r.stderr)]
    vals = [v for v in vals if v > -120]
    if not vals:
        raise SfxError(f"can't measure {path.name}")
    return max(vals)


def _hf_moments(path: Path) -> dict:
    npx = shutil.which("npx")
    if not npx:
        raise SfxError("npx not found (install Node.js)")
    r = subprocess.run([npx, "--no-install", "hyperframes", "audio", str(path), "--json"], cwd=ROOT,
                       capture_output=True, text=True, timeout=120, env={**os.environ, **ENV})
    try:
        item = json.loads(r.stdout[r.stdout.find("{"):])["items"][0]
    except (json.JSONDecodeError, ValueError, KeyError, IndexError):
        raise SfxError(f"hyperframes audio gave no report for {path.name}: {(r.stderr or r.stdout)[-300:]}") from None
    return {"peak": item["moments"]["peak"], "true_peak": item["loudness"]["truePeakDb"],
            "duration": item["duration"]}


def measure(name: str) -> dict:
    """{"peak": s, "momentary_max": LUFS, "true_peak": dBTP, "duration": s} for tools/sfx/<name>.mp3, cached."""
    path = path_of(name)
    cache = json.loads(LEVELS.read_text()) if LEVELS.exists() else {}
    stamp = path.stat().st_size
    if cache.get(name, {}).get("bytes") == stamp:
        return cache[name]
    m = {**_hf_moments(path), "momentary_max": round(_momentary_max(path), 1), "bytes": stamp}
    cache[name] = m
    LEVELS.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
    return m


def gain_db(name: str, role: str, voice_lufs: float, trim: float = 0.0) -> float:
    if role not in ROLE_DB:
        raise SfxError(f"unknown sound role {role!r} (use one of {', '.join(ROLE_DB)})")
    m = measure(name)
    level = voice_lufs + ROLE_DB[role]
    g = level - m["momentary_max"] + trim
    return round(min(g, TRUE_PEAK_MAX - m["true_peak"], level + PEAK_OVER - m["true_peak"] + trim), 1)


def cue(name: str, at: float, role: str, peak: float | None = None, frm: float = 0.0,
        length: float | None = None, cut_at: float | None = None, trim: float = 0.0) -> dict | None:
    """One effect whose peak lands one frame after `at` (seconds from the start of its piece).
    peak: where it hits in the file (default: measured). frm/length trim the file; cut_at ends it there
    with a short fade. Returns None when nothing would be left to play."""
    m = measure(name)
    hit = (m["peak"] if peak is None else peak)
    start = at + FRAME - (hit - frm)
    f = frm
    if start < 0:                                   # it would start before its piece: skip its head
        f, start = frm - start, 0.0
    length = (m["duration"] - frm) if length is None else length
    length -= f - frm
    fade = 0.0
    if cut_at is not None and cut_at - start < length:
        length, fade = cut_at - start, FADE
    if length <= 0.02:
        return None
    return {"t": round(start, 3), "sound": name, "path": path_of(name), "from": round(f, 3),
            "len": round(length, 3), "role": role, "trim": trim, "fade": fade}


def voice_lufs(stem: Path) -> float:
    r = subprocess.run(["ffmpeg", "-nostats", "-i", str(stem), "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.findall(r"\bI:\s*(-?[\d.]+) LUFS", r.stderr)
    if not m:
        raise SfxError(f"can't measure the voice loudness of {stem.name}")
    return float(m[-1])


def kept(cues: list[dict], total: float) -> list[dict]:
    """The cues that start before the video ends (the rest are dropped)."""
    return [c for c in cues if c["t"] < total - 0.05]


def filters(cues: list[dict], first_input: int, total: float, vlufs: float) -> tuple[list[str], list[str]]:
    """ffmpeg inputs and filters placing each cue at its time and level: labels [s0], [s1], ...
    Cues that start after the video ends are dropped."""
    ins, filt = [], []
    for c in kept(cues, total):
        i = len(filt)
        g = gain_db(c["sound"], c["role"], vlufs, c.get("trim", 0.0))
        fade = f",afade=t=out:st={max(0, c['len'] - c['fade']):.3f}:d={c['fade']:.3f}" if c.get("fade") else ""
        ins += ["-i", str(c["path"])]
        filt.append(f"[{first_input + i}:a]atrim=start={c['from']:.3f}:duration={c['len']:.3f},asetpts=PTS-STARTPTS,"
                    f"aformat=sample_rates={RATE}:channel_layouts=stereo,volume={g:.1f}dB{fade},"
                    f"adelay={int(round(c['t'] * 1000))}:all=1[s{i}]")
    return ins, filt


def bus(roles: list[str], voice_label: str) -> list[str]:
    """Filters that mix [s0].. (one per kept cue, with its role) into the effects bus, ducked under the
    voice: broadband sounds strongly (DUCK), pops and ticks gently (DUCK_LIGHT). Output [sduck]."""
    groups = [(lbl, duck, [i for i, r in enumerate(roles) if (r in LIGHT_ROLES) == light])
              for lbl, duck, light in (("h", DUCK, False), ("l", DUCK_LIGHT, True))]
    groups = [g for g in groups if g[2]]
    if not groups:
        return []
    out = [f"{voice_label}asplit={len(groups)}" + "".join(f"[vk{g[0]}]" for g in groups) if len(groups) > 1
           else f"{voice_label}anull[vk{groups[0][0]}]"]
    for lbl, duck, idx in groups:
        ins = "".join(f"[s{i}]" for i in idx)
        out.append(f"{ins}amix=inputs={len(idx)}:normalize=0[b{lbl}]" if len(idx) > 1 else f"{ins}anull[b{lbl}]")
        out.append(f"[b{lbl}][vk{lbl}]{duck}[d{lbl}]")
    out.append("".join(f"[d{g[0]}]" for g in groups)
               + (f"amix=inputs={len(groups)}:normalize=0[sduck]" if len(groups) > 1 else "anull[sduck]"))
    return out


def clearance(stem: Path, cues: list[dict], total: float, vlufs: float) -> dict:
    """Measure the mix: how far the voice stays above the (ducked) effects, 400 ms at a time,
    wherever the voice is speaking. {"min_db", "at", "windows"}; min_db None when they never overlap."""
    import numpy as np
    ins, filt = filters(cues, 1, total, vlufs)
    if not filt:
        return {"min_db": None, "at": None, "windows": 0}
    graph = (filt + [f"[0:a]aformat=sample_rates={RATE}:channel_layouts=stereo[vs]"]
             + bus([c["role"] for c in kept(cues, total)], "[vs]"))
    sr = 16000
    cmd = ["ffmpeg", "-v", "error", "-i", str(stem), *ins, "-filter_complex", ";".join(graph),
           "-map", "[sduck]", "-t", f"{total:.3f}", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    fx = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32)
    vo = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(stem), "-t", f"{total:.3f}", "-ac", "1",
                                       "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True).stdout,
                       np.float32)
    n = min(len(fx), len(vo))
    w, hop = int(0.4 * sr), int(0.1 * sr)
    db = lambda a: 10 * np.log10((a.astype(np.float64) ** 2).mean() + 1e-12)
    starts = range(0, n - w, hop)
    v = np.array([db(vo[i:i + w]) for i in starts])
    f = np.array([db(fx[i:i + w]) for i in starts])
    active = v[v > v.max() - 30]
    speaking = v > (np.median(active) - 10 if len(active) else v.max())   # clearly talking, not a word's tail
    both = speaking & (f > -70)
    if not both.any():
        return {"min_db": None, "at": None, "windows": 0, "close": []}
    margin = np.where(both, v - f, np.inf)
    i = int(margin.argmin())
    close = [round(k * hop / sr, 1) for k in np.where(margin < CLEARANCE_MIN)[0]]
    return {"min_db": round(float(margin[i]), 1), "at": i * hop / sr, "windows": int(both.sum()), "close": close}


def main() -> int:
    for f in sorted(LIB.glob("*.mp3")):
        m = measure(f.stem)
        print(f"{f.stem:16} peak {m['peak']:6.3f}s  loudest 0.4s {m['momentary_max']:6.1f} LUFS  "
              f"true peak {m['true_peak']:6.1f} dBTP  {m['duration']:5.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
