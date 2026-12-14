import csv
import json
import subprocess

import pytest
from PIL import Image

import clip_intake as ci


@pytest.fixture(scope="module")
def tiny_video(tmp_path_factory):
    """A real 10 s, 9:16 test clip (small and fast to make)."""
    p = tmp_path_factory.mktemp("v") / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=90x160:rate=5:duration=10",
                    "-pix_fmt", "yuv420p", str(p)], check=True)
    return p.read_bytes()


class Resp:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Session:
    def __init__(self, by_url, fail_first=0):
        self.by_url, self.fail_first, self.calls = by_url, fail_first, []

    def get(self, url, stream=False, timeout=None):
        self.calls.append((url, timeout))
        if self.fail_first:
            self.fail_first -= 1
            raise ci.requests.ConnectionError("reset")
        return Resp(self.by_url[url])


def setup_ep(tmp_path, clips):
    (tmp_path / "episodes/ep").mkdir(parents=True)
    hf = tmp_path / ".tmp/episodes/ep/higgsfield"
    hf.mkdir(parents=True)
    (hf / "clips.json").write_text(json.dumps(clips))
    return tmp_path


def rows(root):
    return list(csv.DictReader((root / "episodes/ep/assets.csv").open()))


def test_clips_download_log_and_sheet(tmp_path, tiny_video, capsys):
    root = setup_ep(tmp_path, {"v1": {"job": "job-1", "url": "https://x/1.mp4", "title": "Moon over ocean"},
                               "v2": {"job": "job-2", "url": "https://x/2.mp4", "title": "Impact"}})
    s = Session({"https://x/1.mp4": tiny_video, "https://x/2.mp4": tiny_video})
    assert ci.main(["clips", "ep"], root=root, session=s) == 0
    assert all(t == ci.TIMEOUT for _, t in s.calls)  # never an open-ended wait
    r = rows(root)
    assert [x["id"] for x in r] == ["job-1", "job-2"]
    assert r[0]["source"] == ci.HF_SOURCE and r[0]["title"] == "Moon over ocean"
    assert r[0]["file"] == ".tmp/episodes/ep/higgsfield/v1.mp4"
    sheet = Image.open(root / ".tmp/episodes/ep/clips_sheet.jpg")
    assert sheet.size[0] == 2 * 180  # one column per clip
    # re-running downloads nothing and logs nothing new
    s2 = Session({})
    assert ci.main(["clips", "ep"], root=root, session=s2) == 0
    assert s2.calls == [] and len(rows(root)) == 2


def test_clip_retry_after_reset(tmp_path, tiny_video):
    root = setup_ep(tmp_path, {"v1": {"job": "j", "url": "https://x/1.mp4", "title": "t"}})
    s = Session({"https://x/1.mp4": tiny_video}, fail_first=1)
    assert ci.intake_clips("ep", root, s, say=lambda *_: None, sleep=lambda _: None) == 0
    assert len(s.calls) == 2


def test_clip_gives_up_after_three_tries(tmp_path, capsys):
    root = setup_ep(tmp_path, {"v1": {"job": "j", "url": "https://x/1.mp4", "title": "t"}})
    s = Session({}, fail_first=9)
    assert ci.intake_clips("ep", root, s, sleep=lambda _: None) == 1
    assert len(s.calls) == ci.TRIES
    assert "download failed after 3 tries" in capsys.readouterr().out
    assert not (root / ".tmp/episodes/ep/higgsfield/v1.mp4.part").exists()


def test_broken_clip_deleted_and_not_logged(tmp_path, capsys):
    root = setup_ep(tmp_path, {"v1": {"job": "j", "url": "https://x/1.mp4", "title": "t"}})
    assert ci.main(["clips", "ep"], root=root, session=Session({"https://x/1.mp4": b"<html>error</html>"})) == 1
    assert "not a playable video" in capsys.readouterr().out
    assert not (root / ".tmp/episodes/ep/higgsfield/v1.mp4").exists()
    assert not (root / "episodes/ep/assets.csv").exists()


