import json
import subprocess
import wave

import make_video as mv
import numpy as np
import pytest

RECORDS = {
    "speed": {"display": "29,100 mph", "number": "29,100", "spoken": "twenty-nine thousand one hundred miles per hour"},
    "energy": {"display": "6.85 megatons", "number": "6.85", "spoken": "six point eight five megatons"},
}
PRON = {"2024 YR4": "twenty twenty-four Y R four", "YR4": "Y R four"}

SCRIPT = """<!-- note [Shot zz: not a marker, a comment] -->
# Hook
[Shot s1: asteroid]
It moves at {{speed}}.
2024 YR4 is the name.
# Beat 1
[Card: energy]
That's {{energy}} of TNT.
[NASA n1: webb]
YR4 was measured.
[Shot: no id gets one]
Bare number words are fine here.
"""


def test_segments_split_on_markers_and_speak_numbers():
    segs = mv.parse_segments(SCRIPT, RECORDS, PRON)
    assert [s["id"] for s in segs] == ["s1", "card:energy", "n1", "shot1"]
    assert segs[0]["text"] == "It moves at twenty-nine thousand one hundred miles per hour. twenty twenty-four Y R four is the name."
    assert segs[0]["display"][0] == "It moves at 29,100 mph."
    assert segs[1]["text"] == "That's six point eight five megatons of TNT."
    assert [s["beat_start"] for s in segs] == [True, True, False, False]
    assert segs[2]["text"] == "Y R four was measured."
    assert len(segs[0]["hash"]) == 10 and segs[0]["hash"] != segs[1]["hash"]


def test_digits_left_in_speech_are_refused():
    with pytest.raises(mv.BuildError, match="digits left"):
        mv.parse_segments("[Shot s1: x]\nApollo 11 flew.\n", RECORDS, PRON)


def test_unknown_number_is_refused():
    with pytest.raises(mv.BuildError, match="unknown number"):
        mv.parse_segments("[Shot s1: x]\nIt is {{nope}}.\n", RECORDS, {})


def test_lines_before_any_marker_are_refused():
    with pytest.raises(mv.BuildError, match="no visual marker"):
        mv.parse_segments("Hello there.\n", RECORDS, {})


def test_marker_without_lines_is_skipped(capsys):
    segs = mv.parse_segments("[Shot s1: x]\n[Shot s2: y]\nHello.\n", RECORDS, {})
    assert [s["id"] for s in segs] == ["s2"]
    assert "s1 has no lines" in capsys.readouterr().err


def total(pieces):
    return sum(p["dur"] for p in pieces)


def test_fill_video_then_stills_share_the_rest():
    pieces = mv.plan_fill([("clip.mp4", 10.0), ("a.jpg", None), ("b.jpg", None)], 22.0)
    assert [p["path"] for p in pieces] == ["clip.mp4", "a.jpg", "b.jpg"]
    assert pieces[0]["dur"] == 10.0 and pieces[0]["speed"] == 1.0
    assert pieces[1]["dur"] == pytest.approx(6.0) and total(pieces) == pytest.approx(22.0)


def test_fill_short_segment_trims_the_clip():
    pieces = mv.plan_fill([("clip.mp4", 10.0), ("a.jpg", None)], 6.0)
    assert len(pieces) == 1 and pieces[0]["dur"] == 6.0


def test_fill_last_clip_slows_down_a_little_instead_of_repeating():
    pieces = mv.plan_fill([("clip.mp4", 10.0)], 12.0)
    assert len(pieces) == 1 and pieces[0]["speed"] == pytest.approx(1.2)


def test_fill_repeats_list_when_long_and_caps_stills():
    pieces = mv.plan_fill([("a.jpg", None), ("b.jpg", None)], 40.0)
    assert total(pieces) == pytest.approx(40.0)
    assert max(p["dur"] for p in pieces) <= mv.MAX_STILL + 1.5
    assert [p["path"] for p in pieces[:4]] == ["a.jpg", "b.jpg", "a.jpg", "b.jpg"]


