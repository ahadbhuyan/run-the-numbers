import json
import re
from pathlib import Path

import pytest

import make_captions as mc

FIXTURES = Path(__file__).parent / "fixtures"


def heard(text, start=0.0, step=0.4, gaps=None):
    """Fake Whisper output: one word every `step` seconds; gaps={word_index: extra_seconds}."""
    out, t = [], start
    for i, w in enumerate(text.split()):
        t += (gaps or {}).get(i, 0.0)
        out.append({"word": w, "start": round(t, 3), "end": round(t + step * 0.8, 3)})
        t += step
    return out


def run_case(tmp_path, script_text, words, accept=()):
    script = tmp_path / "short1.md"
    script.write_text(script_text)
    wj = tmp_path / "words.json"
    wj.write_text(json.dumps(words))
    code = mc.run(tmp_path / "short1.wav", script, tmp_path / "captions", list(accept), words_json=wj)
    cap = tmp_path / "captions"
    srt = cap / "short1.srt"
    return code, (srt.read_text() if srt.exists() else None), (cap / "short1.review.txt").read_text()


SCRIPT = ("# Hook\nRight now the ground at the equator is moving at 1,670 mph.\n"
          "[Card: equator_speed]\nYou can't feel it, because everything moves with you.\n")


@pytest.mark.parametrize("words, value", [
    ("one thousand forty", 1040), ("sixteen hundred seventy", 1670), ("a thousand and forty", 1040),
    ("nineteen sixty nine", 1969), ("one point six seven million", 1_670_000), ("minus forty", -40),
    ("six hundred thirty five", 635), ("twenty twenty six", 2026), ("ninety three million", 93_000_000),
])
def test_words_value(words, value):
    toks = mc.tokenize([(w, None, None) for w in words.split()])
    assert [t.value for t in toks] == [value]


def test_clean_read_writes_srt(tmp_path):
    words = heard("Right now the ground at the equator is moving at 1,670 miles per hour. "
                  "You can't feel it, because everything moves with you.")
    code, srt, review = run_case(tmp_path, SCRIPT, words)
    assert code == 0 and "Matched 100%" in review
    assert "1,670 mph." in srt          # script wording, not Whisper's
    assert "Card" not in srt and "Hook" not in srt


@pytest.mark.parametrize("spoken", ["1,670", "sixteen hundred seventy", "one thousand six hundred and seventy"])
def test_number_matches_by_value(tmp_path, spoken):
    words = heard(f"Right now the ground at the equator is moving at {spoken} miles per hour. "
                  "You can't feel it, because everything moves with you.")
    code, srt, review = run_case(tmp_path, SCRIPT, words)
    assert code == 0, review


def test_wrong_number_blocks_until_accepted(tmp_path):
    words = heard("Right now the ground at the equator is moving at 1,600 miles per hour. "
                  "You can't feel it, because everything moves with you.")
    code, srt, review = run_case(tmp_path, SCRIPT, words)
    assert code == 1 and srt is None
    m = re.search(r"\[(n[0-9a-f]{6})\] 00:00:0\d\.\d  number: script \"1,670\" / heard \"1,600\"", review)
    assert m, review
    code, srt, review = run_case(tmp_path, SCRIPT, words, accept=[m.group(1)])
    assert code == 0 and srt
    assert f"[{m.group(1)}]" in review.split("ACCEPTED")[1]


def test_wrong_unit_blocks(tmp_path):
    words = heard("Right now the ground at the equator is moving at 1,670 kilometers per hour. "
                  "You can't feel it, because everything moves with you.")
    code, srt, review = run_case(tmp_path, SCRIPT, words)
    assert code == 1 and "number/unit changed wording" in review


def test_adlib_listed_with_timestamps_not_captioned(tmp_path):
    words = heard("Right now the ground at the equator is moving at 1,670 miles per hour. "
                  "Honestly that blew my mind. "
                  "You can't feel it, because everything moves with you.")
    code, srt, review = run_case(tmp_path, SCRIPT, words)
    assert code == 0
    assert re.search(r"00:00:0\d\.\d-00:00:0\d\.\d  ad-lib \(heard, not in script\): .*Honestly that blew my mind", review)
    assert "Honestly" not in srt


def test_adlib_with_a_number_blocks(tmp_path):
    words = heard("Right now the ground at the equator is moving at 1,670 miles per hour. "
                  "That is about 27 times faster than a car. "
                  "You can't feel it, because everything moves with you.")
    code, _, review = run_case(tmp_path, SCRIPT, words)
    assert code == 1 and "number/unit ad-lib" in review


def test_wrong_cut_blocks(tmp_path):
    words = heard("Welcome back to the channel today we talk about volcanoes and lava lakes in Hawaii.")
    code, _, review = run_case(tmp_path, SCRIPT, words)
    assert code == 1 and "cut mismatch" in review


def test_placeholders_rejected(tmp_path):
    script = tmp_path / "s.md"
    script.write_text("moving at {{equator_speed}}")
    assert mc.run(tmp_path / "x.wav", script, tmp_path, words_json=FIXTURES / "nonexistent.json") == 2


