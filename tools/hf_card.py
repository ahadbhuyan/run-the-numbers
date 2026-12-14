#!/usr/bin/env python3
"""hf_card: animated math cards for Shorts, rendered with HyperFrames (HTML -> MP4).

Same content as the still card from whatif_calc.py (title, result, metric, formula, legend,
assumptions), but the result counts up to its exact value and the rest arrives in reading order.
make_video.py uses it when visuals.yaml has `card_style: animated`; each card is rendered at the
exact length of its voice line and cached, so a re-render with the same text and length is free.

Preview one card (writes the MP4 and a 4-frame sheet next to it):
    .venv/bin/python tools/hf_card.py <slug> <result_key> [--seconds 7]

Needs the pinned npm packages (npm install in the workspace root): hyperframes, gsap.
Telemetry, skill installs and update checks are switched off for every call.
Exit codes: 0 ok, 1 render failed, 2 missing input.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

VERSION = "3"            # bump when the template changes, so cached cards re-render (3 = wait for images before fitting)
FPS = 30
W, H = 1080, 1920
GSAP = ROOT / "node_modules" / "gsap" / "dist" / "gsap.min.js"
ENV = {"HYPERFRAMES_NO_TELEMETRY": "1", "HYPERFRAMES_SKIP_SKILLS": "1",
       "HYPERFRAMES_NO_UPDATE_CHECK": "1", "DO_NOT_TRACK": "1"}
# Brand v2 (2026-10-28): colours, fonts and the mark live in brand.py, shared with the still card.
from brand import FONT_FILES, FONTS, INK, LINE, MUTED, PAPER, SIGNAL, mathtext_png  # noqa: E402
from brand import MARK_SVG as MARK  # noqa: E402
# Content stays in x 84-944, y 200-1240: captions start at 1300, YouTube's title/subscribe overlay covers
# the bottom ~370 px and its like/comment buttons sit right of x ~950.
LEFT, TOP, WIDTH, BOTTOM = 84, 200, 860, 1240
REVEAL_END = 3.3         # seconds the full reveal takes before the hold (compressed on short cards)

NUM = re.compile(r"^(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?P<rest>(?:\s.*)?)$")


class CardError(Exception):
    pass


def count_spec(display: str) -> dict | None:
    """How to count up to a display string like '460 million tons' or '1,200 miles'.
    None when it doesn't start with a plain number (then the result just appears)."""
    m = NUM.match(display.strip())
    if not m or re.search(r"\d", m.group("rest")):
        return None  # "1 in 5", "3 to 4 days": counting the first number alone would read wrong
    num = m.group("num")
    decimals = len(num.split(".")[1]) if "." in num else 0
    return {"target": float(num.replace(",", "")), "decimals": decimals,
            "commas": "," in num, "rest": m.group("rest"), "display": display}


def timings(duration: float) -> dict:
    """Reveal times in seconds, squeezed when the card is on screen only briefly."""
    s = min(1.0, max(0.35, (duration - 0.6) / REVEAL_END))
    base = {"count": 0.15, "count_len": 1.4, "metric": 1.6, "formula": 2.0, "legend": 2.4, "notes": 2.8}
    return {k: round(v * s, 3) for k, v in base.items()}


# sounds (tools/sfx.py): a soft data tick while the number counts up, a pop when it lands.
# The pop rotates three takes and the tick two stretches of its file, so cards in a row differ.
CARD_POPS = ("pop_glass", "pop_bubbly", "pop_confirm")
CARD_POP_TRIM = {"pop_glass": -2.0}   # the spikiest pop: 0.4 dB too close under speech in the DART Short
CARD_TICK, CARD_TICK_FROM = "count_data", (0.0, 3.0)


def card_sfx(card: dict, duration: float, take: int = 0, style: str = "animated") -> list[dict]:
    """Sound cues for one animated card (t = seconds from the card's start), timed to its reveals.
    The doc style adds a soft whoosh as the paper note with the formula slides in."""
    import sfx
    t = timings(duration)
    count = count_spec(card["display"])
    cues = []
    if count:
        frm = CARD_TICK_FROM[take % len(CARD_TICK_FROM)]
        # 3 dB under the tick role: the count runs while the narrator says the number (DART Short, 2026-10-30)
        cues.append(sfx.cue(CARD_TICK, t["count"], "tick", peak=frm, frm=frm,
                            cut_at=t["count"] + t["count_len"], trim=-3))
    land = t["count"] + (t["count_len"] if count else 0.0)
    pop = CARD_POPS[take % len(CARD_POPS)]
    cues.append(sfx.cue(pop, land, "pop", trim=CARD_POP_TRIM.get(pop, 0.0)))
    if style == "doc":
        cues.append(sfx.cue("whoosh_soft", max(0.0, t["formula"] - 0.15), "whoosh", trim=-6))
    return [c for c in cues if c]