def test_fill_no_tiny_sliver_at_the_end():
    pieces = mv.plan_fill([("a.jpg", None), ("b.jpg", None)], 9.0)
    assert min(p["dur"] for p in pieces) >= 2.5


def test_timeline_gaps():
    tl = mv.timeline([2.0, 3.0, 1.0], [True, False, True])
    assert tl[0] == (0.0, 2.0 + mv.LEAD_IN + mv.GAP)
    assert tl[1][1] == pytest.approx(3.0 + mv.BEAT_GAP)
    assert tl[2][1] == pytest.approx(1.0 + mv.TAIL)
    assert tl[1][0] == pytest.approx(tl[0][1])


def _tone(path, seconds):
    t = np.arange(int(seconds * mv.RATE)) / mv.RATE
    data = (np.sin(2 * np.pi * 220 * t) * 8000).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(mv.RATE); w.writeframes(data.tobytes())


def test_voice_stem_places_each_clip_at_its_start(tmp_path):
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    _tone(a, 1.0); _tone(b, 0.5)
    out = tmp_path / "stem.wav"
    tl = mv.voice_stem([a, b], [True, True], out)
    with wave.open(str(out)) as w:
        n = w.getnframes()
        data = np.frombuffer(w.readframes(n), dtype=np.int16)
    assert n / mv.RATE == pytest.approx(tl[-1][0] + tl[-1][1], abs=1e-3)
    lead = int(mv.LEAD_IN * mv.RATE)
    assert not data[:lead - 10].any() and data[lead + 100] != 0
    b_start = int(tl[1][0] * mv.RATE)
    assert not data[b_start - 200:b_start].any() and data[b_start + 100] != 0


def test_parse_srt():
    srt = "1\n00:00:01,000 --> 00:00:02,500\nHello\nthere\n\n2\n00:01:00,000 --> 00:01:01,000\nBye\n"
    assert mv.parse_srt(srt) == [(1.0, 2.5, "Hello there"), (60.0, 61.0, "Bye")]


def test_missing_visuals_entry_is_named(tmp_path):
    seg = {"id": "s9", "kind": "shot", "arg": "earth and moon"}
    with pytest.raises(mv.BuildError, match="no files for s9"):
        mv.resolve_visuals(seg, {}, tmp_path, False)


def test_card_found_by_key(tmp_path):
    (tmp_path / "cards").mkdir()
    from PIL import Image
    Image.new("RGB", (16, 9)).save(tmp_path / "cards" / "energy_16x9.png")
    seg = {"id": "card:energy", "kind": "card", "arg": "energy"}
    assert mv.resolve_visuals(seg, {}, tmp_path, False) == [(str(tmp_path / "cards" / "energy_16x9.png"), None)]
    with pytest.raises(mv.BuildError, match="headline"):
        mv.resolve_visuals(seg, {}, tmp_path, True)


@pytest.mark.slow
def test_render_piece_still_has_exact_frames(tmp_path):
    from PIL import Image
    src = tmp_path / "p.png"
    Image.new("RGB", (800, 1200), (40, 80, 120)).save(src)
    out = tmp_path / "o.mp4"
    mv.render_piece({"path": str(src), "dur": 2.0, "still": True}, out, (320, 180), 1)
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames,width,height", "-of", "json", str(out)],
                       capture_output=True, text=True)
    st = json.loads(r.stdout)["streams"][0]
    assert (st["width"], st["height"], int(st["nb_read_frames"])) == (320, 180, 60)


def test_fill_card_keeps_the_screen_before_extras():
    pieces = mv.plan_fill([("card.png", None), ("clip.mp4", 10.0)], 5.0)
    assert [(p["path"], p["dur"]) for p in pieces] == [("card.png", 5.0)]
    pieces = mv.plan_fill([("card.png", None), ("clip.mp4", 10.0)], 14.0)
    assert [(p["path"], p["dur"]) for p in pieces] == [("card.png", 8.0), ("clip.mp4", 6.0)]


