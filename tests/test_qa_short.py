import qa_short as qa

REVIEW = """Caption review: voice_short3 vs short3.md
Generated 2026-10-27 12:11
Matched 98% of script words.

BLOCKING (fix the recording or script, or listen and confirm with --accept <id>):
  none

ACCEPTED after listening:
  b3  "April thirteenth" heard as "13"

NOTES (not blocking; captions show the script wording):
  00:00:01.1-00:00:02.2  changed wording: script "eighteenth," / heard "18th,"
  00:00:16.1-00:00:16.1  skipped (in script, not heard): script "it" / heard ""

Result: SRT written to x.srt
"""

GOOD = {"width": 1080, "height": 1920, "audio": True, "duration": 38.0}


def levels(results):
    return [lvl for lvl, _ in results]


def test_parse_review_sections():
    r = qa.parse_review(REVIEW)
    assert r["matched"] == 0.98
    assert r["blocking"] == []
    assert len(r["notes"]) == 2 and "eighteenth" in r["notes"][0]


def test_parse_review_blocking():
    text = REVIEW.replace("  none\n\nACCEPTED", "  b1  00:00:05 number: script 460 / heard 640\n\nACCEPTED")
    assert qa.parse_review(text)["blocking"] == ["b1  00:00:05 number: script 460 / heard 640"]


def test_parse_lufs_takes_summary():
    log = "t: 1.0 M: -20 S: -20 I: -19.0 LUFS\n...\nSummary:\n  Integrated loudness:\n    I:         -14.3 LUFS\n"
    assert qa.parse_lufs(log) == -14.3
    assert qa.parse_lufs("nothing") is None


def test_judge_good_short_passes_with_note_warnings():
    r = qa.judge(GOOD, -14.1, qa.parse_review(REVIEW))
    assert "FAIL" not in levels(r)
    assert levels(r).count("WARN") == 2


def test_judge_flags_each_problem():
    bad = {"width": 1920, "height": 1080, "audio": False, "duration": 75.0}
    review = {"matched": 0.80, "blocking": ["b1 x"], "notes": []}
    r = qa.judge(bad, -20.0, review)
    msgs = " | ".join(m for lvl, m in r if lvl == "FAIL")
    for word in ("size", "audio", "length", "loudness", "BLOCKING", "matched"):
        assert word in msgs


def test_judge_long_short_is_warning_only():
    r = qa.judge({**GOOD, "duration": 52.0}, -14.0, {"matched": 0.99, "blocking": [], "notes": []})
    assert ("WARN", "length 52.0 s (target 30-45)") in r
    assert "FAIL" not in levels(r)


def test_judge_60_90_target():
    ok = {"matched": 0.99, "blocking": [], "notes": []}
    assert ("PASS", "length 75.0 s (target 60-90)") in qa.judge({**GOOD, "duration": 75.0}, -14.0, ok, "60-90")
    assert ("WARN", "length 52.0 s (target 60-90)") in qa.judge({**GOOD, "duration": 52.0}, -14.0, ok, "60-90")
    assert ("WARN", "length 100.0 s (target 60-90)") in qa.judge({**GOOD, "duration": 100.0}, -14.0, ok, "60-90")
    assert ("FAIL", "length 130.0 s (target 60-90)") in qa.judge({**GOOD, "duration": 130.0}, -14.0, ok, "60-90")
    # the default rule still fails a 75 s Short
    assert ("FAIL", "length 75.0 s (target 30-45)") in qa.judge({**GOOD, "duration": 75.0}, -14.0, ok)


def test_judge_missing_review_fails():
    assert "FAIL" in levels(qa.judge(GOOD, -14.0, None))


def test_sample_times_cover_to_the_end():
    ts = qa.sample_times(42.0)
    assert len(ts) == qa.SHEET_FRAMES
    assert ts[0] == 1.0 and ts[-1] == 41.0


def test_find_glitches_catches_an_odd_frame_out():
    import numpy as np
    frames = np.zeros((12, 8, 8), np.uint8)
    frames[5] = 200                                   # one frame unlike its neighbours
    frames[9:] = 120                                  # a hard cut: not a glitch
    assert qa.find_glitches(frames) == [5]


def test_judge_glitches_levels():
    assert qa.judge_glitches([])[0] == "PASS"
    assert qa.judge_glitches([40.3])[0] == "WARN"
    assert qa.judge_glitches([32.1, 32.2, 32.4])[0] == "FAIL"
