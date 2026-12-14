import pytest
import sfx

FRAME = 1 / 30


def test_peak_lands_one_frame_after_its_picture(fake_lib):
    c = sfx.cue("boom", 2.0, "hit")
    assert c["t"] == pytest.approx(2.0 + FRAME - 0.1, abs=1e-3) and (c["from"], c["len"], c["fade"]) == (0.0, 3.0, 0.0)


def test_cue_before_its_piece_skips_the_head(fake_lib):
    c = sfx.cue("boom", 0.0, "pop", peak=0.5)
    assert c["t"] == 0.0 and c["from"] == pytest.approx(0.5 - FRAME, abs=1e-3) and c["len"] == pytest.approx(2.5 + FRAME, abs=1e-3)


def test_cut_at_ends_with_a_fade(fake_lib):
    c = sfx.cue("boom", 1.0, "tick", peak=0.0, cut_at=2.2)
    assert c["len"] == pytest.approx(1.2 - FRAME, abs=1e-3) and c["fade"] == sfx.FADE


def test_missing_sound_and_bad_role(fake_lib):
    with pytest.raises(sfx.SfxError, match="missing sound"):
        sfx.cue("nope", 1.0, "pop")
    with pytest.raises(sfx.SfxError, match="unknown sound role"):
        sfx.gain_db("boom", "bang", -16.0)


def test_gain_follows_the_role_relative_to_the_voice(fake_lib):
    # loudest 0.4 s lands at voice + ROLE_DB, whatever the file's own level
    assert sfx.gain_db("boom", "tick", -16.0) == pytest.approx(-16.0 + sfx.ROLE_DB["tick"] + 10.0, abs=1e-3)
    assert sfx.gain_db("boom", "pop", -16.0, trim=-3) == pytest.approx(-16.0 + sfx.ROLE_DB["pop"] + 10.0 - 3, abs=1e-3)
    # never pushed past the true-peak ceiling
    assert sfx.gain_db("boom", "hit", 0.0) == pytest.approx(sfx.TRUE_PEAK_MAX + 2.0, abs=1e-3)


def test_roles_keep_every_effect_under_the_voice():
    assert max(sfx.ROLE_DB.values()) <= 0 and sfx.ROLE_DB["tick"] < sfx.ROLE_DB["pop"] < sfx.ROLE_DB["hit"]


def test_filters_place_each_cue_and_drop_late_ones(fake_lib):
    cues = [sfx.cue("boom", 1.0, "hit", cut_at=1.8), sfx.cue("boom", 10.2, "pop")]
    ins, filt = sfx.filters(cues, 3, 10.0, -16.0)
    assert ins == ["-i", str(fake_lib / "boom.mp3")]
    (f,) = filt
    assert f.startswith("[3:a]atrim=start=0.000") and f.endswith("adelay=933:all=1[s0]")
    assert "volume=-6.0dB" in f and "afade=t=out" in f


def test_bus_ducks_broadband_sounds_harder_than_pops():
    assert sfx.bus([], "[vs]") == []
    one = sfx.bus(["hit"], "[vs]")
    assert one == ["[vs]anull[vkh]", "[s0]anull[bh]", f"[bh][vkh]{sfx.DUCK}[dh]", "[dh]anull[sduck]"]
    two = sfx.bus(["hit", "pop", "whoosh", "tick"], "[vs]")
    assert two[0] == "[vs]asplit=2[vkh][vkl]"
    assert "[s0][s2]amix=inputs=2:normalize=0[bh]" in two and "[s1][s3]amix=inputs=2:normalize=0[bl]" in two
    assert f"[bl][vkl]{sfx.DUCK_LIGHT}[dl]" in two and two[-1] == "[dh][dl]amix=inputs=2:normalize=0[sduck]"


def test_spiky_sounds_are_capped_by_their_peak(fake_lib, monkeypatch):
    monkeypatch.setattr(sfx, "measure", lambda name: {"peak": 0.5, "momentary_max": -33.0, "true_peak": -11.0,
                                                      "duration": 0.7})
    # loudness alone would give -16 - 7 + 33 = +10 dB; the peak cap holds it to -16 - 7 + 14 + 11 = +2
    assert sfx.gain_db("glass", "pop", -16.0) == pytest.approx(-16.0 + sfx.ROLE_DB["pop"] + sfx.PEAK_OVER + 11.0)