def test_skipped_words_get_times_between_neighbours():
    display = "the ground at the equator is moving fast".split()
    words = heard("the ground at moving fast")  # skipped "the equator is"
    times, items, _ = mc.align(display, words)
    assert any(i.kind.startswith("skipped") for i in items)
    at_end, moving_start = times[2][1], times[6][0]
    for k in (3, 4, 5):
        assert at_end <= times[k][0] <= times[k][1] <= moving_start
    starts = [t[0] for t in times]
    assert starts == sorted(starts) and all(t[0] >= 0 and t[1] >= t[0] for t in times)


def long_text(n=1100, seed=7):
    """Non-repeating text where 'the' and 'of' are ~30% of all words, like real narration."""
    import random
    rng = random.Random(seed)
    content = ("planet speed ocean wind ground spin pole air storm surface people moment bus brakes "
               "forward story world sky size length day night water heat light rock moon orbit").split()
    words = []
    while len(words) < n:
        words += [rng.choice(["the", "the", "of"]), rng.choice(content), rng.choice(["of", "the", "and"]),
                  rng.choice(content)]
    return " ".join(words[:n])


def test_long_script_aligns_common_words():
    """1,000+ words with an ad-lib and a misheard word: with autojunk on, 'the'/'of'
    become junk and whole stretches of words lose their timings."""
    text = long_text()
    display = text.split()
    words = heard(text)
    words[520]["word"] = "planets" if display[520] != "planets" else "rocks"  # misheard, 20 words on
    words.insert(500, {"word": "um", "start": words[499]["end"], "end": words[499]["end"] + 0.1})
    times, items, ratio = mc.align(display, words)
    assert ratio == pytest.approx((len(display) - 1) / len(display))
    expected = [w for k, w in enumerate(words) if k != 500]
    assert [round(t[0], 3) for t in times] == [w["start"] for w in expected]
    assert sorted(i.kind for i in items) == ["ad-lib (heard, not in script)", "changed wording"]


def test_srt_golden(tmp_path):
    script = ("If Earth suddenly stopped spinning, everything not bolted down would keep going east "
              "at 1,040 mph. That includes the air.\n\nThe result is a global windstorm.\n")
    words = heard("If Earth suddenly stopped spinning, everything not bolted down would keep going east "
                  "at one thousand forty miles per hour. That includes the air. "
                  "The result is a global windstorm.", gaps={24: 1.0})
    code, srt, _ = run_case(tmp_path, script, words)
    assert code == 0
    assert srt == (FIXTURES / "golden_short1.srt").read_text()
    for block in srt.strip().split("\n\n"):
        lines = block.splitlines()[2:]
        assert 1 <= len(lines) <= 2 and all(len(x) <= 32 for x in lines)


def test_srt_time_format():
    assert mc.srt_time(3723.4567) == "01:02:03,457"


@pytest.mark.slow
def test_real_audio_through_faster_whisper(tmp_path):
    """The stand-in recording through the real model: one caption per phrase,
    each starting within ±0.3 s of where the phrase starts in the audio."""
    meta = json.loads((FIXTURES / "voice_20s.json").read_text())
    code = mc.run(FIXTURES / "voice_20s.wav", FIXTURES / "voice_20s.md", tmp_path)
    review = (tmp_path / "voice_20s.review.txt").read_text()
    assert code == 0, review
    srt = (tmp_path / "voice_20s.srt").read_text()
    blocks = srt.strip().split("\n\n")
    starts = []
    for b in blocks:
        h, m, rest = b.splitlines()[1].split(" --> ")[0].split(":")
        s, ms = rest.split(",")
        starts.append(int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000)
    for onset in meta["onsets"]:
        assert any(abs(s - onset) <= 0.3 for s in starts), (onset, starts)
    assert "1,040 mph." in srt and "775 mph." in srt


def test_whisper_split_numbers_are_joined_back():
    words = [{"word": " at", "start": 0.0, "end": 0.2}, {"word": " 29", "start": 0.2, "end": 0.5},
             {"word": ",100", "start": 0.5, "end": 0.9}, {"word": " mph", "start": 0.9, "end": 1.2},
             {"word": " 6", "start": 1.3, "end": 1.4}, {"word": ".85", "start": 1.4, "end": 1.8}]
    out = mc.merge_split_numbers(words)
    assert [w["word"] for w in out] == [" at", "29,100", " mph", "6.85"]
    assert out[1]["start"] == 0.2 and out[1]["end"] == 0.9


def test_spelling_only_differences_count_as_matched():
    # 2026-11-12: "cannon fire"/"cannonfire", "air wave"/"airwave", "Rodrigues"/"Rodriguez" put a
    # correct Krakatoa recording at 94% (under the 95% bar). Still noted, but counted as matched.
    display = "on Rodrigues Island people heard cannon fire and an air wave".split()
    _, items, ratio = mc.align(display, heard("on Rodriguez Island people heard cannonfire and an airwave"))
    assert ratio == 1.0 and len(items) == 3 and not any(i.blocking for i in items)
    _, _, ratio = mc.align("the wave went north".split(), heard("the cave went north"))
    assert ratio < 1.0   # a short different word is still a miss
