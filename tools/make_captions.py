#!/usr/bin/env python3
"""make_captions: SRT captions for one finished video, using the approved script's
wording and the recording's timing.

Usage:
    .venv/bin/python tools/make_captions.py <voice_stem.wav> <cut_script.md> [--accept ID ...]

    voice_stem.wav  the voice-only track exported from Resolve for this video
                    (the long video, or one Short)
    cut_script.md   the rendered script for exactly that cut, from .tmp/episodes/<slug>/
                    (numbers filled in, no {{placeholders}})

How it works:
    1. faster-whisper (small.en, local) transcribes the stem with word timings.
       The result is cached next to the outputs, so reruns are instant.
    2. difflib lines up the heard words with the script words. Captions always
       show the script's wording; Whisper only supplies the timing.
    3. Every number is compared by value ("1,040", "one thousand forty" and
       "ten forty" all equal 1040). A number or unit that doesn't match blocks
       the SRT until you fix it or confirm it with --accept <id> after listening.
    4. Ad-libs, skipped words and changed wording are listed in review.txt.

Outputs (<script folder>/captions/ unless --out):
    <stem>.srt          phrase captions, max 2 lines x 32 characters
    <stem>.review.txt   everything that didn't match, with timestamps
    <stem>.words.json   cached Whisper words

Exit codes: 0 SRT written, 1 blocked by the review gate, 2 bad input.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path

DEFAULT_MODEL = "small.en"
MAX_CHARS = 32
MAX_LINES = 2
PAUSE_SPLIT = 0.7          # seconds of silence that starts a new caption
MIN_MATCH_RATIO = 0.6      # below this the stem probably belongs to another cut

# ---------------------------------------------------------------- number words

UNITS_W = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS_W = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALE_W = {"thousand": 10 ** 3, "million": 10 ** 6, "billion": 10 ** 9, "trillion": 10 ** 12,
           "quadrillion": 10 ** 15, "quintillion": 10 ** 18, "sextillion": 10 ** 21, "septillion": 10 ** 24}
NUMBER_W = set(UNITS_W) | set(TENS_W) | set(SCALE_W) | {"hundred"}
DIGITS_RE = re.compile(r"^\d[\d,]*(\.\d+)?$")

# spoken expansions so "mph" (script) lines up with "miles per hour" (heard)
EXPANSIONS = {
    "mph": "mile per hour", "km/h": "kilometer per hour", "kph": "kilometer per hour",
    "°f": "degree fahrenheit", "°c": "degree celsius", "°": "degree", "%": "percent",
    "ft": "foot", "lb": "pound", "lbs": "pound", "kg": "kilogram", "km": "kilometer",
    "mi": "mile", "m/s": "meter per second", "ft/s²": "foot per second squared",
    "m/s²": "meter per second squared", "km²": "square kilometer", "km³": "cubic kilometer",
    "m²": "square meter", "lbf": "pound of force", "l": "liter", "kpa": "kilopascal",
}
SINGULAR = {"miles": "mile", "feet": "foot", "inches": "inch", "pounds": "pound", "tons": "ton",
            "tonnes": "tonne", "degrees": "degree", "hours": "hour", "minutes": "minute",
            "seconds": "second", "days": "day", "years": "year", "kilometers": "kilometer",
            "meters": "meter", "kilograms": "kilogram", "gallons": "gallon", "liters": "liter",
            "joules": "joule", "watts": "watt", "newtons": "newton", "kilopascals": "kilopascal",
            "light-years": "light-year", "centimeters": "centimeter"}
UNIT_WORDS = set(SINGULAR.values()) | {"mph", "fahrenheit", "celsius", "percent", "psi", "kelvin",
                                      "kilometer", "meter", "inch", "tonne", "light", "liter"}


@dataclass
class Tok:
    key: str                     # matching key: normalized word, or "#NUM"
    text: str                    # original text (for review messages)
    value: float | None = None
    place: float = 1.0           # size of the last shown digit (script numbers)
    start: float | None = None
    end: float | None = None
    src: set = field(default_factory=set)  # display-word indexes (script side)


def _place_of(digits: str, scale: int) -> float:
    s = digits.replace(",", "")
    if "." in s:
        return float(Decimal(1).scaleb(-len(s.split(".")[1]))) * scale
    stripped = s.rstrip("0")
    return float(10 ** (len(s) - len(stripped))) * scale if stripped else float(scale)


def words_value(words: list[str]) -> float | None:
    """'one thousand forty' -> 1040, 'sixteen hundred seventy' -> 1670,
    'nineteen sixty nine' -> 1969, 'one point six seven million' -> 1670000."""
    sign = 1
    if words and words[0] in ("minus", "negative"):
        sign, words = -1, words[1:]
    words = [w for w in words if w != "and"]
    if not words:
        return None
    frac = ""
    if "point" in words:
        i = words.index("point")
        tail = words[i + 1:]
        scale_tail = [w for w in tail if w in SCALE_W]
        digits = [w for w in tail if w not in SCALE_W]
        if not digits or any(w not in UNITS_W or UNITS_W[w] > 9 for w in digits):
            return None
        frac = "".join(str(UNITS_W[w]) for w in digits)
        words = words[:i] + scale_tail
    has_scale = any(w in SCALE_W or w == "hundred" for w in words)
    # year style: "nineteen sixty nine", "twenty twenty six"
    if not has_scale and not frac:
        groups, cur = [], None
        for w in words:
            if w in TENS_W:
                if cur is not None:
                    groups.append(cur)
                cur = TENS_W[w]
            elif w in UNITS_W:
                if cur is not None and cur % 10 == 0 and cur >= 20 and UNITS_W[w] < 10:
                    cur += UNITS_W[w]
                else:
                    if cur is not None:
                        groups.append(cur)
                    cur = UNITS_W[w]
            else:
                return None
        groups.append(cur)
        if len(groups) == 1:
            return sign * float(groups[0])
        if len(groups) == 2 and groups[0] >= 10:
            return sign * float(groups[0] * 100 + groups[1])
        return None
    total, current = 0, 0
    lead = words[0]
    if lead == "a":
        current, words = 1, words[1:]
    for w in words:
        if w in UNITS_W:
            current += UNITS_W[w]
        elif w in TENS_W:
            current += TENS_W[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in SCALE_W:
            if frac:
                return sign * float(Decimal(f"{current}.{frac}") * SCALE_W[w] + total)
            total += (current or 1) * SCALE_W[w]
            current = 0
        else:
            return None
    value = Decimal(total + current)
    if frac:
        value += Decimal(f"0.{frac}")
    return sign * float(value)


def _pieces(word: str) -> list[str]:
    """One raw word -> normalized pieces, units split off and expanded."""
    w = word.strip().replace("’", "'").replace("“", "").replace("”", "")
    w = w.strip(".,!?;:\"()[]…—–*_'")
    if not w:
        return []
    w = w.lstrip("$")
    m = re.match(r"^([-+]?\d[\d,]*(?:\.\d+)?)(°[fFcC]?|%)?(.*)$", w)
    if m and not m.group(3):
        out = [m.group(1).lstrip("+")]
        if m.group(2):
            out += EXPANSIONS[m.group(2).lower()].split()
        return out
    low = w.lower()
    if low in EXPANSIONS:
        return EXPANSIONS[low].split()
    out = []
    for part in re.split(r"[-–—/]", low) if not DIGITS_RE.match(low) else [low]:
        part = part.replace("'", "").strip(".,!?;:")
        if not part:
            continue
        if part in EXPANSIONS:
            out += EXPANSIONS[part].split()
        else:
            out.append(SINGULAR.get(part, part))
    return out


def tokenize(words: list[tuple[str, float | None, float | None]]) -> list[Tok]:
    """Raw words (text, start, end) -> matching tokens with number runs collapsed."""
    flat = []  # (piece, raw word, start, end, index)
    for idx, (raw, s, e) in enumerate(words):
        for p in _pieces(raw):
            flat.append((p, raw, s, e, idx))

    def is_num_start(i):
        p = flat[i][0]
        nxt = flat[i + 1][0] if i + 1 < len(flat) else ""
        if DIGITS_RE.match(p) or p in UNITS_W or p in TENS_W:
            return True
        if p in ("minus", "negative") and (DIGITS_RE.match(nxt) or nxt in NUMBER_W):
            return True
        return p == "a" and (nxt in SCALE_W or nxt == "hundred")

    toks, i = [], 0
    while i < len(flat):
        if not is_num_start(i):
            p, raw, s, e, idx = flat[i]
            toks.append(Tok(p, raw, start=s, end=e, src={idx}))
            i += 1
            continue
        j = i + 1
        first_digit = DIGITS_RE.match(flat[i][0]) is not None
        in_decimal = False
        while j < len(flat):
            p, prev = flat[j][0], flat[j - 1][0]
            nxt = flat[j + 1][0] if j + 1 < len(flat) else ""
            if first_digit:
                ok = p in SCALE_W                                   # "1.67 million"
            elif in_decimal:
                ok = (p in UNITS_W and UNITS_W[p] < 10) or p in SCALE_W  # "point six seven"
            else:
                ok = (p in TENS_W or p in SCALE_W or p == "hundred"
                      or (p in UNITS_W and prev not in UNITS_W)     # "twenty one", not "two three"
                      or (p == "point" and nxt in UNITS_W)
                      or (p == "and" and nxt in NUMBER_W and nxt not in SCALE_W))
                in_decimal = ok and p == "point"
            if not ok:
                break
            j += 1
        run = flat[i:j]
        parts = [r[0] for r in run]
        if first_digit:
            digits = parts[0]
            scale = 1
            for w in parts[1:]:
                scale *= SCALE_W[w]
            value = float(Decimal(digits.replace(",", "")) * scale)
            place = _place_of(digits, scale)
        else:
            value = words_value(parts)
            place = 1.0
        lone_one = parts == ["one"] and not (j < len(flat) and flat[j][0] in UNIT_WORDS)
        if value is None or lone_one:
            for p, raw, s, e, idx in run:
                toks.append(Tok(p, raw, start=s, end=e, src={idx}))
        else:
            raws = []
            for r in run:
                if not raws or raws[-1] is not r[1]:
                    raws.append(r[1])
            toks.append(Tok("#NUM", " ".join(x.strip() for x in raws), value=value, place=place,
                            start=run[0][2], end=run[-1][3], src={r[4] for r in run}))
        i = j
    return toks


# ---------------------------------------------------------------- script and audio

def script_words(text: str) -> list[str]:
    """Spoken words of a rendered script: no headings, [notes] or <!-- comments -->."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    words = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        line = re.sub(r"\[[^\]]*\]", " ", line)
        line = line.replace("**", "").replace("__", "")
        words += line.split()
    return words