def test_chapters_one_per_heading_first_at_zero():
    segs = mv.parse_segments(SCRIPT, RECORDS, PRON)
    assert segs[0]["beat"] == "Hook" and segs[1]["beat"] == "Beat 1"
    segs[1]["beat"] = "Beat 1: the scare"
    tl = mv.timeline([20.0, 3.0, 1.0, 1.0], [s["beat_start"] for s in segs])
    chs = mv.chapters(segs, tl)
    assert [c[1] for c in chs] == ["Hook", "The scare"]
    assert chs[0][0] == 0.0 and chs[1][0] == pytest.approx(tl[1][0])
    assert mv.format_chapters([(0.0, "Hook"), (75.4, "The scare")]) == "0:00 Hook\n1:15 The scare\n"


def test_captions_passes_saved_accepts(tmp_path, monkeypatch):
    import make_video as mv
    (tmp_path / "captions").mkdir()
    (tmp_path / "short2.md").write_text("x")
    (tmp_path / "captions" / "voice_short2.accept.txt").write_text("n1  # heard 13 for thirteenth\n\n# note\nn2\n")
    seen = {}

    class R:
        returncode, stdout, stderr = 1, "", ""

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return R()

    monkeypatch.setattr(mv.subprocess, "run", fake_run)
    mv._captions(tmp_path / "voice_short2.wav", {"tmp": tmp_path}, "short2")
    assert seen["cmd"][-4:] == ["--accept", "n1", "--accept", "n2"]


@pytest.mark.parametrize("line, want", [
    ("SUNLIGHT WILL GET THAT STRONG IN ABOUT 1.1 BILLION YEARS.", ["1.1 BILLION"]),
    ("IT'S GETTING BRIGHTER BY ABOUT 1% EVERY 110 MILLION YEARS.", ["1%", "110 MILLION"]),
    ("IN 2029, MILLIONS WATCH", ["2029"]),
    ('THAT\'S "1,200" MILES AND 27 PERCENT', ["1,200", "27 PERCENT"]),
    ("NO NUMBERS HERE", []),
])
def test_number_spans(line, want):
    assert [line[a:b] for a, b in mv.number_spans(line)] == want


def test_caption_numbers_are_orange_and_join_across_lines(tmp_path):
    from PIL import Image, ImageDraw, ImageFont

    import brand

    def orange_per_line(text):
        mv.caption_png(text, (1080, 1920), tmp_path / "c.png")
        px = np.array(Image.open(tmp_path / "c.png").convert("RGBA")).astype(int)
        hit = (np.abs(px[..., :3] - brand.rgb(brand.SIGNAL)).sum(axis=2) < 30) & (px[..., 3] == 255)
        # same wrap as caption_png, to know where each line sits
        f = ImageFont.truetype(mv.CAPTION_FONT, 76, index=8)
        d = ImageDraw.Draw(Image.new("L", (1, 1)))
        lines, cur = [], ""
        for w in text.upper().split():
            trial = (cur + " " + w).strip()
            if d.textlength(trial, font=f) > 1080 * 0.84 and cur:
                lines.append(cur); cur = w
            else:
                cur = trial
        lines.append(cur)
        y0 = int(1920 * 0.75) - 88 * len(lines) // 2
        return lines, [int(hit[y0 + i * 88:y0 + (i + 1) * 88].sum()) for i in range(len(lines))]

    lines, counts = orange_per_line("NO NUMBERS IN THIS ONE")
    assert counts == [0]
    lines, counts = orange_per_line("IT'S GETTING BRIGHTER BY ABOUT 1% EVERY 110 MILLION YEARS.")
    assert lines[-1].startswith("MILLION") and lines[-2].endswith("110"), lines   # split mid-number
    assert all(c > 300 for c in counts[-2:]), counts                              # MILLION is orange too
    mv.caption_png("ABOUT 1.1 BILLION YEARS", (1080, 1920), tmp_path / "one.png")
    px = np.array(Image.open(tmp_path / "one.png").convert("RGBA")).astype(int)
    white = (px[..., :3].min(axis=2) > 245) & (px[..., 3] == 255)
    assert white.sum() > 1000                                   # ABOUT and YEARS stay white


