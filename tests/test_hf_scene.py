import json

import hf_scene
import make_video as mv
import pytest

from pathlib import Path as _Path

# The sound effects are licensed (Epidemic Sound) and not in the public repo; tools/sfx/SOURCES.md lists them.
needs_sfx = pytest.mark.skipif(
    not any((_Path(__file__).resolve().parents[1] / "tools/sfx").glob("*.mp3")),
    reason="needs the licensed sound effects in tools/sfx/ (see tools/sfx/SOURCES.md)")

TPL = """<!doctype html><!-- see https://example.org in a comment: allowed -->
<div id="root" data-no-timeline data-duration="__DURATION__"></div>
<script>window.SCENE = /*__SCENE__*/null;</script>"""
NUMS = {"tunnel_real": {"si_value": 2290.8, "display": "38 minutes"}}


@pytest.mark.parametrize("item,want", [
    ("scene:tunnel", ("tunnel", None)),
    ("scene:tunnel/open", ("tunnel", "open")),
    ("scene:spin_stop/real-2", ("spin_stop", "real-2")),
    ("footage/a.mp4", None), ("scene:", None), ("scene:Tunnel", None), ("scene:a/b/c", None), (None, None),
])
def test_parse_spec(item, want):
    assert hf_scene.parse_spec(item) == want


def test_fill_puts_in_length_part_and_numbers():
    html = hf_scene.fill(TPL, 6.2, "open", NUMS)
    assert 'data-duration="6.200"' in html
    data = json.loads(html.split("window.SCENE = ")[1].split(";</script>")[0])
    assert data == {"duration": 6.2, "part": "open", "numbers": NUMS}


@pytest.mark.parametrize("bad,why", [
    (TPL.replace("__DURATION__", "5"), "__DURATION__"),
    (TPL.replace("/*__SCENE__*/null", "{}"), "__SCENE__"),
    (TPL + '<script src="https://cdn.jsdelivr.net/npm/three"></script>', "network"),
    (TPL + "<script>Math.random()</script>", "hf-seek"),
    (TPL + "<script>renderer.setAnimationLoop(f)</script>", "hf-seek"),
])
def test_fill_refuses_templates_that_break_the_contract(bad, why):
    with pytest.raises(hf_scene.SceneError, match=why.replace("*", r"\*")):
        hf_scene.fill(bad, 5.0, None, NUMS)


def test_cache_key_changes_with_length_part_numbers_and_template():
    k = hf_scene.scene_key(TPL, 186, "open", NUMS)
    assert k == hf_scene.scene_key(TPL, 186, "open", NUMS)
    assert len({k, hf_scene.scene_key(TPL, 187, "open", NUMS), hf_scene.scene_key(TPL, 186, "real", NUMS),
                hf_scene.scene_key(TPL, 186, "open", {}), hf_scene.scene_key(TPL + " ", 186, "open", NUMS)}) == 5


def test_render_scene_reports_a_missing_template(tmp_path, monkeypatch):
    monkeypatch.setattr(hf_scene, "ROOT", tmp_path)
    with pytest.raises(hf_scene.SceneError, match="missing"):
        hf_scene.render_scene("nope", "scene:tunnel/open", 5.0, numbers=NUMS)


def test_scene_takes_all_the_time_its_segment_has_left():
    pieces = mv.plan_fill([("scene:tunnel/open", None)], 14.0)
    assert len(pieces) == 1 and pieces[0]["dur"] == 14.0 and pieces[0]["scene"]
    pieces = mv.plan_fill([("card.png", None), ("scene:tunnel/real", None)], 13.9)
    assert [p["path"] for p in pieces] == ["card.png", "scene:tunnel/real"]
    assert pieces[0]["dur"] == pytest.approx(6.95) and sum(p["dur"] for p in pieces) == pytest.approx(13.9)
    pieces = mv.plan_fill([("clip.mp4", 4.0), ("scene:x", None)], 10.0)
    assert [(p["path"], round(p["dur"], 2)) for p in pieces] == [("clip.mp4", 4.0), ("scene:x", 6.0)]