def test_missing_url_reported(tmp_path, capsys):
    root = setup_ep(tmp_path, {"v1": {"job": "j"}})
    assert ci.main(["clips", "ep"], root=root, session=Session({})) == 1
    assert "no url" in capsys.readouterr().out


def test_footage_shrinks_huge_stills_and_makes_sheet(tmp_path):
    (tmp_path / "episodes/ep").mkdir(parents=True)
    fd = tmp_path / ".tmp/episodes/ep/footage"
    fd.mkdir(parents=True)
    Image.new("RGB", (5000, 1000), "gray").save(fd / "big.jpg")
    Image.new("RGB", (800, 1200), "blue").save(fd / "small.png")
    assert ci.main(["footage", "ep"], root=tmp_path) == 0
    assert Image.open(fd / "big.jpg").size == (4000, 800)
    assert Image.open(fd / "small.png").size == (800, 1200)
    assert (tmp_path / ".tmp/episodes/ep/footage_sheet.jpg").exists()


def test_music_downloads_once_and_logs(tmp_path):
    (tmp_path / "episodes/ep").mkdir(parents=True)
    got = []

    def get(tid, out):
        got.append(tid)
        out.write_bytes(b"ID3")
        return out
    for _ in range(2):
        assert ci.intake_music("ep", "trk-1", "Space Whales", tmp_path, get=get, say=lambda *_: None) == 0
    assert got == ["trk-1"]
    r = rows(tmp_path)
    assert len(r) == 1 and r[0]["file"] == ".tmp/episodes/ep/music/space_whales.mp3"
    assert r[0]["source"] == "Epidemic Sound" and r[0]["licence"] == ci.MUSIC_LICENCE


def test_box_916_fits_and_centres():
    # whole 1920x1080 frame: full-height 9:16 strip in the middle
    assert ci.box_916(None, 1920, 1080) == (657, 0, 606, 1080)
    # a box limited to the top 80% keeps 9:16 and stays inside the box
    x, y, cw, ch = ci.box_916([0.3, 0, 0.7, 0.8], 1920, 1080)
    assert abs(cw / ch - 9 / 16) < 0.01 and y >= 0 and y + ch <= 0.8 * 1080 + 1
    assert x >= 0 and x + cw <= 1920


def test_cuts_crop_log_with_source_credit(tmp_path, capsys):
    slug = "b"
    src = tmp_path / ".tmp" / "episodes" / slug / "footage" / "wide.mp4"
    src.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=5:duration=6",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    ep = tmp_path / "episodes" / slug
    ep.mkdir(parents=True)
    with (ep / "assets.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["added", "file", "source", "id", "title", "page_url", "download_url",
                                          "credit", "licence"])
        w.writeheader()
        w.writerow({"added": "2026-10-30", "file": f".tmp/episodes/{slug}/footage/wide.mp4", "source": "NASA",
                    "id": "X1", "title": "Wide", "page_url": "", "download_url": "", "credit": "NASA/JSC",
                    "licence": "NASA media"})
    (ep / "cuts.yaml").write_text("a: {src: footage/wide.mp4, start: 1, end: 3, box: [0, 0, 1, 0.8]}\n"
                                  "gone: {src: footage/none.mp4, start: 0, end: 1}\n")
    assert ci.main(["cuts", slug], root=tmp_path) == 1  # the missing source fails, the rest still runs
    out = tmp_path / ".tmp" / "episodes" / slug / "footage" / "cut_a.mp4"
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out)],
                       capture_output=True, text=True)
    assert p.stdout.strip() == "1080,1920"
    assert 1.8 < ci.duration(out) < 2.2
    rows = list(csv.DictReader((ep / "assets.csv").open()))
    cut = [r for r in rows if r["file"].endswith("cut_a.mp4")][0]
    assert cut["credit"] == "NASA/JSC" and cut["id"] == "X1@1-3"
    assert (tmp_path / ".tmp" / "episodes" / slug / "cuts_sheet.jpg").exists()
    assert "none.mp4 not found" in capsys.readouterr().out
