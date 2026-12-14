"""make_thumbnail: channel-style YouTube thumbnail from a background image.

Usage:
    .venv/bin/python tools/make_thumbnail.py <background.png> --out episodes/<slug>/thumbnail.jpg \\
        --line "IT ALMOST/small" --line "HIT THE" --line "MOON/yellow" --tag "6.85 MEGATONS" \
        [--preview .tmp/episodes/<slug>/thumb/preview_small.jpg]

    background   a 16:9 image with the left ~45% kept empty for text (Higgsfield prompt:
                 "the LEFT 45% of the frame is mostly clean ... kept empty for big title text")
    --line       one line of title text, top to bottom. Add /small for a smaller line and
                 /yellow for the accent colour (combine: "WORD/small/yellow"). 2 to 4 lines.
    --tag        optional headline number in a yellow box under the title
    --out        1280x720 JPEG (YouTube's limit is 2 MB)
    --preview    optional 320x180 copy, to check that it still reads at phone size

Style: Avenir Next Condensed Heavy, white with a black outline, left side darkened so the text
reads on any background. Exit codes: 0 ok, 2 bad input.
"""
import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = "/System/Library/Fonts/Avenir Next Condensed.ttc"
FONT_INDEX = 8  # Heavy
YELLOW, NAVY, WHITE = (255, 209, 102), (11, 16, 32), (255, 255, 255)
W, H = 1280, 720
X = 54
TOP = 70
BIG, SMALL, TAG = 150, 86, 70
MAX_TEXT_W = int(W * 0.62)
MAX_BYTES = 2 * 1024 * 1024


def parse_line(spec: str) -> dict:
    text, *flags = spec.split("/")
    bad = [f for f in flags if f not in ("small", "yellow")]
    if bad or not text.strip():
        raise ValueError(f"bad --line {spec!r}: use TEXT, TEXT/small, TEXT/yellow")
    return {"text": text.strip(), "small": "small" in flags, "color": YELLOW if "yellow" in flags else WHITE}


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT, size, index=FONT_INDEX)


def fit(draw: ImageDraw.ImageDraw, text: str, size: int, max_w: int) -> ImageFont.FreeTypeFont:
    f = font(size)
    while draw.textlength(text, font=f) > max_w and size > 30:
        size = int(size * 0.92)
        f = font(size)
    return f


def make(background: Path, lines: list[dict], tag: str | None, out: Path, preview: Path | None = None) -> Path:
    if not 2 <= len(lines) <= 4:
        raise ValueError("use 2 to 4 --line values")
    bg = Image.open(background).convert("RGB").resize((W, H), Image.LANCZOS)
    shade = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(shade)
    for x in range(W):  # darken the left side so the text pops
        d.line([(x, 0), (x, H)], fill=int(150 * max(0, 1 - x / (W * 0.55))))
    img = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), bg, shade).convert("RGBA")
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    y = TOP
    for ln in lines:
        size = SMALL if ln["small"] else BIG
        f = fit(d, ln["text"], size, MAX_TEXT_W)
        d.text((X, y), ln["text"], font=f, fill=ln["color"], stroke_width=6, stroke_fill=(0, 0, 0, 255))
        y += 80 if ln["small"] else 150
    if tag:
        tf = fit(d, tag, TAG, MAX_TEXT_W - 40)
        tw = d.textlength(tag, font=tf)
        y0 = y + 42
        if y0 + 96 > H - 20:
            raise ValueError("too much text: drop a line or the tag")
        d.rounded_rectangle([X - 6, y0, X + tw + 34, y0 + 96], radius=14, fill=YELLOW + (255,))
        d.text((X + 14, y0 + 6), tag, font=tf, fill=NAVY)
    final = Image.alpha_composite(img, lay).convert("RGB")
    out.parent.mkdir(parents=True, exist_ok=True)
    for q in (90, 85, 80, 70):
        final.save(out, quality=q)
        if out.stat().st_size <= MAX_BYTES:
            break
    if preview:
        preview.parent.mkdir(parents=True, exist_ok=True)
        final.resize((320, 180), Image.LANCZOS).save(preview, quality=90)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("background", type=Path)
    ap.add_argument("--line", action="append", required=True)
    ap.add_argument("--tag")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--preview", type=Path)
    a = ap.parse_args(argv)
    try:
        if not a.background.exists():
            raise ValueError(f"background not found: {a.background}")
        out = make(a.background, [parse_line(s) for s in a.line], a.tag, a.out, a.preview)
    except ValueError as e:
        print(f"make_thumbnail: {e}", file=sys.stderr)
        return 2
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