def test_fill_hold_gives_fast_cuts_and_last_item_fills_the_rest():
    items = [("clip.mp4", 10.0, 1.8), ("a.jpg", None, 1.6), ("b.jpg", None)]
    pieces = mv.plan_fill(items, 8.0)
    assert [p["path"] for p in pieces] == ["clip.mp4", "a.jpg", "b.jpg"]
    assert [round(p["dur"], 2) for p in pieces] == [1.8, 1.6, 4.6]
    assert pieces[0]["speed"] == 1.0 and not pieces[0]["still"] and pieces[1]["still"]


def test_fill_hold_never_slows_a_short_clip_and_skips_slivers():
    pieces = mv.plan_fill([("clip.mp4", 1.2, 2.0), ("a.jpg", None, 2.0)], 3.6)
    assert pieces[0]["dur"] == 1.2 and pieces[0]["speed"] == 1.0
    assert pieces[1]["dur"] == pytest.approx(2.4)   # 2.0 would leave a 0.4 s sliver


def test_resolve_visuals_reads_hold(tmp_path):
    (tmp_path / "footage").mkdir()
    (tmp_path / "footage" / "a.jpg").write_bytes(b"x")
    seg = {"kind": "nasa", "id": "n1", "arg": "x"}
    out = mv.resolve_visuals(seg, {"n1": ["footage/a.jpg@1.5", "footage/a.jpg"]}, tmp_path, True)
    assert out == [(str(tmp_path / "footage" / "a.jpg"), None, 1.5), (str(tmp_path / "footage" / "a.jpg"), None)]
    with pytest.raises(mv.BuildError):
        mv.resolve_visuals(seg, {"n1": ["footage/a.jpg@0.2"]}, tmp_path, True)


def test_card_hold_caps_a_card_only_when_footage_follows(tmp_path):
    from PIL import Image
    (tmp_path / "cards").mkdir()
    (tmp_path / "footage").mkdir()
    Image.new("RGB", (9, 16)).save(tmp_path / "cards" / "energy_9x16.png")
    (tmp_path / "footage" / "a.jpg").write_bytes(b"x")
    seg = {"id": "card:energy", "kind": "card", "arg": "energy"}
    card = str(tmp_path / "cards" / "energy_9x16.png")
    out = mv.resolve_visuals(seg, {"card_hold": 4.5, "card:energy": ["footage/a.jpg"]}, tmp_path, True)
    assert out[0] == (card, None, 4.5)
    assert mv.resolve_visuals(seg, {"card_hold": 4.5}, tmp_path, True) == [(card, None)]   # alone: fills the segment
    pieces = mv.plan_fill(out, 12.0)
    assert pieces[0]["dur"] == 4.5 and pieces[1]["dur"] == pytest.approx(7.5)


@pytest.mark.parametrize("stage", ["voice", "render"])
def test_voice_and_render_reread_the_script_first(monkeypatch, tmp_path, stage):
    calls = []
    monkeypatch.setattr(mv, "paths", lambda slug, cut: {"visuals": tmp_path / "none.yaml"})
    monkeypatch.setattr(mv, "plan", lambda slug, cut: calls.append("plan") or [])
    monkeypatch.setattr(mv, "make_voice", lambda *a, **k: calls.append("voice"))
    monkeypatch.setattr(mv, "render", lambda *a, **k: calls.append("render"))
    assert mv.main([stage, "demo", "--cut", "short1"]) == 0
    assert calls == ["plan", stage]


def test_still_motion_is_smooth_not_pixel_snapped():
    # a bright dot on a dark still: during the slow zoom + pan it must move by an even amount every frame
    # (ffmpeg zoompan snapped to whole pixels, so stills wobbled; founder 2026-11-08)
    import numpy as np
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (400, 700), (10, 10, 10))
    ImageDraw.Draw(im).ellipse((290, 340, 310, 360), fill=(255, 255, 255))
    xs = []
    for f in mv.still_frames(im, (320, 560), 60, 1.12, zoom_in=False, pan=1):
        a = np.asarray(f.convert("L"), dtype=float)
        xs.append((a * np.arange(a.shape[1])).sum() / a.sum())
    steps = np.diff(xs)
    assert len(xs) == 60
    assert abs(steps).max() - abs(steps).min() < 0.05   # even steps, no jumps