def page(card: dict, duration: float, has_legend: bool, style: str = "animated") -> str:
    if style == "doc":
        return doc_page(card, duration, has_legend)
    t = timings(duration)
    count = count_spec(card["display"])
    e = html.escape
    data = json.dumps({"count": count, "display": card["display"], "t": t, "D": duration,
                       "top": TOP, "bottom": BOTTOM, "width": WIDTH})
    metric = f'<div id="metric">({e(card["metric"])})</div>' if card["metric"] else ""
    legend = '<img id="legend" src="assets/legend.png" alt="">' if has_legend else ""
    faces = "\n".join(
        f'  @font-face {{ font-family: "{fam}"; src: url(assets/fonts/{f}); font-weight: {wt}; }}'
        for f, fam, wt in (("BigShoulders-Bold.ttf", "BS", 700), ("GeistMono-Regular.ttf", "GM", 400),
                           ("GeistMono-Bold.ttf", "GM", 700)))
    return f"""<!doctype html>
<html lang="en" data-resolution="portrait">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width={W}, height={H}" />
<script src="assets/gsap.min.js"></script>
<style>
{faces}
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: {INK}; }}
  #root {{ position: relative; width: 100%; height: 100%; }}
  #stage {{ position: absolute; inset: 0; background: {INK}; }}
  #push {{ position: absolute; inset: 0; transform-origin: 50% 40%; }}
  #wrap {{ position: absolute; left: {LEFT}px; top: {TOP}px; width: {WIDTH}px; transform-origin: 0 0; }}
  #brand {{ display: flex; align-items: center; gap: 20px; font-family: "GM"; font-size: 24px;
            letter-spacing: .14em; text-transform: uppercase; color: {MUTED}; }}
  #title {{ margin-top: 50px; font-family: "BS"; font-weight: 700; font-size: 78px; line-height: 1.04;
            letter-spacing: .01em; color: {PAPER}; }}
  #big {{ margin-top: 34px; display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 30px; }}
  #num {{ font-family: "GM"; font-weight: 700; font-size: 240px; line-height: .95; color: {SIGNAL};
          letter-spacing: -0.045em; white-space: nowrap; text-align: right; font-variant-numeric: tabular-nums; }}
  #unit {{ font-family: "BS"; font-weight: 700; font-size: 104px; line-height: 1; color: {PAPER};
           letter-spacing: .02em; text-transform: uppercase; }}
  #metric {{ margin-top: 14px; font-family: "GM"; font-size: 34px; color: {MUTED}; }}
  #rule {{ margin: 42px 0 36px; height: 3px; background: {LINE}; transform-origin: 0 50%; }}
  #formula {{ display: block; max-width: {WIDTH}px; max-height: 140px; }}
  #legend {{ display: block; max-width: {WIDTH}px; max-height: 220px; margin-top: 26px; }}
  #notes {{ margin-top: 30px; font-family: "GM"; font-size: 27px; line-height: 1.45; color: {MUTED}; }}
  #footer {{ margin-top: 16px; font-family: "GM"; font-size: 22px; letter-spacing: .1em; text-transform: uppercase;
             color: {MUTED}; opacity: .75; }}
</style>
</head>
<body>
<div id="root" data-composition-id="card" data-start="0" data-duration="{duration:.3f}" data-width="{W}" data-height="{H}">
  <div id="stage" class="clip" data-start="0" data-duration="{duration:.3f}" data-track-index="0">
    <div id="push"><div id="wrap">
      <div id="brand">{MARK}Run The Numbers Math</div>
      <div id="title">{e(card["title"])}</div>
      <div id="big"><span id="num">{e(card["display"])}</span><span id="unit"></span></div>
      {metric}
      <div id="rule"></div>
      <img id="formula" src="assets/formula.png" alt="">
      {legend}
      <div id="notes">{e(card["notes"])}</div>
      <div id="footer">Sources in the description</div>
    </div></div>
  </div>
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  const CARD = {data};
  function fmt(v) {{
    const c = CARD.count;
    if (c.commas) return v.toLocaleString("en-US", {{ minimumFractionDigits: c.decimals, maximumFractionDigits: c.decimals }});
    return v.toFixed(c.decimals);
  }}
  function build() {{
    const num = document.getElementById("num"), unit = document.getElementById("unit");
    const c = CARD.count;
    // final text first, so every size below is measured on what the card ends with
    num.textContent = c ? fmt(c.target) : CARD.display;
    unit.textContent = c ? c.rest.trim() : "";
    let size = 240;
    while (num.offsetWidth > CARD.width && size > 40) {{ size *= 0.92; num.style.fontSize = size + "px"; }}
    num.style.width = num.offsetWidth + "px";      // fixed box: the unit doesn't move while digits count up
    // everything must end above the captions; shrink the whole block if a long card would reach them
    const wrap = document.getElementById("wrap");
    const room = CARD.bottom - CARD.top;
    if (wrap.offsetHeight > room) wrap.style.transform = "scale(" + (room / wrap.offsetHeight).toFixed(4) + ")";
    const t = CARD.t;
    const tl = gsap.timeline({{ paused: true }});
    tl.fromTo("#push", {{ scale: 1 }}, {{ scale: 1.03, duration: CARD.D, ease: "none" }}, 0);
    tl.fromTo("#big", {{ y: 30 }}, {{ y: 0, duration: 0.5, ease: "expo.out" }}, t.count);
    if (c) {{
      const box = {{ v: 0 }};
      num.textContent = fmt(0);
      tl.fromTo(box, {{ v: 0 }}, {{ v: c.target, duration: t.count_len, ease: "power2.out",
        onUpdate: function () {{ num.textContent = this.progress() >= 1 ? fmt(c.target) : fmt(box.v); }} }}, t.count);
      tl.fromTo("#unit", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25, ease: "power2.out" }}, t.count);
    }} else {{
      tl.fromTo("#big", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25, ease: "power2.out" }}, t.count);
    }}
    const reveal = (sel, at) => {{
      if (!document.querySelector(sel)) return;
      tl.fromTo(sel, {{ opacity: 0, filter: "blur(8px)" }},
                {{ opacity: 1, filter: "blur(0px)", duration: 0.22, ease: "power4.out" }}, at);
    }};
    reveal("#metric", t.metric);
    tl.fromTo("#rule", {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.4, ease: "power3.out" }}, t.formula - 0.15);
    reveal("#formula", t.formula);
    reveal("#legend", t.legend);
    reveal("#notes", t.notes);
    reveal("#footer", t.notes + 0.1);
    window.__timelines["card"] = tl;
  }}
  // measure only once fonts AND the formula/legend images are in: a renderer that measured early skipped
  // the fit-to-room shrink, so every 4th frame came out bigger (the card "glitched" small/big, 2026-10-30)
  const imgs = Array.from(document.images).map((im) => im.decode().catch(() => {{}}));
  Promise.all([document.fonts.ready, ...imgs]).then(build);
</script>
</body>
</html>
"""


