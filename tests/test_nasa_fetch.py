import csv

import pytest

import nasa_fetch as nf

NASA_VIDEO = {"nasa_id": "GSFC_20150729_Yarkovsky", "media_type": "video", "center": "GSFC",
              "title": "Yarkovsky effect", "description": "How sunlight pushes asteroids."}
NASA_PHOTO = {"nasa_id": "NHQ202409270003", "media_type": "image", "center": "HQ", "title": "Launch",
              "photographer": "NASA/Keegan Barber", "description": "A launch. Credit: (NASA/Keegan Barber)"}
SPACEX = {"nasa_id": "KSC-20210723-PH-SPX01_0004", "media_type": "image", "center": "KSC",
          "title": "Falcon 9", "photographer": "SpaceX", "description": "A Falcon 9 lifts off."}
SHARED = {"nasa_id": "webb_1", "media_type": "image", "center": "GSFC", "title": "Webb image",
          "description": "Deep field. Image credit: NASA, ESA, CSA, STScI"}
COURTESY = {"nasa_id": "old_1", "media_type": "image", "title": "Old photo",
            "description": "Photo courtesy of Getty Images."}


class Resp:
    def __init__(self, payload=None, content=b""):
        self.payload, self.content = payload, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload

    def iter_content(self, n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, items):
        self.items = items
        self.calls = []

    def get(self, url, params=None, stream=False, timeout=None):
        self.calls.append(url)
        if url.endswith("/search"):
            items = self.items
            if params and "nasa_id" in params:
                items = [d for d in items if d["nasa_id"] == params["nasa_id"]]
            return Resp({"collection": {"items": [{"data": [d], "href": "x"} for d in items]}})
        if "/asset/" in url:
            nid = url.rsplit("/", 1)[1]
            ext = "jpg" if not nid.startswith("GSFC") else "mp4"
            base = f"http://images-assets.nasa.gov/x/{nid}/{nid}"
            files = [f"{base}~medium.{ext}", f"{base}~orig.{ext}", f"{base}~thumb.jpg"]
            return Resp({"collection": {"items": [{"href": f} for f in files]}})
        return Resp(content=b"MEDIA BYTES")


@pytest.mark.parametrize("item, skipped", [
    (NASA_VIDEO, False), (NASA_PHOTO, False), (SPACEX, True), (SHARED, True), (COURTESY, True),
])
def test_third_party_filter(item, skipped):
    assert (nf.third_party_reason(item) is not None) == skipped


def test_listing_hides_third_party(capsys, tmp_path):
    s = FakeSession([NASA_VIDEO, SPACEX, NASA_PHOTO])
    assert nf.main(["launch", "--episode", "ep", "--media", "both"], session=s, root=tmp_path) == 0
    out = capsys.readouterr().out
    assert " 1. [video] Yarkovsky effect" in out and " 2. [image] Launch" in out
    assert "skipped KSC-20210723-PH-SPX01_0004: credited 'SpaceX'" in out
    assert not (tmp_path / "episodes").exists()  # listing writes nothing


def test_pick_downloads_and_logs_licence(tmp_path):
    s = FakeSession([SPACEX, NASA_VIDEO, NASA_PHOTO])
    assert nf.main(["launch", "--episode", "ep", "--media", "both", "--pick", "1,2"],
                   session=s, root=tmp_path) == 0
    footage = tmp_path / ".tmp/episodes/ep/footage"
    assert (footage / "GSFC_20150729_Yarkovsky.mp4").read_bytes() == b"MEDIA BYTES"
    assert (footage / "NHQ202409270003.jpg").exists()
    rows = list(csv.DictReader((tmp_path / "episodes/ep/assets.csv").open()))
    assert [r["id"] for r in rows] == ["GSFC_20150729_Yarkovsky", "NHQ202409270003"]
    assert rows[0]["download_url"].startswith("https://") and rows[0]["download_url"].endswith("~orig.mp4")
    assert rows[0]["credit"] == "NASA/GSFC" and rows[1]["credit"] == "NASA/Keegan Barber"
    assert "NASA Images and Media Usage Guidelines" in rows[0]["licence"]
    assert rows[0]["page_url"] == "https://images.nasa.gov/details/GSFC_20150729_Yarkovsky"


