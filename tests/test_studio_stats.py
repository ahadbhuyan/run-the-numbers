import csv
import datetime as dt
import json

import studio_stats as ss
import youtube_upload as yu


class FakeAnalytics:
    """Stands in for build('youtubeAnalytics', 'v2'): answers reports().query(...).execute()."""

    def __init__(self, video_rows, traffic, fail=False):
        self.video_rows, self.traffic, self.fail, self.calls = video_rows, traffic, fail, []

    def reports(self):
        return self

    def query(self, **kw):
        self.calls.append(kw)
        self._kw = kw
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError("accessNotConfigured")
        kw = self._kw
        if kw["dimensions"] == "video":
            want = kw["filters"].removeprefix("video==").split(",")
            return {"rows": [r for r in self.video_rows if r[0] in want]}
        return {"rows": self.traffic.get(kw["filters"].removeprefix("video=="), [])}


def write_log(tmp_path):
    d = tmp_path / "episodes/ep"
    d.mkdir(parents=True)
    with (d / "uploads.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=yu.LOG_FIELDS)
        w.writeheader()
        w.writerow({"uploaded": "2026-10-27T01:00:00Z", "video_id": "AAA", "file": "short1.mp4",
                    "title": "Live one #shorts", "privacy": "public", "publish_at": ""})
        w.writerow({"uploaded": "2026-10-27T01:00:00Z", "video_id": "BBB", "file": "short2.mp4",
                    "title": "Scheduled later", "privacy": "private", "publish_at": "2026-12-20T15:00:00Z"})
        w.writerow({"uploaded": "2026-10-27T01:00:00Z", "video_id": "CCC", "file": "short3.mp4",
                    "title": "Too new #shorts", "privacy": "public", "publish_at": ""})
    return tmp_path / "episodes"


NOW = dt.datetime(2026, 12, 8, 13, 0, tzinfo=dt.timezone.utc)


def test_read_api_numbers():
    ya = FakeAnalytics([["AAA", 1168, 758, 66.52, 37, 0]],
                       {"AAA": [["SHORTS", 1127], ["YT_SEARCH", 31], ["NO_LINK_OTHER", 2], ["YT_OTHER_PAGE", 8]]})
    v = ss.read_api(["AAA"], ya, "2026-12-08")["AAA"]
    assert v == {"views": 1168.0, "engaged_views": 758.0, "engaged_pct": 64.9, "avg_pct": 66.5,
                 "avg_view": "0:37", "subs": 0, "shorts_feed_pct": 96.5}
    assert ya.calls[0]["filters"] == "video==AAA" and ya.calls[0]["startDate"] == ss.START


def test_reads_only_live_videos_and_compares(tmp_path, capsys):
    eps = write_log(tmp_path)
    pulse = tmp_path / "pulse"
    pulse.mkdir()
    (pulse / "studio_2026-12-01.json").write_text(json.dumps(
        {"read_at": "2026-12-01T12:00Z", "videos": [{"id": "AAA", "views": 1000.0, "engaged_pct": 60.0}]}))
    ya = FakeAnalytics([["AAA", 1168, 758, 66.52, 37, 0]], {"AAA": [["SHORTS", 1168]]})
    assert ss.main([], ya=ya, now=NOW, pulse=pulse, episodes=eps, sync=False) == 1   # CCC has no data yet
    assert ya.calls[0]["filters"] == "video==AAA,CCC"                               # BBB isn't live
    md = (pulse / "studio_2026-12-08.md").read_text()
    assert "| Live one | 2026-10-27 01:00Z | 1,168 (+168) | 64.9 (+4.9) | 66.5 | 0:37 | 100.0 | 0 |" in md
    assert "| Too new | 2026-10-27 01:00Z | NO DATA YET |" in md
    assert "no data yet" in capsys.readouterr().err


def test_old_studio_reads_are_not_compared_as_engaged(tmp_path):
    eps = write_log(tmp_path)
    pulse = tmp_path / "pulse"
    pulse.mkdir()
    (pulse / "studio_2026-11-19.json").write_text(json.dumps(
        {"read_at": "2026-11-19T12:00Z", "videos": [{"id": "AAA", "views": 1000.0, "stayed_pct": 70.0}]}))
    ya = FakeAnalytics([["AAA", 1168, 758, 66.52, 37, 0]], {})
    ss.main(["--ids", "AAA"], ya=ya, now=NOW, pulse=pulse, episodes=eps, sync=False)
    assert "| 64.9 |" in (pulse / "studio_2026-12-08.md").read_text()


def test_api_not_reachable(tmp_path, capsys):
    eps = write_log(tmp_path)
    ya = FakeAnalytics([], {}, fail=True)
    assert ss.main([], ya=ya, now=NOW, pulse=tmp_path / "p", episodes=eps, sync=False) == 2
    assert "Analytics API could not be read" in capsys.readouterr().err


def test_same_day_rerun_adds_to_todays_file(tmp_path):
    p = tmp_path / "studio_2026-12-08.json"
    p.write_text(json.dumps({"videos": [{"id": "A", "views": 5}, {"id": "B", "views": 9}]}))
    out = {v["id"]: v for v in ss.merge_today(p, [{"id": "A", "failed": True}, {"id": "C", "views": 1}])}
    assert out["A"]["views"] == 5 and out["B"]["views"] == 9 and out["C"]["views"] == 1
