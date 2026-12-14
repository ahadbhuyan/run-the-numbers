"""brand: the channel's look in one place (brand v2, approved 2026-10-28).

Used by the animated cards (hf_card.py), the still cards (whatif_calc.render_card) and the burned-in
Shorts captions (make_video.py). Change a colour or font here and all three follow; then bump
hf_card.VERSION so cached animated cards re-render.

Fonts are OFL and live in tools/fonts: Big Shoulders Bold for titles and units, Geist Mono for numbers
and small labels.
"""
from __future__ import annotations

from pathlib import Path

INK, PAPER, SIGNAL, MUTED, LINE = "#101114", "#F6F5F1", "#FF5B14", "#9A9EA8", "#2B2E35"
FONTS = Path(__file__).resolve().parent / "fonts"
FONT_FILES = ("BigShoulders-Bold.ttf", "GeistMono-Regular.ttf", "GeistMono-Bold.ttf")
TITLE_FONT, MONO_FONT, MONO_BOLD_FONT = (FONTS / f for f in FONT_FILES)

# The channel mark (questioned equals), same geometry as the avatar, on an 800 grid.
MARK_SVG = ('<svg id="mark" width="52" height="52" viewBox="0 0 800 800"><circle cx="400" cy="400" r="400" fill="#FF5B14"/>'
            '<path d="M 292.9 243.5 A 90 90 0 1 1 472.9 243.5 A 90 90 0 0 1 382.9 333.5" fill="none" '
            'stroke="#101114" stroke-width="68.4"/><rect x="382.9" y="299.3" width="68.4" height="127.8" fill="#101114"/>'
            '<rect x="220" y="477.5" width="360" height="68.4" fill="#101114"/>'
            '<rect x="220" y="596.3" width="360" height="68.4" fill="#101114"/></svg>')


def rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a: str, b: str, t: float) -> tuple[int, int, int]:
    """Colour a at opacity t over colour b."""
    return tuple(round(x * t + y * (1 - t)) for x, y in zip(rgb(a), rgb(b)))


def mark_image(px: int):
    """The mark as an RGBA PIL image, px wide, drawn 8x larger and scaled down for clean edges."""
    from PIL import Image, ImageDraw
    k = px * 8 / 800
    big = Image.new("RGBA", (px * 8, px * 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    ink = rgb(INK) + (255,)
    d.ellipse([0, 0, px * 8 - 1, px * 8 - 1], fill=rgb(SIGNAL) + (255,))
    # the hook: radius 90 around (382.9, 243.5), stroke 68.4, from 9 o'clock over the top to 6 o'clock
    cx, cy, r, w = 382.9 * k, 243.5 * k, (90 + 34.2) * k, 68.4 * k
    d.arc([cx - r, cy - r, cx + r, cy + r], 180, 360, fill=ink, width=round(w))
    d.arc([cx - r, cy - r, cx + r, cy + r], 0, 90, fill=ink, width=round(w))
    for x, y, rw, rh in ((382.9, 299.3, 68.4, 127.8), (220, 477.5, 360, 68.4), (220, 596.3, 360, 68.4)):
        d.rectangle([x * k, y * k, (x + rw) * k - 1, (y + rh) * k - 1], fill=ink)
    return big.resize((px, px), Image.LANCZOS)


def mathtext_png(lines: list[str], fontsize: int, color: str, out, linespacing: float = 1.6,
                 align: str = "left") -> None:
    """Formula or legend lines (matplotlib mathtext, $...$) as a tight transparent PNG.
    out is a path or a binary file object."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(10.8, 4), dpi=100)
    fig.text(0.5, 0.5, "\n".join(lines), ha=align, va="center", color=color, multialignment=align,
             fontsize=fontsize, linespacing=linespacing)
    fig.savefig(out, dpi=100, transparent=True, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)