def test_repeat_pick_logs_once(tmp_path):
    s = FakeSession([NASA_VIDEO])
    for _ in range(2):
        assert nf.main(["--episode", "ep", "--pick", "GSFC_20150729_Yarkovsky"], session=s, root=tmp_path) == 0
    rows = list(csv.DictReader((tmp_path / "episodes/ep/assets.csv").open()))
    assert len(rows) == 1


def test_pick_third_party_by_id_refused(tmp_path, capsys):
    s = FakeSession([SPACEX])
    assert nf.main(["--episode", "ep", "--pick", SPACEX["nasa_id"]], session=s, root=tmp_path) == 1
    assert "skipped: credited 'SpaceX'" in capsys.readouterr().err
    assert not (tmp_path / "episodes/ep/assets.csv").exists()


def test_api_down_gives_clear_message(tmp_path, capsys):
    class Down:
        def get(self, *a, **k):
            raise nf.requests.ConnectionError("connection refused")
    assert nf.main(["earth", "--episode", "ep"], session=Down(), root=tmp_path) == 1
    assert "NASA search failed" in capsys.readouterr().err


def test_numbered_pick_without_media_refused(tmp_path, capsys):
    s = FakeSession([NASA_VIDEO, NASA_PHOTO])
    assert nf.main(["launch", "--episode", "ep", "--pick", "1"], session=s, root=tmp_path) == 2
    assert "needs the same --media" in capsys.readouterr().err
    assert s.calls == []  # no search, no download
    assert not (tmp_path / ".tmp").exists()


def test_pick_by_id_needs_no_media(tmp_path):
    s = FakeSession([NASA_PHOTO])
    assert nf.main(["--episode", "ep", "--pick", "NHQ202409270003"], session=s, root=tmp_path) == 0


class SizedSession(FakeSession):
    """~orig is 2 GB, ~medium is 50 MB."""
    def head(self, url, timeout=None, allow_redirects=False):
        r = Resp()
        r.headers = {"content-length": str(2_000_000_000 if "~orig" in url else 50_000_000)}
        return r


def test_max_mb_takes_smaller_rendition(tmp_path):
    s = SizedSession([NASA_VIDEO])
    assert nf.main(["--episode", "ep", "--pick", "GSFC_20150729_Yarkovsky", "--max-mb", "300"],
                   session=s, root=tmp_path) == 0
    rows = list(csv.DictReader((tmp_path / "episodes/ep/assets.csv").open()))
    assert rows[0]["download_url"].endswith("~medium.mp4")


def test_max_mb_too_small_downloads_nothing(tmp_path, capsys):
    s = SizedSession([NASA_VIDEO])
    assert nf.main(["--episode", "ep", "--pick", "GSFC_20150729_Yarkovsky", "--max-mb", "10"],
                   session=s, root=tmp_path) == 1
    assert "over the size limit" in capsys.readouterr().err
    assert not (tmp_path / ".tmp/episodes/ep/footage").exists() or not any((tmp_path / ".tmp/episodes/ep/footage").iterdir())


def test_max_mb_never_takes_mobile(tmp_path, capsys):
    class MobileOnly(SizedSession):
        def get(self, url, params=None, stream=False, timeout=None):
            if "/asset/" in url:
                base = "http://images-assets.nasa.gov/x/v/v"
                return Resp({"collection": {"items": [{"href": f"{base}~orig.mp4"}, {"href": f"{base}~mobile.mp4"}]}})
            return super().get(url, params, stream, timeout)
    s = MobileOnly([NASA_VIDEO])
    assert nf.main(["--episode", "ep", "--pick", "GSFC_20150729_Yarkovsky", "--max-mb", "300"],
                   session=s, root=tmp_path) == 1
    assert "ffmpeg" in capsys.readouterr().err


def test_credit_line_drops_trailing_html():
    d = {"nasa_id": "x", "photographer": "NASA/NOAA  For more information go to: <a href=\"http://x\">x</a>"}
    assert nf.credit_line(d) == "NASA/NOAA"
    d = {"nasa_id": "y", "photographer": "NASA/NOAA/GSFC/Suomi NPP/VIIRS/Norman Kuring  <b><a href=\"x\">"}
    assert nf.credit_line(d) == "NASA/NOAA/GSFC/Suomi NPP/VIIRS/Norman Kuring"
