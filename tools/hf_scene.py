#!/usr/bin/env python3
"""hf_scene: 3D explainer scenes for Shorts, rendered with HyperFrames + Three.js (HTML -> MP4).

A scene is a hand-written HTML template, episodes/<slug>/scenes/<name>.html, that draws every
frame from time alone (Three.js skills + the rules in .claude/skills/threejs-*/SOURCE.md). This
tool fills in the length and the episode's numbers, copies in local three.js, the brand fonts and
tools/textures/, checks it, renders it and caches the MP4, like tools/hf_card.py does for cards.

In visuals.yaml a scene is a list item:  n9: [scene:tunnel/open]   card:x: [scene:tunnel/real]
("/part" is optional; the template reads window.SCENE.part). make_video.py renders it at exactly
the time its segment has left, so a scene never repeats or gets cut short.

Template contract:
  - `__DURATION__` wherever the length goes (data-duration on the root and its clip)
  - `/*__SCENE__*/null` where the data goes: {"duration", "part", "numbers": numbers.json records}
  - <html> ... data-no-timeline on the root, an hf-seek listener, window.__hf.buildReady.scene
  - assets/three.module.js (import map), assets/fonts/*, assets/textures/*; nothing from the network

Sound: an optional <script type="application/json" id="sfx"> block, {"<part>": [cue, ...]}, where a cue is
  {"sound": "whoosh_deep", "at": "1.3*dur/6.2", "role": "whoosh", "until": "dur-1", "from": 0, "len": 1.4,
   "peak": 0.9, "trim": 0}
  sound = a file in tools/sfx/ (no extension); role = hit, whoosh, swell, pop or tick (sets the level,
  see tools/sfx.py); at/until = seconds, may use dur, numbers, + - * / and min/max. The sound's peak
  (measured, or `peak`) lands one frame after `at`. trim = dB on top of the role, rarely needed.
  make_video.py mixes the cues under the voice. The scene MP4 itself stays silent.

A scene item may end in @seconds (scene:tunnel/past@3.1): it plays that long and the segment's next
items fill the rest. Without it, a scene takes all the time its segment has left.

Preview one scene (writes the MP4 and a 6-frame sheet next to it):
    .venv/bin/python tools/hf_scene.py <slug> <name>[/part] [--seconds 7]
Quick look without rendering (a few seconds; use while building a scene):
    .venv/bin/python tools/hf_scene.py <slug> <name>[/part] --seconds 4.6 --at 0.3,1.5,3.4,4.5
    -> .tmp/episodes/<slug>/scenes_anim/<name>-<part>.snap.jpg, the frames side by side
Exit codes: 0 ok, 1 render failed, 2 missing input.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

VERSION = "1"            # bump when the shared assets or the contract change, so cached scenes re-render
FPS = 30
THREE = ROOT / "node_modules" / "three" / "build"
THREE_FILES = ("three.module.js", "three.core.js")
TEXTURES = ROOT / "tools" / "textures"
SFX_BLOCK = re.compile(r'<script type="application/json" id="sfx">(.*?)</script>', re.S)
ENV = {"HYPERFRAMES_NO_TELEMETRY": "1", "HYPERFRAMES_SKIP_SKILLS": "1",
       "HYPERFRAMES_NO_UPDATE_CHECK": "1", "DO_NOT_TRACK": "1"}
SPEC = re.compile(r"^scene:([a-z][a-z0-9_-]*)(?:/([a-z][a-z0-9_-]*))?(?:@(\d+(?:\.\d+)?))?$")
from brand import FONT_FILES, FONTS  # noqa: E402


class SceneError(Exception):
    pass


def parse_spec(item: str) -> tuple[str, str | None] | None:
    """'scene:tunnel/open' -> ('tunnel', 'open'); anything that isn't a scene item -> None."""
    m = SPEC.match(item.strip()) if isinstance(item, str) else None
    return (m.group(1), m.group(2)) if m else None


def scene_length(item: str) -> float | None:
    """'scene:tunnel/past@3.1' -> 3.1 (the scene plays 3.1 s, then the segment's next items); else None."""
    m = SPEC.match(item.strip()) if isinstance(item, str) else None
    return float(m.group(3)) if m and m.group(3) else None


def template_path(slug: str, name: str) -> Path:
    return ROOT / "episodes" / slug / "scenes" / f"{name}.html"


def fill(template: str, duration: float, part: str | None, numbers: dict) -> str:
    """The template with its length and data filled in. Refuses a template that breaks the contract."""
    for token in ("__DURATION__", "/*__SCENE__*/null"):
        if token not in template:
            raise SceneError(f"scene template has no {token}")
    if re.search(r"https?://", re.sub(r"<!--.*?-->", "", template, flags=re.S)):
        raise SceneError("scene template loads something from the network; use local assets only")
    if "Math.random" in template or "requestAnimationFrame" in template or "setAnimationLoop" in template:
        raise SceneError("scene template must draw from hf-seek time only (no Math.random or animation loops)")
    data = json.dumps({"duration": duration, "part": part, "numbers": numbers})
    return template.replace("__DURATION__", f"{duration:.3f}").replace("/*__SCENE__*/null", data)


