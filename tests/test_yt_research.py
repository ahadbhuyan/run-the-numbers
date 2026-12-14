import datetime as dt

import yt_research as yr

NOW = dt.datetime(2026, 10, 27, tzinfo=dt.timezone.utc)


class _Req:
    def __init__(self, resp):
        self.resp = resp

    def execute(self):
        return self.resp


class FakeService:
    """search returns v1+v2 for every query; v1 is from a tiny channel, v2 from a huge one."""

    def __init__(self):
        self.searches = []

    def search(self):
        svc = self

        class S:
            def list(self, **kw):
                svc.searches.append(kw)
                return _Req({"items": [{"id": {"videoId": "v1"}}, {"id": {"videoId": "v2"}}]})
        return S()

    def videos(self):
        class V:
            def list(self, **kw):
                assert kw["id"] == "v1,v2"
                return _Req({"items": [
                    {"id": "v1", "snippet": {"title": "What if X", "channelId": "small", "channelTitle": "Small",
                                             "publishedAt": "2026-07-29T00:00:00Z"},
                     "statistics": {"viewCount": "900000"}, "contentDetails": {"duration": "PT14M5S"}},
                    {"id": "v2", "snippet": {"title": "What if Y", "channelId": "big", "channelTitle": "Big",
                                             "publishedAt": "2026-10-17T00:00:00Z"},
                     "statistics": {"viewCount": "2000000"}, "contentDetails": {"duration": "PT59S"}},
                ]})
        return V()

    def channels(self):
        class C:
            def list(self, **kw):
                return _Req({"items": [
                    {"id": "small", "snippet": {"publishedAt": "2026-01-01T00:00:00Z"},
                     "statistics": {"subscriberCount": "3000", "videoCount": "10", "viewCount": "1000000"}},
                    {"id": "big", "snippet": {"publishedAt": "2015-01-01T00:00:00Z"},
                     "statistics": {"subscriberCount": "10000000", "videoCount": "500", "viewCount": "9"}},
                ]})
        return C()


def test_parse_duration():
    assert yr.parse_duration("PT14M5S") == 845
    assert yr.parse_duration("PT1H") == 3600
    assert yr.parse_duration("PT59S") == 59
    assert yr.parse_duration("P0D") == 0
    assert yr.parse_duration("") == 0


def test_scan_ranks_small_channel_hit_first_and_dedupes():
    svc = FakeService()
    rows = yr.scan(svc, ["what if a", "what if b"], days=365, now=NOW, say=lambda *_: None)
    assert [r["video_id"] for r in rows] == ["v1", "v2"]  # 300x beats 0.2x despite fewer views
    v1, v2 = rows
    assert v1["outlier"] == 300.0 and v1["kind"] == "long" and v1["views_per_day"] == 10000
    assert v1["queries"] == "what if a | what if b"
    assert v2["kind"] == "short"
    assert svc.searches[0]["publishedAfter"] == "2025-10-27T00:00:00Z"
    assert svc.searches[0]["order"] == "viewCount"


def test_csv_round_trip_and_young_channel(tmp_path):
    rows = yr.scan(FakeService(), ["q"], days=365, now=NOW, say=lambda *_: None)
    out = tmp_path / "scan.csv"
    yr.write_csv(rows, out)
    back = yr.read_csv(out)
    assert back[0]["views"] == 900000 and back[0]["outlier"] == 300.0
    chans = {c["channel"]: c for c in yr.channel_summary(back)}
    assert chans["Small"]["young"] and not chans["Big"]["young"]


def test_missing_queries_file_is_usage_error(tmp_path):
    assert yr.main(["scan", "--queries", str(tmp_path / "nope.txt")], service=object()) == 2
