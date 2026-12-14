import json
import struct
import time
from pathlib import Path

import pytest
import yaml

import whatif_calc as wc
from whatif_calc import Q_, EpisodeError, safe_eval

EARTH = {
    "title": "What if Earth stopped spinning?",
    "assumptions": {
        "earth_radius": {"value": 6378.137, "unit": "km", "symbol": "R",
                         "source": "https://nssdc.gsfc.nasa.gov/planetary/factsheet/earthfact.html"},
        "sidereal_day": {"value": 23.9345, "unit": "hour", "symbol": "T",
                         "source": "https://nssdc.gsfc.nasa.gov/planetary/factsheet/earthfact.html"},
    },
    "results": {
        "equator_speed": {
            "formula": "2 * pi * earth_radius / sidereal_day", "symbol": "v", "headline": True,
            "title": "How fast the equator moves", "assumptions": ["Earth is a sphere"],
            "crosscheck": {"value": 1000, "unit": "mph",
                           "source": "https://www.scientificamerican.com/article/how-fast-is-the-earth-mov/"},
        },
    },
    "literal": {"apollo_year": {"value": 1969, "kind": "year"}},
    "terms": ["Apollo 11", "CO2"],
}


def write_episode(tmp_path, ep=None, script=None, name="test-ep"):
    d = tmp_path / "episodes" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "episode.yaml").write_text(yaml.safe_dump(ep or EARTH, sort_keys=False))
    if script is not None:
        (d / "script.md").write_text(script)
    return d / "episode.yaml", tmp_path / "out"


def names(**kw):
    return {k: Q_(*v) for k, v in kw.items()}


# ---- safe evaluator (D3)

@pytest.mark.parametrize("formula", [
    "x.real", "x[0]", "__import__('os').system('true')", "(lambda: 1)()",
    "open('/etc/passwd')", "[1, 2]", "x if x else 1", "'text'", "True",
])
def test_forbidden_formula_rejected_with_key(formula):
    with pytest.raises(EpisodeError) as e:
        safe_eval(formula, names(x=(2, "m")), "results.bad")
    assert "results.bad" in str(e.value)


def test_allowed_operations():
    n = names(a=(9, "m**2"), b=(2, ""), t=(0, "radian"))
    assert safe_eval("sqrt(a)", n, "k").to("m").magnitude == pytest.approx(3)
    assert safe_eval("-b ** 3 + b * 2 - 1 / b", n, "k").magnitude == pytest.approx(-8 + 4 - 0.5)
    assert safe_eval("cos(t) + sin(t) + exp(0) + log(1)", n, "k").magnitude == pytest.approx(2)
    assert safe_eval("max(b, 5) + min(b, 5)", n, "k").magnitude == pytest.approx(7)
    assert safe_eval("2 * pi", {}, "k").magnitude == pytest.approx(6.283185, rel=1e-6)


def test_exponent_cap_is_fast():
    t0 = time.monotonic()
    with pytest.raises(EpisodeError, match="cap"):
        safe_eval("2**10**10", {}, "results.typo")
    assert time.monotonic() - t0 < 1


def test_unit_mismatch_names_key(tmp_path):
    ep = yaml.safe_load(yaml.safe_dump(EARTH))
    ep["assumptions"]["mass"] = {"value": 5, "unit": "kg", "source": "https://example.com/m"}
    ep["results"]["oops"] = {"formula": "earth_radius + mass"}
    with pytest.raises(EpisodeError) as e:
        wc.evaluate(wc.load_episode(write_episode(tmp_path, ep)[0]))
    assert "results.oops" in str(e.value) and "unit mismatch" in str(e.value)


def test_unknown_name_and_cycle(tmp_path):
    ep = yaml.safe_load(yaml.safe_dump(EARTH))
    ep["results"]["a"] = {"formula": "b + 1"}
    ep["results"]["b"] = {"formula": "a + 1"}
    with pytest.raises(EpisodeError, match="refers back to itself"):
        wc.evaluate(wc.load_episode(write_episode(tmp_path, ep)[0]))
    ep["results"] = {"c": {"formula": "nothing_here * 2"}}
    with pytest.raises(EpisodeError, match="results.c: unknown name 'nothing_here'"):
        wc.evaluate(wc.load_episode(write_episode(tmp_path, ep)[0]))


def test_assumption_without_source_exits_1(tmp_path, capsys):
    ep = yaml.safe_load(yaml.safe_dump(EARTH))
    del ep["assumptions"]["earth_radius"]["source"]
    path, out = write_episode(tmp_path, ep)
    assert wc.main([str(path), "--out", str(out), "--no-cards"]) == 1
    assert "assumptions.earth_radius: needs a source URL" in capsys.readouterr().err


def test_headline_needs_crosscheck_and_assumptions(tmp_path):
    ep = yaml.safe_load(yaml.safe_dump(EARTH))
    del ep["results"]["equator_speed"]["crosscheck"]
    with pytest.raises(EpisodeError, match="crosscheck"):
        wc.load_episode(write_episode(tmp_path, ep)[0])
    ep["results"]["equator_speed"]["crosscheck"] = {"none": "no published figure"}
    ep["results"]["equator_speed"]["assumptions"] = []
    with pytest.raises(EpisodeError, match="assumptions"):
        wc.load_episode(write_episode(tmp_path, ep)[0])