# Doc style (2026-11-08, documentary collage): gold serif number on black film grain, the formula on a
# taped paper note. Same content, timings and fit-to-room rule as the animated card.
STYLES = ("animated", "doc")
DOC_INK, DOC_SOFT = "#1C1A17", "#4A453D"
DOC_FONT = "PlayfairDisplay.ttf"


def doc_page(card: dict, duration: float, has_legend: bool) -> str:
    t = timings(duration)
    e = html.escape
    data = json.dumps({"count": count_spec(card["display"]), "display": card["display"], "t": t, "D": duration,
                       "top": TOP, "bottom": BOTTOM, "width": WIDTH})
    metric = f'<div id="metric">{e(card["metric"])}</div>' if card["metric"] else ""
    legend = '<img id="legend" src="assets/legend.png" alt="">' if has_legend else ""
    return f"""<!doctype html>
<html lang="en" data-resolution="portrait">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width={W}, height={H}" />
<script src="assets/gsap.min.js"></script>
<style>
  @font-face {{ font-family: "PF"; src: url(assets/fonts/{DOC_FONT}); font-weight: 400 900; }}
  @font-face {{ font-family: "GM"; src: url(assets/fonts/GeistMono-Regular.ttf); font-weight: 400; }}
  @font-face {{ font-family: "GM"; src: url(assets/fonts/GeistMono-Bold.ttf); font-weight: 700; }}
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: #070707; }}
  #root {{ position: relative; width: 100%; height: 100%; }}
  #stage {{ position: absolute; inset: 0; background: #070707; overflow: hidden; }}
  #push {{ position: absolute; inset: 0; transform-origin: 50% 40%; }}
  #wrap {{ position: absolute; left: {LEFT}px; top: {TOP}px; width: {WIDTH}px; transform-origin: 0 0; }}
  #kick {{ font-family: "GM"; font-size: 26px; letter-spacing: .16em; text-transform: uppercase; color: #FFB13B; }}
  #title {{ margin-top: 26px; font-family: "PF"; font-weight: 700; font-size: 62px; line-height: 1.12; color: #F4F1EA;
            text-shadow: 0 0 22px rgba(255,255,255,.18); }}
  #big {{ margin-top: 30px; display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 26px; }}
  #num {{ font-family: "PF"; font-weight: 900; font-size: 220px; line-height: 1.02; letter-spacing: -0.02em;
          white-space: nowrap; text-align: right; font-variant-numeric: lining-nums tabular-nums;
          background: linear-gradient(180deg, #FFE7A3 0%, #F2B33D 45%, #B9761C 100%);
          -webkit-background-clip: text; background-clip: text; color: transparent;
          filter: drop-shadow(0 0 26px rgba(255,170,50,.35)); }}
  #unit {{ font-family: "GM"; font-weight: 700; font-size: 54px; letter-spacing: .1em; text-transform: uppercase; color: #CFC6B4; }}
  #metric {{ margin-top: 10px; font-family: "GM"; font-size: 32px; color: #B8B0A2; }}
  #note {{ position: relative; margin-top: 54px; background: #F4F1EA; padding: 44px 46px 38px;
           box-shadow: 0 18px 40px rgba(0,0,0,.55); transform-origin: 30% 0; }}
  .tape {{ position: absolute; width: 150px; height: 42px; background: rgba(236,226,196,.82);
           box-shadow: 0 2px 4px rgba(0,0,0,.15); }}
  #formula {{ display: block; max-width: {WIDTH - 92}px; max-height: 130px; }}
  #legend {{ display: block; max-width: {WIDTH - 92}px; max-height: 170px; margin-top: 24px; }}
  #notes {{ margin-top: 24px; font-family: "GM"; font-size: 25px; line-height: 1.45; color: {DOC_SOFT}; }}
  #footer {{ margin-top: 26px; font-family: "GM"; font-size: 22px; letter-spacing: .1em; text-transform: uppercase;
             color: #8C857A; }}
  #grain {{ position: absolute; inset: 0; width: {W}px; height: {H}px; pointer-events: none; mix-blend-mode: overlay; opacity: .3; }}
  #vig {{ position: absolute; inset: 0; pointer-events: none;
          background: radial-gradient(ellipse at 50% 38%, rgba(0,0,0,0) 45%, rgba(0,0,0,.6) 100%); }}
</style>
</head>
<body>
<div id="root" data-composition-id="card" data-start="0" data-duration="{duration:.3f}" data-width="{W}" data-height="{H}">
  <div id="stage" class="clip" data-start="0" data-duration="{duration:.3f}" data-track-index="0">
    <div id="push"><div id="wrap">
      <div id="kick">Run The Numbers &middot; the math</div>
      <div id="title">{e(card["title"])}</div>
      <div id="big"><span id="num">{e(card["display"])}</span><span id="unit"></span></div>
      {metric}
      <div id="note">
        <div class="tape" style="left: -30px; top: -18px; transform: rotate(-28deg);"></div>
        <div class="tape" style="right: -26px; top: -14px; transform: rotate(24deg);"></div>
        <img id="formula" src="assets/formula.png" alt="">
        {legend}
        <div id="notes">{e(card["notes"])}</div>
      </div>
      <div id="footer">Sources in the description</div>
    </div></div>
    <canvas id="grain" width="540" height="960"></canvas>
    <div id="vig"></div>
  </div>
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  const CARD = {data};
  function fmt(v) {{
    const c = CARD.count;
    if (c.commas) return v.toLocaleString("en-US", {{ minimumFractionDigits: c.decimals, maximumFractionDigits: c.decimals }});
    return v.toFixed(c.decimals);
  }}
  function mulberry32(a) {{ return () => {{ a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }}; }}
  const tiles = Array.from({{ length: 6 }}, (_, n) => {{
    const c = document.createElement("canvas"); c.width = 540; c.height = 960;
    const g = c.getContext("2d"), d = g.createImageData(540, 960), r = mulberry32(100 + n);
    for (let i = 0; i < d.data.length; i += 4) {{ const v = 128 + (r() - 0.5) * 120; d.data[i] = d.data[i + 1] = d.data[i + 2] = v; d.data[i + 3] = 255; }}
    g.putImageData(d, 0, 0); return c; }});
  function grain(sec) {{             // film grain from time alone, changes 24 times a second
    const g = document.getElementById("grain").getContext("2d");
    g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = 1;
    g.drawImage(tiles[Math.floor(sec * 24) % tiles.length], 0, 0);
  }}
  function build() {{
    const num = document.getElementById("num"), unit = document.getElementById("unit");
    const c = CARD.count;
    num.textContent = c ? fmt(c.target) : CARD.display;
    unit.textContent = c ? c.rest.trim() : "";
    let size = 220;
    while (num.offsetWidth > CARD.width && size > 40) {{ size *= 0.92; num.style.fontSize = size + "px"; }}
    num.style.width = num.offsetWidth + "px";
    const wrap = document.getElementById("wrap");
    const room = CARD.bottom - CARD.top;
    if (wrap.offsetHeight > room) wrap.style.transform = "scale(" + (room / wrap.offsetHeight).toFixed(4) + ")";
    const t = CARD.t;
    const tl = gsap.timeline({{ paused: true }});
    const clock = {{ s: 0 }};
    grain(0);
    tl.fromTo(clock, {{ s: 0 }}, {{ s: CARD.D, duration: CARD.D, ease: "none", onUpdate: () => grain(clock.s) }}, 0);
    tl.fromTo("#push", {{ scale: 1 }}, {{ scale: 1.035, duration: CARD.D, ease: "none" }}, 0);
    tl.fromTo("#big", {{ y: 30 }}, {{ y: 0, duration: 0.5, ease: "expo.out" }}, t.count);
    if (c) {{
      const box = {{ v: 0 }};
      num.textContent = fmt(0);
      tl.fromTo(box, {{ v: 0 }}, {{ v: c.target, duration: t.count_len, ease: "power2.out",
        onUpdate: function () {{ num.textContent = this.progress() >= 1 ? fmt(c.target) : fmt(box.v); }} }}, t.count);
      tl.fromTo("#unit", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25, ease: "power2.out" }}, t.count);
    }} else {{
      tl.fromTo("#big", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25, ease: "power2.out" }}, t.count);
    }}
    const reveal = (sel, at) => {{
      if (!document.querySelector(sel)) return;
      tl.fromTo(sel, {{ opacity: 0, filter: "blur(8px)" }},
                {{ opacity: 1, filter: "blur(0px)", duration: 0.22, ease: "power4.out" }}, at);
    }};
    reveal("#metric", t.metric);
    tl.fromTo("#note", {{ opacity: 0, y: 160, rotation: 5 }},
              {{ opacity: 1, y: 0, rotation: -1.6, duration: 0.5, ease: "expo.out" }}, t.formula - 0.15);
    reveal("#footer", t.notes + 0.1);
    window.__timelines["card"] = tl;
  }}
  const imgs = Array.from(document.images).map((im) => im.decode().catch(() => {{}}));
  Promise.all([document.fonts.load('900 220px "PF"'), document.fonts.load('700 62px "PF"'), document.fonts.ready, ...imgs]).then(build);
</script>
</body>
</html>
"""