def test_resolve_visuals_accepts_scene_items(tmp_path, monkeypatch):
    base = tmp_path / ".tmp" / "episodes" / "ep"
    base.mkdir(parents=True)
    monkeypatch.setattr(hf_scene, "ROOT", tmp_path)
    seg = {"id": "n9", "kind": "nasa", "arg": "x"}
    with pytest.raises(mv.BuildError, match="scene template missing"):
        mv.resolve_visuals(seg, {"n9": ["scene:tunnel/open"]}, base, True)
    (tmp_path / "episodes" / "ep" / "scenes").mkdir(parents=True)
    (tmp_path / "episodes" / "ep" / "scenes" / "tunnel.html").write_text(TPL)
    assert mv.resolve_visuals(seg, {"n9": ["scene:tunnel/open"]}, base, True) == [("scene:tunnel/open", None)]
    with pytest.raises(mv.BuildError, match="bad scene item"):
        mv.resolve_visuals(seg, {"n9": ["scene:Tunnel"]}, base, True)


# ---------- sound cues (levels and placement are tested in test_sfx.py) ----------
def _sfx_tpl(cues: dict) -> str:
    return TPL + f'<script type="application/json" id="sfx">{json.dumps(cues)}</script>'


@pytest.mark.parametrize("expr,want", [("1.5", 1.5), ("dur", 7.0), ("dur-1", 6.0), ("1.3*dur/6.2", 1.3 * 7 / 6.2),
                                       ("max(2.5, dur-1)", 6.0), ("min(2, dur)", 2.0), ("-0.5+dur", 6.5)])
def test_cue_times(expr, want):
    assert hf_scene._time(expr, 7.0) == pytest.approx(want)


@pytest.mark.parametrize("expr", ["__import__('os')", "dur.real", "open", "2**8", "1 +"])
def test_cue_times_refuse_anything_else(expr):
    with pytest.raises(hf_scene.SceneError):
        hf_scene._time(expr, 7.0)


def test_no_sound_block_means_no_cues():
    assert hf_scene.sfx_cues(TPL, "open", 6.0) == []


def test_scene_cues_use_the_part_and_need_a_role(fake_lib):
    tpl = _sfx_tpl({"open": [{"sound": "boom", "at": "dur-1", "role": "hit"}]})
    (c,) = hf_scene.sfx_cues(tpl, "open", 6.0)
    assert (c["sound"], c["role"]) == ("boom", "hit") and c["t"] == pytest.approx(5.0 + 1 / 30 - 0.1, abs=1e-3)
    assert hf_scene.sfx_cues(tpl, "real", 6.0) == []
    with pytest.raises(hf_scene.SceneError, match="no role"):
        hf_scene.sfx_cues(_sfx_tpl({"x": [{"sound": "boom", "at": "1"}]}), "x", 6.0)


def test_missing_sound_file_is_a_scene_error(fake_lib):
    with pytest.raises(hf_scene.SceneError, match="missing sound"):
        hf_scene.sfx_cues(_sfx_tpl({"x": [{"sound": "nope", "at": "1", "role": "pop"}]}), "x", 6.0)


@pytest.mark.parametrize("item,want", [("scene:tunnel/past@3.0", 3.0), ("scene:tunnel/past@2", 2.0),
                                       ("scene:tunnel/past", None), ("footage/a.mp4", None)])
def test_scene_length(item, want):
    assert hf_scene.scene_length(item) == want
    if item.startswith("scene:"):
        assert hf_scene.parse_spec(item) == ("tunnel", "past")


def test_plan_fill_scene_with_a_length_leaves_room_for_footage():
    pieces = mv.plan_fill([("scene:tunnel/past@3.0", None), ("footage/s.mp4", 10.0)], 8.0)
    assert [(p["path"], round(p["dur"], 2)) for p in pieces] == [("scene:tunnel/past", 3.0), ("footage/s.mp4", 5.0)]
    assert pieces[0]["scene"]


@needs_sfx
def test_tunnel_template_cues_resolve():
    tpl = (hf_scene.ROOT / "episodes/earth-physics-shorts/scenes/tunnel.html").read_text()
    for part in ("open", "past", "real"):
        cues = hf_scene.sfx_cues(tpl, part, 7.0)
        assert cues and all(0 <= c["t"] < 7.0 for c in cues)


def test_sound_edits_keep_the_cached_picture():
    a = hf_scene.scene_key(_sfx_tpl({"x": [{"sound": "boom", "at": "1", "role": "hit"}]}), 180, "x", NUMS)
    b = hf_scene.scene_key(_sfx_tpl({"x": [{"sound": "boom", "at": "2", "role": "pop"}]}), 180, "x", NUMS)
    assert a == b