# ---- number contract (D4, D12, D13)

@pytest.mark.parametrize("q, unit, sig, display, spoken, metric", [
    ((465.1, "m/s"), None, 3, "1,040 mph", "one thousand forty miles per hour", "1,670 km/h"),
    ((6378.137, "km"), None, 3, "3,960 miles", "three thousand nine hundred sixty miles", "6,380 km"),
    ((300, "m"), None, 3, "984 feet", "nine hundred eighty-four feet", "300 m"),
    ((15, "degC"), None, 3, "59°F", "fifty-nine degrees Fahrenheit", "15°C"),
    ((-40, "degC"), None, 2, "-40°F", "minus forty degrees Fahrenheit", "-40°C"),
    ((1.496e8, "km"), None, 3, "93 million miles", "ninety-three million miles", "150 million km"),
    ((5.972e24, "kg"), None, 2, "6.6 sextillion tons", "six point six sextillion tons", "6 sextillion tonnes"),
    ((9.80665, "m/s**2"), None, 3, "32.2 ft/s²", "thirty-two point two feet per second squared", "9.81 m/s²"),
    ((86164, "s"), None, 4, "23.93 hours", "twenty-three point nine three hours", None),
    ((1, "mile"), None, 3, "1 mile", "one mile", "1.61 km"),
    ((0.25, ""), "percent", 2, "25%", "twenty-five percent", None),
    ((52.37, "degree"), None, 3, "52.4°", "fifty-two point four degrees", None),
    ((465.1, "m/s"), "km/h", 3, "1,670 km/h", "one thousand six hundred seventy kilometers per hour", None),
])
def test_formatter_table(q, unit, sig, display, spoken, metric):
    rec = wc.make_record("k", Q_(*q), unit, sig, "result")
    assert (rec["display"], rec["spoken"], rec["metric"]) == (display, spoken, metric)


def test_spoken_has_no_and_or_commas():
    for x in (101, 1001, 123456, 7_250_000):
        _, spoken = wc.format_value(x, 7)
        assert " and " not in spoken and "," not in spoken


def test_literal_year_spoken():
    rec = wc.literal_record("y", {"value": 1969, "kind": "year"})
    assert (rec["display"], rec["spoken"]) == ("1969", "nineteen sixty-nine")
    # US style for 2000-2009: no "and"
    assert wc.literal_record("y", {"value": 2005, "kind": "year"})["spoken"] == "two thousand five"


def test_small_metric_units_spoken_plural():
    rec = wc.make_record("s", Q_(0.2, "millimeter"), "millimeter", 1, "assumption")
    assert (rec["display"], rec["spoken"]) == ("0.2 mm", "zero point two millimeters")


# ---- script check (D4, D13)

def check(text):
    records = {"equator_speed": {}, "apollo_year": {}}
    return wc.check_script(text, records, ["Apollo 11", "CO2"], {"1969"})


@pytest.mark.parametrize("text", [
    "It spins at 1,000 mph.", "Roughly a million people.", "Two hundred years ago.",
    "It was 3.5 times faster.", "twenty-four hours",
])
def test_undeclared_numbers_flagged(text):
    assert check(text)


@pytest.mark.parametrize("text", [
    "The equator moves at {{equator_speed}}.",
    "Apollo 11 landed in {{apollo_year}} and CO2 levels rose.",
    "In 1969 we went to the Moon.",
    "## Beat 2: the stop",
    "[B-roll: 3 clips of storms] Everything flies east.",
    "<!-- note: 40 seconds --> Then the winds arrive.",
    "No one saw it coming.",
])
def test_declared_numbers_pass(text):
    assert check(text) == []


def test_unknown_placeholder_flagged():
    assert "unknown number" in check("{{nope}} mph")[0]


@pytest.mark.parametrize("text", ["moving at {{equator_speed}].", "moving at {equator_speed}.", "{{ apollo_year"])
def test_broken_placeholder_flagged(text):
    assert "broken placeholder" in check(text)[0]


def test_render_variants(tmp_path):
    records = {"v": wc.make_record("v", Q_(465.1, "m/s"), None, 3, "result")}
    out = wc.render_script("{{v}} | {{v.number}} | {{v.spoken}} | {{v.metric}}", records)
    assert out == "1,040 mph | 1,040 | one thousand forty miles per hour | 1,670 km/h"


# ---- cross-check (D15)

@pytest.mark.parametrize("published, status", [(1000, "ok"), (1250, "ok"), (1750, "warn"), (624, "warn")])
def test_crosscheck_tolerance(published, status):
    c = wc.crosscheck("v", Q_(1040, "mph"), {"value": published, "unit": "mph", "source": "https://x.org/a"})
    assert c["status"] == status


# ---- end to end

def png_size(path: Path):
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


