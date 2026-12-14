import csv

import organize_videos as ov

HEADER = "uploaded,video_id,url,file,title,privacy,publish_at,ai_disclosure\n"


def make_episode(root, slug, rows, files):
    ep = root / "episodes" / slug
    ep.mkdir(parents=True)
    (ep / "uploads.csv").write_text(HEADER + "".join(rows))
    out = root / ".tmp" / "episodes" / slug / "out"
    out.mkdir(parents=True)
    for name in files:
        (out / name).write_bytes(b"video " + name.encode())


def test_target_name_strips_tag_and_unsafe_characters():
    assert ov.target_name("What if Apophis doesn't miss? #shorts", "2026-10-27T00:47:04Z") == \
        "2026-10-27 - What if Apophis doesn't miss.mp4"
    assert ov.target_name("A/B: test", "2026-10-28T15:00:00Z") == "2026-10-28 - AB test.mp4"


def test_organize_sorts_by_form_and_writes_index(tmp_path):
    make_episode(tmp_path, "ep", [
        't,id1,https://youtu.be/id1,script.mp4,Long one,public,2026-10-26T23:26:31Z,True\n',
        't,id2,https://youtu.be/id2,short1.mp4,"Short, one #shorts",public,2026-10-27T00:00:38Z,True\n',
    ], ["script.mp4", "short1.mp4"])
    rows, missing, stale = ov.organize(tmp_path)
    assert not missing and not stale
    assert (tmp_path / "videos/Long videos/2026-10-26 - Long one.mp4").read_bytes() == b"video script.mp4"
    assert (tmp_path / "videos/Shorts/2026-10-27 - Short, one.mp4").read_bytes() == b"video short1.mp4"
    index = list(csv.DictReader((tmp_path / "videos/index.csv").open()))
    assert [r["form"] for r in index] == ["Long", "Short"]
    assert index[1]["title"] == "Short, one" and index[1]["youtube"] == "https://youtu.be/id2"


def test_rerun_skips_existing_reports_missing_and_stale(tmp_path):
    make_episode(tmp_path, "ep", [
        't,id1,https://youtu.be/id1,short1.mp4,New title #shorts,public,2026-10-27T00:00:00Z,True\n',
        't,id2,https://youtu.be/id2,short2.mp4,Gone #shorts,public,2026-10-27T04:00:00Z,True\n',
    ], ["short1.mp4"])
    old = tmp_path / "videos/Shorts/2026-10-27 - Old title.mp4"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    ov.organize(tmp_path)
    kept = tmp_path / "videos/Shorts/2026-10-27 - New title.mp4"
    kept.write_bytes(b"edited by founder")
    rows, missing, stale = ov.organize(tmp_path)
    assert kept.read_bytes() == b"edited by founder"
    assert [p.name for p in missing] == ["short2.mp4"]
    assert stale == [old] and old.exists()
    assert len(rows) == 1