def scene_key(template: str, duration_frames: int, part: str | None, numbers: dict) -> str:
    template = SFX_BLOCK.sub("", template)       # sounds don't change the picture: no re-render for them
    blob = json.dumps({"t": template, "f": duration_frames, "p": part, "n": numbers, "v": VERSION}, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:10]


def _time(expr, dur: float) -> float:
    """'max(2.5, dur-1)' -> seconds. Only numbers, dur, + - * / and min/max."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id == "dur":
            return dur
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            a, b = ev(n.left), ev(n.right)
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b, ast.Div: a / b if b else 0.0}[type(n.op)]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("min", "max") and n.args:
            return (min if n.func.id == "min" else max)(ev(a) for a in n.args)
        raise SceneError(f"sound cue time {expr!r}: only numbers, dur, + - * / and min/max")
    try:
        return ev(ast.parse(str(expr), mode="eval"))
    except SyntaxError:
        raise SceneError(f"sound cue time {expr!r} doesn't parse") from None


def sfx_cues(template: str, part: str | None, duration: float) -> list[dict]:
    """Sound cues of one scene part (tools/sfx.py cue dicts), t = seconds from the scene's start.
    A sound may run past the scene's end; make_video.py mixes it in place and sets its level."""
    import sfx
    m = SFX_BLOCK.search(template)
    if not m:
        return []
    try:
        block = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise SceneError(f"sound cue block isn't valid JSON: {e}") from None
    cues = []
    for c in block.get(part or "default", []):
        if "role" not in c:
            raise SceneError(f"sound cue {c.get('sound')!r} has no role ({', '.join(sfx.ROLE_DB)})")
        try:
            q = sfx.cue(c["sound"], _time(c["at"], duration), c["role"],
                        peak=float(c["peak"]) if "peak" in c else None, frm=float(c.get("from", 0)),
                        length=float(c["len"]) if "len" in c else None,
                        cut_at=_time(c["until"], duration) if "until" in c else None, trim=float(c.get("trim", 0)))
        except sfx.SfxError as e:
            raise SceneError(str(e)) from None
        if q:
            cues.append(q)
    return cues


def scene_sfx(slug: str, item: str, duration: float) -> list[dict]:
    """sfx_cues for a visuals.yaml scene item, at the frame-exact length render_scene uses."""
    spec = parse_spec(item if item.startswith("scene:") else f"scene:{item}")
    if not spec:
        raise SceneError(f"not a scene item: {item!r}")
    tpl = template_path(slug, spec[0])
    if not tpl.exists():
        raise SceneError(f"missing {tpl.relative_to(ROOT)}")
    return sfx_cues(tpl.read_text(), spec[1], max(1, int(round(duration * FPS))) / FPS)


def build_project(html: str, proj: Path) -> Path:
    missing = [f for f in THREE_FILES if not (THREE / f).exists()]
    if missing:
        raise SceneError(f"missing node_modules/three/build/{missing[0]}: run `npm install` in the workspace root")
    if proj.exists():
        shutil.rmtree(proj)
    (proj / "assets" / "fonts").mkdir(parents=True)
    for f in THREE_FILES:
        shutil.copy(THREE / f, proj / "assets" / f)
    for f in sorted({*FONT_FILES, *(p.name for p in FONTS.glob("*.ttf"))}):   # brand fonts + any extra (e.g. Playfair)
        shutil.copy(FONTS / f, proj / "assets" / "fonts" / f)
    shutil.copytree(TEXTURES, proj / "assets" / "textures", ignore=shutil.ignore_patterns("*.md"))
    (proj / "index.html").write_text(html)
    return proj