SCRIPT = ("# Hook\nIf Earth stopped, the ground under you is doing {{equator_speed}}.\n"
          "That's {{equator_speed.metric}}. Apollo 11 flew in {{apollo_year}}.\n")


def test_end_to_end_outputs(tmp_path):
    path, out = write_episode(tmp_path, script=SCRIPT)
    assert wc.main([str(path), "--out", str(out)]) == 0
    nums = json.loads((out / "numbers.json").read_text())["numbers"]
    assert nums["equator_speed"]["display"] == "1,040 mph"
    assert nums["earth_radius"]["source"].startswith("https://")
    assert "doing 1,040 mph." in (out / "script.md").read_text()
    report = (out / "factcheck.md").read_text()
    assert "equator_speed" in report and "| 1040 mph | 1000 mph | +4.0% | ok |" in report
    assert "nssdc.gsfc.nasa.gov" in (out / "sources.md").read_text()
    assert png_size(out / "cards" / "equator_speed_9x16.png") == (1080, 1920)
    assert png_size(out / "cards" / "equator_speed_16x9.png") == (1920, 1080)


def test_rerun_after_value_change_updates_everything(tmp_path):
    path, out = write_episode(tmp_path, script=SCRIPT)
    assert wc.main([str(path), "--out", str(out), "--no-cards"]) == 0
    ep = yaml.safe_load(path.read_text())
    ep["assumptions"]["earth_radius"]["value"] = 3389.5  # Mars-sized
    path.write_text(yaml.safe_dump(ep))
    assert wc.main([str(path), "--out", str(out), "--no-cards"]) == 0
    assert "doing 553 mph." in (out / "script.md").read_text()
    assert json.loads((out / "numbers.json").read_text())["numbers"]["equator_speed"]["display"] == "553 mph"
    assert "WARNING" in (out / "factcheck.md").read_text()


def test_script_problem_blocks_render(tmp_path, capsys):
    path, out = write_episode(tmp_path, script="It moves at 1,000 mph.\n")
    assert wc.main([str(path), "--out", str(out), "--no-cards"]) == 1
    assert not (out / "script.md").exists()
    assert "bare number '1,000'" in capsys.readouterr().err
    assert (out / "numbers.json").exists()  # numbers still written so drafting can continue


# ---- tense check (Apophis Short 1, 2026-10-27)

def tense(text):
    records = {"year_flyby": wc.literal_record("year_flyby", {"value": 2029, "kind": "year"}),
               "year_ruled_out": wc.literal_record("year_ruled_out", {"value": 2025, "kind": "year"}),
               "mass": {"kind": "result"}}
    return wc.check_tense(text, records, this_year=2026)


@pytest.mark.parametrize("text", [
    "In {{year_flyby}}, an asteroid called Apophis skims past Earth. So what if it hits?",
    "And Apophis? It misses us in {{year_flyby}}.",
    "In {{year_flyby}} it passes close.\nSo what if it didn't miss?",
    "# What if Apophis didn't miss?\nIt flies by in {{year_flyby}}, and it will miss.",
])
def test_future_tense_slips_flagged(text):
    assert tense(text)


@pytest.mark.parametrize("text", [
    "In {{year_flyby}}, Apophis will skim past Earth. So what if it doesn't miss?",
    "And Apophis? It'll miss us in {{year_flyby}}.",
    "On April thirteenth, {{year_flyby}}, it won't hit us.",
    "If it hit in {{year_flyby}}, it would release {{mass}}.",
    "Webb ruled out the hit in {{year_ruled_out}}. What if it had hit?",
    "It misses us in {{year_flyby}}. <!-- tense-ok: reviewed -->",
    "[Shot v1: in {{year_flyby}} it passes] It will pass close.",
])
def test_correct_tense_passes(text):
    assert tense(text) == []


def test_millisecond_display_unit():
    rec = wc.make_record("lod", Q_(2.3, "millisecond"), "millisecond", 2, "assumption")
    assert rec["display"] == "2.3 ms"
    assert rec["spoken"] == "two point three milliseconds"


def test_still_card_uses_brand_look(tmp_path):
    """The fallback still card matches the animated card: ink ground, the answer in signal orange,
    and on a Short nothing below y 1240 (captions and YouTube's overlay live there)."""
    import numpy as np
    from PIL import Image

    import brand
    path, out = write_episode(tmp_path, script=SCRIPT)
    assert wc.main([str(path), "--out", str(out)]) == 0
    for name in ("equator_speed_9x16.png", "equator_speed_16x9.png"):
        px = np.array(Image.open(out / "cards" / name).convert("RGB")).astype(int)
        assert tuple(px[5, 5]) == brand.rgb(brand.INK)
        orange = (np.abs(px - brand.rgb(brand.SIGNAL)).sum(axis=2) < 30)
        assert orange.sum() > 5000, name                    # the big number
    tall = np.array(Image.open(out / "cards" / "equator_speed_9x16.png").convert("RGB")).astype(int)
    assert (np.abs(tall[1241:] - brand.rgb(brand.INK)).sum(axis=2) == 0).all()
