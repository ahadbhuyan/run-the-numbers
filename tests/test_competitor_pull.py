import datetime as dt

import competitor_pull as cp


def test_iso_durations():
    assert cp.seconds("PT1M5S") == 65 and cp.seconds("PT20M") == 1200 and cp.seconds("P1DT1H") == 90000
    assert cp.seconds("") == 0


def vid(i, secs, views, day):
    return {"id": f"v{i}", "snippet": {"title": f"T{i}", "publishedAt": f"2026-10-{day:02d}T00:00:00Z"},
            "contentDetails": {"duration": f"PT{secs}S"}, "statistics": {"viewCount": str(views)}}


def test_report_ranks_by_views_and_per_day():
    data = {"A": {"channel": {"statistics": {"subscriberCount": "100"}},
                  "videos": [vid(1, 60, 1000, 1), vid(2, 600, 5000, 1), vid(3, 70, 3000, 29)]}}
    lines = []
    cp.report(data, top=3, now=dt.datetime(2026, 10, 31, tzinfo=dt.timezone.utc), say=lines.append)
    assert lines[1].startswith("A | 100 | 3 | 2 | 65.0 s | 2000 |")
    by_day = lines[lines.index("\nTop 3 by views per day:") + 1]
    assert "v3" in by_day                       # 3,000 views in 2 days beats 5,000 in 30