def _cli(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    npx = shutil.which("npx")
    if not npx:
        raise SceneError("npx not found (install Node.js)")
    return subprocess.run([npx, "--no-install", "hyperframes", *args], cwd=ROOT, capture_output=True,
                          text=True, timeout=timeout, env={**os.environ, **ENV})


def cache_dir(slug: str) -> Path:
    return ROOT / ".tmp" / "episodes" / slug / "scenes_anim"


def load_numbers(slug: str) -> dict:
    numbers = ROOT / ".tmp" / "episodes" / slug / "numbers.json"
    if not numbers.exists():
        raise SceneError(f"missing {numbers.relative_to(ROOT)} (run whatif_calc.py first)")
    return json.loads(numbers.read_text())["numbers"]


def render_scene(slug: str, item: str, duration: float, numbers: dict | None = None) -> Path:
    """MP4 of scene `item` ('scene:name/part' or 'name/part'), exactly `duration` s at 30 fps. Cached."""
    spec = parse_spec(item if item.startswith("scene:") else f"scene:{item}")
    if not spec:
        raise SceneError(f"not a scene item: {item!r} (use scene:name or scene:name/part)")
    name, part = spec
    tpl = template_path(slug, name)
    if not tpl.exists():
        raise SceneError(f"missing {tpl.relative_to(ROOT)}")
    numbers = load_numbers(slug) if numbers is None else numbers
    frames = max(1, int(round(duration * FPS)))
    duration = frames / FPS
    template = tpl.read_text()
    key = scene_key(template, frames, part, numbers)
    cache = cache_dir(slug)
    out = cache / f"{name}{'-' + part if part else ''}_{key}.mp4"
    if out.exists() and out.stat().st_size > 0:
        return out
    proj = build_project(fill(template, duration, part, numbers), cache / key)
    r = _cli(["check", str(proj), "--json"], timeout=300)
    try:
        report = json.loads(r.stdout[r.stdout.find("{"):])
    except (json.JSONDecodeError, ValueError):
        raise SceneError(f"hyperframes check gave no report: {(r.stderr or r.stdout)[-600:]}") from None
    if not report.get("ok"):
        raise SceneError(f"hyperframes check failed for {proj}: {json.dumps(report)[:1200]}")
    tmp = cache / f"{key}.partial.mp4"
    r = _cli(["render", str(proj), "--quality", "looks", "--fps", str(FPS), "--output", str(tmp)])
    if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        raise SceneError(f"hyperframes render failed: {(r.stderr or r.stdout)[-1200:]}")
    tmp.rename(out)
    return out


def snap(slug: str, item: str, duration: float, times: str) -> Path:
    """Frames of a scene at the given times (comma-separated seconds), tiled side by side. No render."""
    spec = parse_spec(item if item.startswith("scene:") else f"scene:{item}")
    if not spec:
        raise SceneError(f"not a scene item: {item!r}")
    name, part = spec
    tpl = template_path(slug, name)
    if not tpl.exists():
        raise SceneError(f"missing {tpl.relative_to(ROOT)}")
    duration = max(1, int(round(duration * FPS))) / FPS
    proj = build_project(fill(tpl.read_text(), duration, part, load_numbers(slug)), cache_dir(slug) / f"snap_{name}_{part}")
    r = _cli(["snapshot", str(proj), "--at", times, "--timeout", "120000"], timeout=600)
    shots = proj / ".hyperframes" / "artifacts" / "snapshots"
    runs = sorted((d for d in shots.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime) if shots.exists() else []
    n = len(times.split(","))
    pngs = sorted(f for f in runs[-1].iterdir() if f.name.startswith("frame-"))[:n] if runs else []
    if not pngs:
        raise SceneError(f"hyperframes snapshot gave no frames: {(r.stderr or r.stdout)[-800:]}")
    out = cache_dir(slug) / f"{name}{'-' + part if part else ''}.snap.jpg"
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for f in pngs:
        cmd += ["-i", str(f)]
    k = len(pngs)
    graph = "".join(f"[{i}]scale=360:-1[s{i}];" for i in range(k)) + "".join(f"[s{i}]" for i in range(k)) + f"hstack=inputs={k}"
    cmd += ["-filter_complex", graph if k > 1 else "[0]scale=360:-1", str(out)]
    subprocess.run(cmd, check=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("item", help="scene name, optionally with /part, as in visuals.yaml (scene: prefix optional)")
    ap.add_argument("--seconds", type=float, default=7.0)
    ap.add_argument("--at", help="comma-separated times: snapshot those frames instead of rendering")
    a = ap.parse_args(argv)
    if a.at:
        try:
            print(f"snap {snap(a.slug, a.item, a.seconds, a.at).relative_to(ROOT)}")
            return 0
        except (SceneError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as e:
            print(f"hf_scene: {e}", file=sys.stderr)
            return 2 if "missing" in str(e) else 1
    try:
        mp4 = render_scene(a.slug, a.item, a.seconds)
    except (SceneError, subprocess.TimeoutExpired) as e:
        print(f"hf_scene: {e}", file=sys.stderr)
        return 2 if "missing" in str(e) else 1
    sheet = mp4.with_suffix(".sheet.jpg")
    n = int(round(a.seconds * FPS))
    picks = "+".join(f"eq(n\\,{f})" for f in (0, n // 5, 2 * n // 5, 3 * n // 5, 4 * n // 5, n - 1))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mp4), "-vf",
                    f"select='{picks}',scale=270:-1,tile=6x1", "-frames:v", "1", str(sheet)], check=False)
    print(f"wrote {mp4.relative_to(ROOT)}\nsheet {sheet.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
