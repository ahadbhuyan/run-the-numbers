import channel_pulse as cp


class Exec:
    def __init__(self, v):
        self.v = v

    def execute(self):
        if isinstance(self.v, Exception):
            raise self.v
        return self.v


class FakeYT:
    def __init__(self):
        self.stats = {"a1": 1289, "b2": 4}

    def channels(self):
        class C:
            def list(self, **kw):
                return Exec({"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        return C()

    def playlistItems(self):
        class P:
            def list(self, **kw):
                assert kw["playlistId"] == "UU1"
                return Exec({"items": [{"contentDetails": {"videoId": "a1"}}, {"contentDetails": {"videoId": "b2"}}]})
        return P()

    def videos(self):
        svc = self

        class V:
            def list(self, **kw):
                return Exec({"items": [
                    {"id": i, "snippet": {"title": f"T {i}", "publishedAt": "2026-10-27T00:00:00Z"},
                     "status": {"privacyStatus": "public"},
                     "statistics": {"viewCount": str(n), "likeCount": "3", "commentCount": "2" if i == "a1" else "0"}}
                    for i, n in svc.stats.items()]})
        return V()

    def commentThreads(self):
        class T:
            def list(self, **kw):
                def th(i, text):
                    return {"id": i, "snippet": {"totalReplyCount": 0, "topLevelComment": {"snippet": {
                        "authorDisplayName": "@viewer", "textDisplay": text, "likeCount": 1,
                        "publishedAt": "2026-10-27T05:00:00Z"}}}}
                return Exec({"items": [th("c1", "Past tense?"), th("c2", "This is so cool")]})
        return T()


def test_flag_catches_corrections_not_praise():
    for t in ("Past tense?", "That's wrong, it's 19,900 miles", "Actually it's 340 m",
              "typo in the title", "should be 'doesn't'"):
        assert cp.flag(t), t
    for t in ("This is so cool", "Love this channel", "Do the Moon next please, this format is great!"):
        assert not cp.flag(t), t


def test_run_writes_report_and_marks_new_once(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cp, "OUT", tmp_path)
    monkeypatch.setattr(cp, "ROOT", tmp_path.parent)
    yt = FakeYT()
    assert cp.main([], service=yt) == 0
    first = capsys.readouterr().out
    assert "**NEW FLAG** @viewer" in first and "Past tense?" in first
    assert "first check" in first and "2 new comment(s), 1 flagged" in first

    yt.stats = {"a1": 1500, "b2": 10}
    assert cp.main([], service=yt) == 0
    second = capsys.readouterr().out
    assert "+211" in second and "+6" in second
    assert "**FLAG** @viewer" in second and "NEW" not in second.split("## Comments")[1]
    assert (tmp_path / "views.csv").read_text().count("\n") == 5  # header + 2 runs x 2 videos


def test_comments_unavailable_is_not_fatal():
    class Off:
        def commentThreads(self):
            class T:
                def list(self, **kw):
                    return Exec(RuntimeError("disabled"))
            return T()
    out = cp.comments(Off(), "x")
    assert out[0]["error"] is True