def card_key(card: dict, frames: int, style: str = "animated") -> str:
    data = {"card": card, "frames": frames, "v": VERSION, "size": [W, H]}
    if style != "animated":
        data["style"] = style     # only for new styles, so animated cards already cached stay valid
    blob = json.dumps(data, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:10]


def build_project(card: dict, duration: float, proj: Path, style: str = "animated") -> Path:
    if style not in STYLES:
        raise CardError(f"unknown card style {style!r} ({', '.join(STYLES)})")
    if not GSAP.exists():
        raise CardError(f"missing {GSAP.relative_to(ROOT)}: run `npm install` in the workspace root")
    if proj.exists():
        shutil.rmtree(proj)
    (proj / "assets").mkdir(parents=True)
    shutil.copy(GSAP, proj / "assets" / "gsap.min.js")
    (proj / "assets" / "fonts").mkdir()
    doc = style == "doc"
    for f in FONT_FILES + ((DOC_FONT,) if doc else ()):
        shutil.copy(FONTS / f, proj / "assets" / "fonts" / f)
    mathtext_png([card["tex"]], 50, DOC_INK if doc else PAPER, proj / "assets" / "formula.png")
    if card["legend"]:
        mathtext_png(card["legend"], 30, DOC_SOFT if doc else MUTED, proj / "assets" / "legend.png")
    (proj / "index.html").write_text(page(card, duration, bool(card["legend"]), style))
    return proj