def transcribe(wav: Path, model_name: str) -> list[dict]:
    from faster_whisper import WhisperModel
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(wav), language="en", word_timestamps=True, beam_size=5)
    return [{"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)}
            for seg in segments for w in (seg.words or [])]


def load_words(wav: Path, cache: Path, model_name: str, words_json: Path | None) -> list[dict]:
    if words_json:
        data = json.loads(Path(words_json).read_text())
        return data["words"] if isinstance(data, dict) else data
    st = wav.stat()
    stamp = {"wav": wav.name, "size": st.st_size, "mtime": int(st.st_mtime), "model": model_name}
    if cache.exists():
        data = json.loads(cache.read_text())
        if {k: data.get(k) for k in stamp} == stamp:
            return data["words"]
    print(f"transcribing {wav.name} with faster-whisper {model_name} (first run downloads the model)...")
    words = transcribe(wav, model_name)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({**stamp, "words": words}, indent=1))
    return words


def merge_split_numbers(words: list[dict]) -> list[dict]:
    """Whisper sometimes splits "29,100" into "29" + ",100" (or "6" + ".85"). Join them back."""
    out = []
    for w in words:
        text = w["word"].strip()
        if out and re.match(r"^[.,]\d", text) and re.search(r"\d$", out[-1]["word"].strip()):
            out[-1] = {**out[-1], "word": out[-1]["word"].strip() + text, "end": w["end"]}
        else:
            out.append(dict(w))
    return out


