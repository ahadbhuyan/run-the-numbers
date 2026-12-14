import make_thumbnail as mt
import pytest
from PIL import Image


def test_parse_line_flags():
    assert mt.parse_line("MOON/yellow") == {"text": "MOON", "small": False, "color": mt.YELLOW}
    assert mt.parse_line("IT ALMOST/small")["small"] is True
    with pytest.raises(ValueError):
        mt.parse_line("MOON/blue")


def test_make_writes_1280x720_and_preview(tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1920, 1080), (30, 40, 90)).save(bg)
    out, prev = tmp_path / "t.jpg", tmp_path / "p.jpg"
    lines = [mt.parse_line(s) for s in ("A VERY LONG LINE THAT WOULD OVERFLOW/small", "HIT THE", "MOON/yellow")]
    mt.make(bg, lines, "6.85 MEGATONS", out, prev)
    assert Image.open(out).size == (1280, 720) and Image.open(prev).size == (320, 180)
    assert out.stat().st_size < mt.MAX_BYTES


def test_too_much_text_is_refused(tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1280, 720)).save(bg)
    lines = [mt.parse_line(s) for s in ("ONE", "TWO", "THREE", "FOUR")]
    with pytest.raises(ValueError, match="too much text"):
        mt.make(bg, lines, "TAG", tmp_path / "t.jpg")
