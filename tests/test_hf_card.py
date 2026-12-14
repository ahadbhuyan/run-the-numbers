import json
import shutil
import subprocess

import hf_card
import make_video as mv
import pytest

from pathlib import Path as _Path

# The sound effects are licensed (Epidemic Sound) and not in the public repo; tools/sfx/SOURCES.md lists them.
needs_sfx = pytest.mark.skipif(
    not any((_Path(__file__).resolve().parents[1] / "tools/sfx").glob("*.mp3")),
    reason="needs the licensed sound effects in tools/sfx/ (see tools/sfx/SOURCES.md)")

CARD = {
    "title": "What every human on Earth weighs",
    "display": "460 million tons",
    "metric": "420 million tonnes",
    "tex": "$M_H = N_{pop} \\cdot m_p$",
    "legend": ["$m_p$ = 110 pounds", "$N_{pop}$ = 8.3 billion"],
    "notes": "Assumes: 8.3 billion people (UN, 2026)",
}


@pytest.mark.parametrize("display,target,decimals,commas,rest", [
    ("460 million tons", 460, 0, False, " million tons"),
    ("8.3 billion", 8.3, 1, False, " billion"),
    ("1,200 miles", 1200, 0, True, " miles"),
    ("38,027.5 mph", 38027.5, 1, True, " mph"),
    ("14 trillion", 14, 0, False, " trillion"),
    ("42", 42, 0, False, ""),
])
def test_count_spec_splits_number_and_rest(display, target, decimals, commas, rest):
    c = hf_card.count_spec(display)
    assert (c["target"], c["decimals"], c["commas"], c["rest"]) == (target, decimals, commas, rest)
    assert c["display"] == display


@pytest.mark.parametrize("display", ["about 5 days", "-40 degrees", "1 in 5", "3 to 4 days", "3rd place", "12km"])
def test_count_spec_refuses_what_it_cannot_count(display):
    assert hf_card.count_spec(display) is None


def test_timings_full_on_long_cards_squeezed_on_short_ones():
    long, short = hf_card.timings(8.0), hf_card.timings(2.0)
    assert long["notes"] == 2.8
    assert short["notes"] < 2.0 - 0.22          # everything has landed before a 2 s card ends
    order = ["count", "metric", "formula", "legend", "notes"]
    assert [short[k] for k in order] == sorted(short[k] for k in order)


def test_page_follows_the_render_contract():
    html = hf_card.page(CARD, 4.9, has_legend=True)
    assert 'data-duration="4.900"' in html
    assert 'window.__timelines["card"] = tl' in html
    assert "paused: true" in html
    assert "Math.random" not in html and "Date.now" not in html and "repeat: -1" not in html
    assert "https://" not in html                # no network at render time (local gsap)
    assert "assets/legend.png" in html and "(420 million tonnes)" in html


def test_page_escapes_text_and_omits_empty_parts():
    card = {**CARD, "title": "Mass <of> \"us\" & them", "metric": "", "legend": []}
    html = hf_card.page(card, 6.0, has_legend=False)
    assert "Mass &lt;of&gt; &quot;us&quot; &amp; them" in html
    assert 'id="metric"' not in html and "legend.png" not in html


def test_cache_key_changes_with_text_and_length_only():
    a = hf_card.card_key(CARD, 147)
    assert a == hf_card.card_key(dict(CARD), 147)
    assert a != hf_card.card_key(CARD, 148)
    assert a != hf_card.card_key({**CARD, "display": "470 million tons"}, 147)


def test_cached_card_is_not_rendered_again(tmp_path, monkeypatch):
    frames = 147
    cached = tmp_path / f"{hf_card.card_key(CARD, frames)}.mp4"
    cached.write_bytes(b"x")
    monkeypatch.setattr(hf_card, "_cli", lambda *a, **k: pytest.fail("should use the cache"))
    assert hf_card.render_card_video(CARD, frames / 30, tmp_path) == cached


def test_failed_check_raises_with_report(tmp_path, monkeypatch):
    monkeypatch.setattr(hf_card, "mathtext_png", lambda lines, size, color, out, **k: out.write_bytes(b""))
    monkeypatch.setattr(hf_card, "_cli", lambda args, **k: subprocess.CompletedProcess(
        args, 1, stdout=json.dumps({"ok": False, "lint": [{"code": "x"}]}), stderr=""))
    with pytest.raises(hf_card.CardError, match="check failed"):
        hf_card.render_card_video(CARD, 4.0, tmp_path)


def test_make_video_falls_back_to_the_still_when_a_card_fails(monkeypatch, capsys):
    def boom(*a, **k):
        raise hf_card.CardError("no chrome")
    monkeypatch.setattr(hf_card, "render_card_video", boom)
    monkeypatch.setattr("whatif_calc.card_text", lambda key, ep, rec: CARD)
    piece = {"path": "cards/human_mass_9x16.png", "dur": 4.9, "speed": 1.0, "still": True}
    assert mv._animated_card("slug", "human_mass", piece, ({}, {})) == piece
    assert "WARNING: animated card human_mass failed" in capsys.readouterr().err


@needs_sfx
def test_make_video_uses_the_animation_at_the_piece_length(monkeypatch, tmp_path):
    seen = {}

    def fake(card, dur, cache, style="animated"):
        seen["dur"], seen["style"] = dur, style
        return tmp_path / "anim.mp4"
    monkeypatch.setattr(hf_card, "render_card_video", fake)
    monkeypatch.setattr("whatif_calc.card_text", lambda key, ep, rec: CARD)
    piece = {"path": "cards/human_mass_9x16.png", "dur": 4.9, "speed": 1.0, "still": True}
    out = mv._animated_card("slug", "human_mass", piece, ({}, {}))
    assert seen["dur"] == 4.9
    sounds = out.pop("sfx")
    assert out == {"path": str(tmp_path / "anim.mp4"), "dur": 4.9, "speed": 1.0, "still": False}
    assert [c["role"] for c in sounds] == ["tick", "pop"]  # ticks while the number counts up, pops as it lands
    assert seen["style"] == "animated"


@needs_sfx
def test_doc_style_card_has_its_own_page_cache_key_and_whoosh():
    html = hf_card.page(CARD, 6.0, has_legend=True, style="doc")
    assert "PlayfairDisplay.ttf" in html and 'id="note"' in html and "Sources in the description" in html
    assert hf_card.card_key(CARD, 180) != hf_card.card_key(CARD, 180, "doc")
    assert hf_card.card_key(CARD, 180) == hf_card.card_key(CARD, 180, "animated")   # old caches stay valid
    roles = [c["role"] for c in hf_card.card_sfx(CARD, 6.0, style="doc")]
    assert roles.count("whoosh") == 1 and "pop" in roles


def test_unknown_card_style_is_refused(tmp_path):
    with pytest.raises(hf_card.CardError, match="unknown card style"):
        hf_card.build_project(CARD, 4.0, tmp_path / "p", style="neon")


@pytest.mark.slow
@pytest.mark.skipif(not (hf_card.ROOT / "node_modules" / ".bin" / "hyperframes").exists()
                    or not shutil.which("ffprobe"), reason="needs npm install + ffmpeg")
def test_real_render_has_exact_length(tmp_path):
    mp4 = hf_card.render_card_video(CARD, 2.0, tmp_path)
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames,width,height", "-of", "json", str(mp4)],
                       capture_output=True, text=True)
    s = json.loads(r.stdout)["streams"][0]
    assert (s["width"], s["height"], int(s["nb_read_frames"])) == (1080, 1920, 60)