# ---------------------------------------------------------------- alignment

@dataclass
class Item:
    id: str
    blocking: bool
    kind: str
    start: float
    end: float
    script: str
    heard: str


def _ts(t: float) -> str:
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:04.1f}"


def _item(kind, blocking, start, end, script, heard) -> Item:
    raw = f"{kind}|{script}|{heard}|{start:.1f}"
    return Item("n" + hashlib.sha1(raw.encode()).hexdigest()[:6], blocking, kind, start, end, script, heard)


def _span_text(toks):
    out = []
    for t in toks:
        if not out or out[-1] != t.text:
            out.append(t.text)
    return " ".join(out)


def same_sound(s_span, h_span) -> bool:
    """A spelling-only difference: the same words joined or split ("air wave"/"airwave") or a name
    spelled another way ("Rodrigues"/"Rodriguez"). Still listed as a note, but counted as matched
    (2026-11-12: three of these put a correct recording under the 95% bar)."""
    a = "".join(t.key for t in s_span)
    b = "".join(t.key for t in h_span)
    return a == b or (min(len(a), len(b)) >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def align(display: list[str], heard: list[dict]):
    """Return (per-display-word (start, end), review items, matched ratio)."""
    s_toks = tokenize([(w, None, None) for w in display])
    h_toks = tokenize([(w["word"], w["start"], w["end"]) for w in heard])
    sm = difflib.SequenceMatcher(None, [t.key for t in s_toks], [t.key for t in h_toks], autojunk=False)
    items, matched = [], 0
    times: list[tuple[float, float] | None] = [None] * len(s_toks)

    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for a, b in zip(range(i1, i2), range(j1, j2)):
                st, ht = s_toks[a], h_toks[b]
                times[a] = (ht.start, ht.end)
                matched += 1
                if st.key == "#NUM" and abs(st.value - ht.value) > st.place / 2 + 1e-9:
                    items.append(_item("number", True, ht.start, ht.end, st.text, ht.text))
            continue
        s_span, h_span = s_toks[i1:i2], h_toks[j1:j2]
        numeric = any(t.key == "#NUM" or t.key in UNIT_WORDS for t in s_span + h_span)
        if h_span:
            start, end = h_span[0].start, h_span[-1].end
        else:
            prev = next((times[k] for k in range(i1 - 1, -1, -1) if times[k]), None)
            start = end = prev[1] if prev else 0.0
        kind = {"replace": "changed wording", "delete": "skipped (in script, not heard)",
                "insert": "ad-lib (heard, not in script)"}[op]
        if numeric:
            kind = "number/unit " + kind
        items.append(_item(kind, numeric, start, end, _span_text(s_span), _span_text(h_span)))
        if op == "replace" and not numeric and same_sound(s_span, h_span):
            matched += len(s_span)   # "cannon fire"/"cannonfire", "Rodrigues"/"Rodriguez": the voice said it right
        if op == "replace":
            _spread(times, i1, i2, s_toks, h_span[0].start, h_span[-1].end)

    # remaining gaps (skipped words): spread between their matched neighbours
    k = 0
    last_end = heard[-1]["end"] if heard else 0.0
    while k < len(times):
        if times[k] is not None:
            k += 1
            continue
        j = k
        while j < len(times) and times[j] is None:
            j += 1
        lo = times[k - 1][1] if k > 0 else 0.0
        hi = times[j][0] if j < len(times) else max(lo, last_end)
        _spread(times, k, j, s_toks, lo, max(hi, lo))
        k = j

    word_times: list[tuple[float, float] | None] = [None] * len(display)
    for t, tm in zip(s_toks, times):
        for idx in t.src:
            cur = word_times[idx]
            word_times[idx] = tm if cur is None else (min(cur[0], tm[0]), max(cur[1], tm[1]))
    prev = (0.0, 0.0)
    for idx, tm in enumerate(word_times):  # punctuation-only words ride with the previous word
        tm = tm or prev
        start = max(tm[0], prev[0])
        word_times[idx] = (start, max(tm[1], start))
        prev = word_times[idx]
    ratio = matched / len(s_toks) if s_toks else 0.0
    return word_times, items, ratio


def _spread(times, i1, i2, toks, lo, hi):
    """Give tokens i1..i2 times inside [lo, hi], in proportion to their length."""
    weights = [len(toks[k].text) + 1 for k in range(i1, i2)]
    total = sum(weights) or 1
    t = lo
    for k, w in zip(range(i1, i2), weights):
        d = (hi - lo) * w / total
        times[k] = (t, t + d)
        t += d


# ---------------------------------------------------------------- SRT (D9)

def layout(words: list[str]) -> list[str] | None:
    """Fit words into at most 2 lines of 32 characters, balanced. None if they don't fit."""
    text = " ".join(words)
    if len(text) <= MAX_CHARS:
        return [text]
    best = None
    for cut in range(1, len(words)):
        a, b = " ".join(words[:cut]), " ".join(words[cut:])
        if len(a) <= MAX_CHARS and len(b) <= MAX_CHARS:
            score = max(len(a), len(b))
            if best is None or score < best[0]:
                best = (score, [a, b])
    return best[1] if best else None


def build_cues(display: list[str], times) -> list[tuple[float, float, list[str]]]:
    cues, cur = [], []

    def flush():
        if cur:
            words = [w for w, _ in cur]
            lines = layout(words) or [" ".join(words)]
            cues.append([cur[0][1][0], cur[-1][1][1], lines])
            cur.clear()

    for w, tm in zip(display, times):
        w = w.replace("**", "").replace("__", "")
        if cur and tm[0] - cur[-1][1][1] > PAUSE_SPLIT:
            flush()
        elif cur and layout([x for x, _ in cur] + [w]) is None:
            # full: break after the last comma if the rest still fits with this word
            k = max((i for i, (x, _) in enumerate(cur[:-1]) if x.endswith((",", ";", ":"))), default=None)
            rest = cur[k + 1:] if k is not None else []
            if rest and layout([x for x, _ in rest] + [w]):
                head = cur[:k + 1]
                cur[:] = head
                flush()
                cur.extend(rest)
            else:
                flush()
        cur.append((w, tm))
        if re.search(r"[.!?…][\"”')\]]*$", w):
            flush()
    flush()
    for k, cue in enumerate(cues):  # readable minimum length, never overlapping the next cue
        nxt = cues[k + 1][0] if k + 1 < len(cues) else cue[1] + 1.0
        cue[1] = min(max(cue[1], cue[0] + 0.8), nxt)
        cue[1] = max(cue[1], cue[0])
    return [tuple(c) for c in cues]


def srt_time(t: float) -> str:
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(cues) -> str:
    out = []
    for n, (start, end, lines) in enumerate(cues, 1):
        out += [str(n), f"{srt_time(start)} --> {srt_time(end)}", *lines, ""]
    return "\n".join(out)


# ---------------------------------------------------------------- main

def review_text(stem, script, items, accepted, ratio, result) -> str:
    out = [f"Caption review: {stem} vs {script}", f"Generated {datetime.now():%Y-%m-%d %H:%M}",
           f"Matched {ratio:.0%} of script words.", ""]
    blocking = [i for i in items if i.blocking and i.id not in accepted]
    acc = [i for i in items if i.blocking and i.id in accepted]
    notes = [i for i in items if not i.blocking]
    out.append("BLOCKING (fix the recording or script, or listen and confirm with --accept <id>):")
    out += [f"  [{i.id}] {_ts(i.start)}  {i.kind}: script \"{i.script}\" / heard \"{i.heard}\"" for i in blocking] \
        or ["  none"]
    out += ["", "ACCEPTED after listening:"]
    out += [f"  [{i.id}] {_ts(i.start)}  {i.kind}: script \"{i.script}\" / heard \"{i.heard}\" "
            f"(accepted {datetime.now():%Y-%m-%d})" for i in acc] or ["  none"]
    out += ["", "NOTES (not blocking; captions show the script wording):"]
    out += [f"  {_ts(i.start)}-{_ts(i.end)}  {i.kind}: script \"{i.script}\" / heard \"{i.heard}\""
            for i in notes] or ["  none"]
    out += ["", f"Result: {result}", ""]
    return "\n".join(out)


def run(wav: Path, script: Path, out: Path | None = None, accept=(), model=DEFAULT_MODEL,
        words_json: Path | None = None) -> int:
    wav, script = Path(wav), Path(script)
    if not script.exists():
        print(f"error: script not found: {script}", file=sys.stderr)
        return 2
    text = script.read_text()
    if "{{" in text:
        print("error: this script still has {{placeholders}}. Pass the rendered copy from "
              ".tmp/episodes/<slug>/ (run whatif_calc first).", file=sys.stderr)
        return 2
    if not words_json and not wav.exists():
        print(f"error: audio not found: {wav}", file=sys.stderr)
        return 2
    out = Path(out) if out else script.parent / "captions"
    out.mkdir(parents=True, exist_ok=True)
    stem = wav.stem
    heard = merge_split_numbers(load_words(wav, out / f"{stem}.words.json", model, words_json))
    display = script_words(text)
    if not display:
        print("error: the script has no spoken words", file=sys.stderr)
        return 2

    times, items, ratio = align(display, heard)
    if ratio < MIN_MATCH_RATIO:
        items.insert(0, _item("cut mismatch", True, 0.0, 0.0, script.name,
                              f"only {ratio:.0%} of script words heard; wrong stem or wrong cut?"))
    accepted = set(accept)
    unknown = accepted - {i.id for i in items if i.blocking}
    for u in sorted(unknown):
        print(f"warning: --accept {u} doesn't match any blocking item in this run", file=sys.stderr)
    blocking = [i for i in items if i.blocking and i.id not in accepted]

    srt_path = out / f"{stem}.srt"
    if blocking:
        if srt_path.exists():
            srt_path.unlink()  # never leave a stale SRT next to a failed review
        result = f"SRT NOT written: {len(blocking)} blocking item(s)"
    else:
        srt_path.write_text(to_srt(build_cues(display, times)))
        result = f"SRT written to {srt_path}"
    review = out / f"{stem}.review.txt"
    review.write_text(review_text(stem, script.name, items, accepted, ratio, result))
    print(f"{result}. Review: {review}")
    for i in blocking:
        print(f"  [{i.id}] {_ts(i.start)} {i.kind}: script \"{i.script}\" / heard \"{i.heard}\"",
              file=sys.stderr)
    return 1 if blocking else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("voice_stem", type=Path)
    ap.add_argument("cut_script", type=Path)
    ap.add_argument("--out", type=Path, help="output folder (default: <script folder>/captions)")
    ap.add_argument("--accept", action="append", default=[], metavar="ID",
                    help="confirm a blocking item after listening (repeatable)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"faster-whisper model (default {DEFAULT_MODEL})")
    ap.add_argument("--words-json", type=Path, help="use saved Whisper words instead of transcribing")
    args = ap.parse_args(argv)
    return run(args.voice_stem, args.cut_script, args.out, args.accept, args.model, args.words_json)


if __name__ == "__main__":
    sys.exit(main())