def _cli(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    npx = shutil.which("npx")
    if not npx:
        raise CardError("npx not found (install Node.js)")
    return subprocess.run([npx, "--no-install", "hyperframes", *args], cwd=ROOT, capture_output=True,
                          text=True, timeout=timeout, env={**os.environ, **ENV})


def render_card_video(card: dict, duration: float, cache: Path, style: str = "animated") -> Path:
    """MP4 of the animated card, exactly `duration` seconds at 30 fps. Cached by content + length + style."""
    frames = max(1, int(round(duration * FPS)))
    duration = frames / FPS
    key = card_key(card, frames, style)
    out = cache / f"{key}.mp4"
    if out.exists() and out.stat().st_size > 0:
        return out
    proj = build_project(card, duration, cache / key, style)
    r = _cli(["check", str(proj), "--json"], timeout=300)
    try:
        report = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise CardError(f"hyperframes check gave no report: {(r.stderr or r.stdout)[-600:]}") from None
    if not report.get("ok"):
        raise CardError(f"hyperframes check failed for {proj}: {json.dumps(report)[:1200]}")
    tmp = cache / f"{key}.partial.mp4"
    r = _cli(["render", str(proj), "--quality", "looks", "--fps", str(FPS), "--output", str(tmp)])
    if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        raise CardError(f"hyperframes render failed: {(r.stderr or r.stdout)[-1200:]}")
    tmp.rename(out)
    return out


def load_card(slug: str, key: str) -> dict:
    import whatif_calc
    ep_path = ROOT / "episodes" / slug / "episode.yaml"
    numbers = ROOT / ".tmp" / "episodes" / slug / "numbers.json"
    if not numbers.exists():
        raise CardError(f"missing {numbers.relative_to(ROOT)} (run whatif_calc.py first)")
    ep = whatif_calc.load_episode(ep_path)
    records = json.loads(numbers.read_text())["numbers"]
    if key not in ep["results"] or not ep["results"][key].get("headline"):
        raise CardError(f"{key} is not a headline result in {ep_path.relative_to(ROOT)}")
    return whatif_calc.card_text(key, ep, records)


def cache_dir(slug: str) -> Path:
    return ROOT / ".tmp" / "episodes" / slug / "cards_anim"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("key", help="headline result key, as in [Card: key]")
    ap.add_argument("--seconds", type=float, default=7.0)
    ap.add_argument("--style", choices=STYLES, default="animated")
    a = ap.parse_args(argv)
    try:
        card = load_card(a.slug, a.key)
        mp4 = render_card_video(card, a.seconds, cache_dir(a.slug), a.style)
    except (CardError, subprocess.TimeoutExpired) as e:
        print(f"hf_card: {e}", file=sys.stderr)
        return 2 if "missing" in str(e) else 1
    sheet = mp4.with_suffix(".sheet.jpg")
    n = int(round(a.seconds * FPS))
    picks = "+".join(f"eq(n\\,{f})" for f in (0, n // 6, n // 3, n - 1))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mp4), "-vf",
                    f"select='{picks}',scale=270:-1,tile=4x1", "-frames:v", "1", str(sheet)], check=False)
    print(f"wrote {mp4.relative_to(ROOT)}\nsheet {sheet.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
