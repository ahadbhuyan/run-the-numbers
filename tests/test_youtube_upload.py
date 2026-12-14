import csv
import datetime as dt
import os

import pytest
import youtube_upload as yu
from googleapiclient.errors import HttpError


class Resp(dict):
    def __init__(self, status):
        super().__init__(status=str(status))
        self.status = status
        self.reason = "x"


class FakeRequest:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)

    def next_chunk(self):
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return None, o


class FakeService:
    def __init__(self, outcomes=({"id": "abc123"},), thumb_error=None):
        self.outcomes = outcomes
        self.thumb_error = thumb_error
        self.inserted = None
        self.thumb_for = None
        self.deleted = []

    def videos(self):
        svc = self

        class V:
            def insert(self, part, body, media_body):
                svc.inserted = body
                return FakeRequest(svc.outcomes)

            def delete(self, id):
                svc.deleted.append(id)
                return type("E", (), {"execute": lambda s: {}})()
        return V()

    def thumbnails(self):
        svc = self

        class T:
            def set(self, videoId, media_body):
                svc.thumb_for = videoId

                class E:
                    def execute(self_inner):
                        if svc.thumb_error:
                            raise svc.thumb_error
                        return {}
                return E()
        return T()

    def channels(self):
        class C:
            def list(self, **kw):
                class E:
                    def execute(self_inner):
                        return {"items": [{"id": "UC1", "snippet": {"title": "Run The Numbers", "customUrl": "@runthenumbers"},
                                           "statistics": {"subscriberCount": "0"}}]}
                return E()
        return C()


def http_error(status):
    return HttpError(Resp(status), b"{}")


@pytest.fixture(autouse=True)
def isolated_logs(tmp_path, monkeypatch):
    """Never read the real channel's upload logs or touch the real queue."""
    monkeypatch.setattr(yu, "EPISODES", tmp_path / "episodes")
    monkeypatch.setattr(yu, "QUEUE", tmp_path / "queue.json")
    monkeypatch.setattr(yu, "QUEUE_LOCK", tmp_path / "queue.lock")
    monkeypatch.setattr(yu, "QUEUE_LOG", tmp_path / "queue.log")


@pytest.fixture
def ep(tmp_path):
    (tmp_path / "description.md").write_text("The real math.\n\nSources: nasa.gov")
    (tmp_path / "thumb.png").write_bytes(b"\x89PNG" + b"0" * 100)
    (tmp_path / "video.mp4").write_bytes(b"0" * 1000)
    return tmp_path


def write_meta(ep, **over):
    meta = {"title": "What If Earth Stopped Spinning?", "description_file": "description.md",
            "tags": ["science"], "ai_disclosure": False, "thumbnail": "thumb.png"}
    meta.update(over)
    meta = {k: v for k, v in meta.items() if v is not None}
    import yaml
    p = ep / "upload.yaml"
    p.write_text(yaml.safe_dump(meta))
    return p


def future(days=3):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_defaults_private_not_for_kids(ep):
    m = yu.load_meta(write_meta(ep))
    s = m["body"]["status"]
    assert s == {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False}
    assert m["body"]["snippet"]["categoryId"] == "28"
    assert m["body"]["snippet"]["description"].startswith("The real math.")


def test_ai_disclosure_is_required(ep):
    with pytest.raises(yu.MetaError, match="ai_disclosure: required"):
        yu.load_meta(write_meta(ep, ai_disclosure=None))
    with pytest.raises(yu.MetaError, match="ai_disclosure"):
        yu.load_meta(write_meta(ep, ai_disclosure="maybe"))


def test_ai_disclosure_true_passes_through(ep):
    assert yu.load_meta(write_meta(ep, ai_disclosure=True))["body"]["status"]["containsSyntheticMedia"] is True


def test_schedule_needs_private_and_future(ep):
    m = yu.load_meta(write_meta(ep, publish_at=future()))
    assert m["body"]["status"]["publishAt"].endswith("Z")
    with pytest.raises(yu.MetaError, match="needs privacy: private"):
        yu.load_meta(write_meta(ep, publish_at=future(), privacy="public"))
    with pytest.raises(yu.MetaError, match="in the past"):
        yu.load_meta(write_meta(ep, publish_at="2020-01-01T00:00:00Z"))
    with pytest.raises(yu.MetaError, match="timezone"):
        yu.load_meta(write_meta(ep, publish_at="2099-01-01T10:00:00"))


@pytest.mark.parametrize("over, msg", [
    ({"title": "x" * 101}, "title: 101 characters"),
    ({"title": "a <b>"}, "rejects < and >"),
    ({"privacy": "secret"}, "privacy: 'secret'"),
    ({"thumbnail": "nope.png"}, "thumbnail: .* not found"),
    ({"tags": ["t" * 300, "u" * 300]}, "500-character"),
])
def test_bad_metadata_named(ep, over, msg):
    with pytest.raises(yu.MetaError, match=msg):
        yu.load_meta(write_meta(ep, **over))


def test_placeholder_in_description_blocked(ep):
    (ep / "description.md").write_text("Speed: {{equator_speed}}")
    with pytest.raises(yu.MetaError, match="placeholders"):
        yu.load_meta(write_meta(ep))


def test_big_thumbnail_blocked(ep):
    (ep / "thumb.png").write_bytes(b"0" * (yu.THUMB_MAX + 1))
    with pytest.raises(yu.MetaError, match="2048 KB"):
        yu.load_meta(write_meta(ep))


def test_upload_sets_thumbnail_and_logs(ep, capsys):
    svc = FakeService()
    rc = yu.main(["upload", str(ep / "video.mp4"), str(write_meta(ep))], service=svc)
    assert rc == 0
    assert svc.inserted["status"]["privacyStatus"] == "private"
    assert svc.thumb_for == "abc123"
    rows = list(csv.DictReader((ep / "uploads.csv").open()))
    assert rows[0]["url"] == "https://youtu.be/abc123" and rows[0]["ai_disclosure"] == "False"
    assert "youtu.be/abc123" in capsys.readouterr().out


def test_dry_run_uploads_nothing(ep):
    svc = FakeService()
    assert yu.main(["upload", str(ep / "video.mp4"), str(write_meta(ep)), "--dry-run"], service=svc) == 0
    assert svc.inserted is None and not (ep / "uploads.csv").exists()


def test_bad_meta_exits_1_before_upload(ep, capsys):
    svc = FakeService()
    assert yu.main(["upload", str(ep / "video.mp4"), str(write_meta(ep, title=""))], service=svc) == 1
    assert svc.inserted is None
    assert "title: missing" in capsys.readouterr().err


def test_missing_video_exits_2(ep):
    assert yu.main(["upload", str(ep / "nope.mp4"), str(write_meta(ep))], service=FakeService()) == 2


def test_server_errors_retried(ep):
    slept = []
    svc = FakeService(outcomes=[http_error(503), http_error(500), {"id": "z9"}])
    resp = yu.upload(svc, ep / "video.mp4", yu.load_meta(write_meta(ep)), say=lambda *_: None, sleep=slept.append)
    assert resp["id"] == "z9" and slept == [2, 4]


def test_client_error_not_retried(ep):
    svc = FakeService(outcomes=[http_error(400)])
    with pytest.raises(HttpError):
        yu.upload(svc, ep / "video.mp4", yu.load_meta(write_meta(ep)), say=lambda *_: None, sleep=lambda _: None)


def test_unverified_channel_thumbnail_403_is_a_warning(ep):
    said = []
    svc = FakeService(thumb_error=http_error(403))
    resp = yu.upload(svc, ep / "video.mp4", yu.load_meta(write_meta(ep)), say=said.append, sleep=lambda _: None)
    assert resp["id"] == "abc123"
    assert any("phone-verified" in s for s in said)


def test_whoami(capsys):
    assert yu.main(["whoami"], service=FakeService()) == 0
    assert "Run The Numbers @runthenumbers" in capsys.readouterr().out


def test_not_signed_in_message(tmp_path, monkeypatch):
    monkeypatch.setattr(yu, "TOKEN", tmp_path / "token.json")
    with pytest.raises(SystemExit, match="Not signed in"):
        yu.get_credentials(interactive=False)


def test_auth_without_client_secrets_explains_setup(tmp_path, monkeypatch):
    monkeypatch.setattr(yu, "TOKEN", tmp_path / "token.json")
    monkeypatch.setattr(yu, "CLIENT_SECRETS", tmp_path / "credentials.json")
    with pytest.raises(SystemExit, match="YouTube Data API v3"):
        yu.get_credentials(interactive=True)


def test_thumbnail_command_sets_and_explains_403(tmp_path, capsys):
    img = tmp_path / "t.jpg"
    img.write_bytes(b"\xff\xd8jpeg")
    svc = FakeService()
    assert yu.main(["thumbnail", "abc123", str(img)], service=svc) == 0
    assert "Thumbnail set" in capsys.readouterr().out
    svc = FakeService(thumb_error=http_error(403))
    assert yu.main(["thumbnail", "abc123", str(img)], service=svc) == 1
    assert "youtube.com/verify" in capsys.readouterr().err


class StatusService:
    """videos.list/update and captions for publish and subtitle tests."""

    def __init__(self, status):
        self.status, self.updated, self.calls = status, None, []

    def videos(self):
        svc = self

        class V:
            def list(self, part, id):
                item = {"id": id, "status": dict(svc.status),
                        "snippet": {"title": "Old", "description": "old", "tags": ["a"], "categoryId": "28",
                                    "defaultAudioLanguage": "en", "channelId": "UC1", "thumbnails": {}}}
                return type("E", (), {"execute": lambda s: {"items": [item]}})()

            def update(self, part, body):
                svc.updated = body
                return type("E", (), {"execute": lambda s: body})()
        return V()

    def captions(self):
        svc = self

        class C:
            def list(self, part, videoId):
                items = [{"id": "old", "snippet": {"name": "English", "trackKind": "standard"}},
                         {"id": "auto", "snippet": {"name": "", "trackKind": "asr"}}]
                return type("E", (), {"execute": lambda s: {"items": items}})()

            def delete(self, id):
                svc.calls.append(("delete", id))
                return type("E", (), {"execute": lambda s: {}})()

            def insert(self, part, body, media_body):
                svc.calls.append(("insert", body["snippet"]["videoId"]))
                return type("E", (), {"execute": lambda s: {"id": "new"}})()
        return C()


# what YouTube really returns: containsSyntheticMedia is never included
SCHEDULED = {"uploadStatus": "processed", "privacyStatus": "private", "publishAt": "2026-11-08T15:00:00Z",
             "selfDeclaredMadeForKids": False, "madeForKids": False,
             "license": "youtube", "embeddable": True, "publicStatsViewable": True}


def test_publish_now_keeps_ai_label_and_drops_schedule(capsys):
    svc = StatusService(SCHEDULED)
    assert yu.main(["publish", "vid1", "--ai", "yes"], service=svc) == 0
    st = svc.updated["status"]
    assert st["privacyStatus"] == "public" and "publishAt" not in st
    assert st["containsSyntheticMedia"] is True and st["selfDeclaredMadeForKids"] is False
    assert "uploadStatus" not in st and "madeForKids" not in st
    assert "PUBLIC now" in capsys.readouterr().out


def test_reschedule_stays_private():
    svc = StatusService(SCHEDULED)
    when = future(2)
    assert yu.main(["publish", "vid1", "--ai", "no", "--at", when], service=svc) == 0
    assert svc.updated["status"]["privacyStatus"] == "private" and svc.updated["status"]["publishAt"] == when
    assert svc.updated["status"]["containsSyntheticMedia"] is False


def test_publish_requires_ai_flag():
    with pytest.raises(SystemExit):
        yu.main(["publish", "vid1"], service=StatusService(SCHEDULED))


def test_reschedule_in_past_refused():
    assert yu.main(["publish", "vid1", "--ai", "yes", "--at", "2020-01-01T00:00:00Z"], service=StatusService(SCHEDULED)) == 2


def test_captions_replace_ours_but_keep_auto(tmp_path, capsys):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    svc = StatusService(SCHEDULED)
    assert yu.main(["captions", "vid1", str(srt)], service=svc) == 0
    assert svc.calls == [("delete", "old"), ("insert", "vid1")]


def test_old_token_without_new_scope_asks_for_auth(tmp_path, monkeypatch):
    tok = tmp_path / "token.json"
    tok.write_text('{"scopes": ["https://www.googleapis.com/auth/youtube.upload"]}')
    monkeypatch.setattr(yu, "TOKEN", tok)
    with pytest.raises(SystemExit, match="youtube_upload.py auth"):
        yu.get_credentials()


def test_update_replaces_text_keeps_language(ep, capsys):
    svc = StatusService(SCHEDULED)
    meta = write_meta(ep, title="What if Apophis doesn't miss? #shorts", thumbnail=None)
    assert yu.main(["update", "vid1", str(meta)], service=svc) == 0
    sn = svc.updated["snippet"]
    assert sn["title"] == "What if Apophis doesn't miss? #shorts"
    assert sn["description"].startswith("The real math.") and sn["tags"] == ["science"]
    assert sn["defaultAudioLanguage"] == "en" and "channelId" not in sn and "thumbnails" not in sn
    assert "doesn't miss" in capsys.readouterr().out


# ---------- schedule, daily cap, queue ----------

UTC = dt.timezone.utc


def log_rows(tmp_path, rows, slug="old"):
    d = tmp_path / "episodes" / slug
    d.mkdir(parents=True, exist_ok=True)
    with (d / "uploads.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=yu.LOG_FIELDS)
        w.writeheader()
        for i, (uploaded, privacy, publish_at) in enumerate(rows):
            w.writerow({"uploaded": uploaded, "video_id": f"id{i}", "url": "", "file": f"short{i}.mp4",
                        "title": f"Old {i}", "privacy": privacy, "publish_at": publish_at, "ai_disclosure": True})


def at(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def test_next_slot_keeps_4h_from_everything(tmp_path):
    log_rows(tmp_path, [("2026-10-27T14:00:00Z", "private", "2026-10-27T19:00:00Z"),
                        ("2026-10-27T14:00:00Z", "private", "2026-10-28T13:30:00Z"),
                        ("2026-10-27T12:00:00Z", "public", "")])
    rows = yu.read_logs(tmp_path / "episodes")
    # 15:00 is past+lead, 19:00 taken, 23:00 is free (4 h after 19:00)
    assert yu.next_slot(rows, at("2026-10-27T14:30:00Z")) == at("2026-10-27T23:00:00Z")
    # next day: 15:00 is 1.5 h after 13:30 -> skip; 19:00 free
    assert yu.next_slot(rows, at("2026-10-27T22:30:00Z")) == at("2026-10-28T19:00:00Z")


def test_old_local_times_are_read_as_local(tmp_path):
    log_rows(tmp_path, [("2026-10-27T01:46:42", "public", "")])
    r = yu.read_logs(tmp_path / "episodes")[0]
    assert r["_uploaded"] == dt.datetime(2026, 10, 27, 1, 46, 42).astimezone().astimezone(UTC)


def test_daily_cap(tmp_path):
    ups = [f"2026-10-27T0{h}:00:00Z" for h in range(1, 8)]  # 7 uploads, 01:00..07:00
    log_rows(tmp_path, [(u, "public", "") for u in ups])
    rows = yu.read_logs(tmp_path / "episodes")
    assert yu.cap_free_at(rows, at("2026-10-27T12:00:00Z"), cap=8) is None
    # 7 >= 6: two must age out, so the 02:00 one decides
    assert yu.cap_free_at(rows, at("2026-10-27T12:00:00Z")) == at("2026-10-28T02:05:00Z")


def test_slot_next_writes_back_and_logs(ep, tmp_path, capsys):
    meta = write_meta(ep, publish_at="2030-01-01T15:00:00Z")
    svc = FakeService()
    assert yu.main(["upload", str(ep / "video.mp4"), str(meta), "--slot", "next"], service=svc) == 0
    pub = svc.inserted["status"]["publishAt"]
    assert svc.inserted["status"]["privacyStatus"] == "private"
    assert at(pub).hour in yu.SLOT_HOURS and at(pub) > dt.datetime.now(UTC)
    assert f"publish_at: {pub}" in meta.read_text()
    row = list(csv.DictReader((ep / "uploads.csv").open()))[0]
    assert row["publish_at"] == pub and row["uploaded"].endswith("Z")


def test_fixed_time_too_close_refused(ep, tmp_path, capsys):
    soon = (dt.datetime.now(UTC) + dt.timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
    log_rows(tmp_path, [("2026-10-27T01:00:00Z", "private", (soon + dt.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"))])
    svc = FakeService()
    meta = write_meta(ep, publish_at=soon.strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert yu.main(["upload", str(ep / "video.mp4"), str(meta)], service=svc) == 1
    assert "within 4 h" in capsys.readouterr().err and svc.inserted is None


def test_over_cap_is_queued_not_uploaded(ep, tmp_path, capsys):
    now = dt.datetime.now(UTC)
    log_rows(tmp_path, [((now - dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"), "public", "") for h in range(1, 7)])
    svc = FakeService()
    assert yu.main(["upload", str(ep / "video.mp4"), str(write_meta(ep)), "--slot", "next"], service=svc) == 3
    assert svc.inserted is None
    q = yu.load_queue()
    assert len(q) == 1 and q[0]["slot"] == "next" and "6 uploads" in q[0]["why"]


def test_upload_limit_refusal_is_queued(ep, capsys):
    limit = HttpError(Resp(400), b'{"error": {"errors": [{"reason": "uploadLimitExceeded"}]}}')
    svc = FakeService(outcomes=[limit])
    assert yu.main(["upload", str(ep / "video.mp4"), str(write_meta(ep)), "--slot", "next"], service=svc) == 3
    assert "uploadLimitExceeded" in yu.load_queue()[0]["why"]
    assert not (ep / "uploads.csv").exists()


def test_same_video_not_uploaded_twice(ep, capsys):
    meta = write_meta(ep)
    assert yu.main(["upload", str(ep / "video.mp4"), str(meta)], service=FakeService()) == 0
    svc = FakeService()
    assert yu.main(["upload", str(ep / "video.mp4"), str(meta)], service=svc) == 1
    assert "already uploaded" in capsys.readouterr().err and svc.inserted is None


def test_queue_run_waits_then_uploads_with_fresh_slot(ep, tmp_path, capsys):
    meta = write_meta(ep, publish_at="2030-01-01T15:00:00Z")
    t0 = dt.datetime.now(UTC)
    yu.enqueue(ep / "video.mp4", meta, "fixed", t0 + dt.timedelta(hours=1), "test")
    clock = {"now": t0}
    slept = []

    def sleep(sec):
        slept.append(sec)
        clock["now"] += dt.timedelta(seconds=sec)
    svc = FakeService()
    assert yu.run_queue(lambda: svc, wait=True, now_fn=lambda: clock["now"], sleep=sleep) == 0
    assert slept and 3500 < slept[0] <= 3600
    assert svc.inserted["status"]["publishAt"] == "2030-01-01T15:00:00Z"  # fixed time still ahead: kept
    assert yu.load_queue() == []
    assert "UPLOADED video.mp4" in capsys.readouterr().out


def test_queue_gives_up_after_repeated_refusals(ep, capsys):
    limit = HttpError(Resp(400), b'uploadLimitExceeded')
    meta = write_meta(ep)
    yu.enqueue(ep / "video.mp4", meta, "next", dt.datetime.now(UTC), "test")
    clock = {"now": dt.datetime.now(UTC)}

    def sleep(sec):
        clock["now"] += dt.timedelta(seconds=sec)
    assert yu.run_queue(lambda: FakeService(outcomes=[limit]), wait=True,
                        now_fn=lambda: clock["now"], sleep=sleep) == 1
    assert "GAVE UP video.mp4" in capsys.readouterr().out and yu.load_queue() == []


def test_only_one_queue_runner_at_a_time():
    held = yu.runner_lock()
    assert held is not None and yu.runner_lock() is None
    assert yu.runner_pid() == os.getpid()
    held.close()
    assert yu.runner_pid() is None


def test_queue_start_launches_detached_and_caffeinated(capsys):
    seen = {}

    def popen(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return type("P", (), {"pid": 4242})()
    assert yu.start_runner(popen=popen) == 0
    assert seen["cmd"][:2] == ["caffeinate", "-i"] and seen["cmd"][-3:] == ["queue", "run", "--wait"]
    assert seen["start_new_session"] is True       # survives the Claude Code session ending
    assert "pid 4242" in capsys.readouterr().out


def test_queue_start_and_run_refuse_a_second_runner(ep, capsys):
    held = yu.runner_lock()
    yu.enqueue(ep / "video.mp4", write_meta(ep), "next", dt.datetime.now(UTC), "test")
    assert yu.start_runner(popen=lambda *a, **k: pytest.fail("must not start a second runner")) == 0
    svc = FakeService()
    assert yu.main(["queue", "run"], service=svc) == 0
    assert svc.inserted is None and len(yu.load_queue()) == 1
    assert "already running" in capsys.readouterr().out
    held.close()


class SyncService:
    def __init__(self, items):
        self.items = items

    def videos(self):
        items = self.items

        class V:
            def list(self, part, id):
                class E:
                    def execute(self_inner):
                        return {"items": [items[i] for i in id.split(",") if i in items]}
                return E()
        return V()


def test_sync_log_fixes_videos_made_public_early(tmp_path, capsys):
    log_rows(tmp_path, [("2026-10-26T22:51:00Z", "private", "2026-11-10T17:00:00Z"),
                        ("2026-10-27T13:28:00Z", "private", "2026-10-27T19:00:00Z")])
    svc = SyncService({
        "id0": {"id": "id0", "status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-10-27T00:00:38Z"}},
        "id1": {"id": "id1", "status": {"privacyStatus": "private", "publishAt": "2026-10-27T19:00:00.000Z"}, "snippet": {}},
    })
    assert yu.sync_log(svc, tmp_path / "episodes") == 1
    rows = yu.read_logs(tmp_path / "episodes")
    assert (rows[0]["privacy"], rows[0]["publish_at"]) == ("public", "2026-10-27T00:00:38Z")
    assert (rows[1]["privacy"], rows[1]["publish_at"]) == ("private", "2026-10-27T19:00:00Z")
    assert yu.sync_log(svc, tmp_path / "episodes") == 0


class BannerService:
    """channels.list/update and channelBanners.insert for the banner command."""

    def __init__(self):
        self.updated = None
        self.branding = {"channel": {"title": "Run The Numbers Math", "description": "What if...",
                                     "keywords": "science math"},
                         "image": {"bannerExternalUrl": "https://old"}}

    def channels(self):
        svc = self

        class C:
            def list(self, part, mine):
                item = {"id": "UC1", "brandingSettings": svc.branding}
                return type("E", (), {"execute": lambda s: {"items": [item]}})()

            def update(self, part, body):
                svc.updated = (part, body)
                return type("E", (), {"execute": lambda s: body})()
        return C()

    def channelBanners(self):
        class B:
            def insert(self, media_body):
                return type("E", (), {"execute": lambda s: {"url": "https://new-banner"}})()
        return B()


def test_banner_keeps_description_backs_up_and_checks_size(tmp_path, monkeypatch, capsys):
    from PIL import Image
    monkeypatch.setattr(yu, "ROOT", tmp_path)
    good, small = tmp_path / "b.png", tmp_path / "s.png"
    Image.new("RGB", (2560, 1440)).save(good)
    Image.new("RGB", (1600, 900)).save(small)

    svc = BannerService()
    assert yu.main(["banner", str(small)], service=svc) == 1
    assert svc.updated is None and "2048x1152" in capsys.readouterr().err

    assert yu.main(["banner", str(good)], service=svc) == 0
    part, body = svc.updated
    assert part == "brandingSettings" and body["id"] == "UC1"
    assert body["brandingSettings"]["image"]["bannerExternalUrl"] == "https://new-banner"
    assert body["brandingSettings"]["channel"]["description"] == "What if..."
    assert body["brandingSettings"]["channel"]["keywords"] == "science math"
    backups = list((tmp_path / ".tmp").glob("branding_backup_*.json"))
    assert len(backups) == 1 and "https://old" in backups[0].read_text()


# ---------- hold, --now, --replaces ----------

def test_hold_takes_video_off_schedule():
    svc = StatusService(SCHEDULED)
    assert yu.main(["publish", "vid1", "--ai", "yes", "--hold"], service=svc) == 0
    st = svc.updated["status"]
    assert st["privacyStatus"] == "private" and "publishAt" not in st and st["containsSyntheticMedia"] is True
    assert yu.main(["publish", "vid1", "--ai", "yes", "--hold", "--at", future()], service=svc) == 2


def replace_setup(tmp_path):
    d = tmp_path / "episodes" / "batch"
    d.mkdir(parents=True)
    (d / "description.md").write_text("Hook.\n\nSources: nasa.gov")
    (d / "short1.mp4").write_bytes(b"0" * 1000)
    (d / "upload.yaml").write_text("title: 'Same title #shorts'\ndescription_file: description.md\nai_disclosure: true\n")
    with (d / "uploads.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=yu.LOG_FIELDS)
        w.writeheader()
        w.writerow({"uploaded": "2026-10-30T17:39:11Z", "video_id": "OLD", "url": "", "file": "short1.mp4",
                    "title": "Same title #shorts", "privacy": "private", "publish_at": "", "ai_disclosure": True})
    return d


def test_replace_uploads_new_then_deletes_old(tmp_path, capsys):
    d = replace_setup(tmp_path)
    svc = FakeService()
    # without --replaces the same file and title counts as already uploaded
    assert yu.main(["upload", str(d / "short1.mp4"), str(d / "upload.yaml")], service=svc) == 1
    assert yu.main(["upload", str(d / "short1.mp4"), str(d / "upload.yaml"), "--replaces", "OLD"], service=svc) == 0
    assert svc.inserted and svc.deleted == ["OLD"]
    rows = {r["video_id"]: r for r in csv.DictReader((d / "uploads.csv").open())}
    assert rows["OLD"]["privacy"] == "deleted" and rows["abc123"]["file"] == "short1.mp4"
    # a deleted row no longer blocks, the new one does
    assert yu.already_uploaded(d / "short1.mp4", d / "upload.yaml") == "abc123"


def test_replace_waits_in_queue_and_deletes_later(tmp_path, capsys):
    d = replace_setup(tmp_path)
    now = dt.datetime.now(UTC)
    log_rows(tmp_path, [((now - dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"), "public", "") for h in range(1, 7)])
    svc = FakeService()
    assert yu.main(["upload", str(d / "short1.mp4"), str(d / "upload.yaml"), "--replaces", "OLD"], service=svc) == 3
    q = yu.load_queue()
    assert q[0]["replaces"] == "OLD" and svc.inserted is None
    q[0]["not_before"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    yu.save_queue(q)
    clock = {"now": now + dt.timedelta(hours=30)}
    assert yu.run_queue(lambda: svc, wait=False, now_fn=lambda: clock["now"]) == 0
    assert svc.deleted == ["OLD"] and yu.load_queue() == []


def test_now_skips_our_daily_cap(ep, tmp_path, capsys):
    now = dt.datetime.now(UTC)
    log_rows(tmp_path, [((now - dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"), "public", "") for h in range(1, 7)])
    svc = FakeService()
    assert yu.main(["upload", str(ep / "video.mp4"), str(write_meta(ep, privacy="public")), "--now"], service=svc) == 0
    assert svc.inserted["status"]["privacyStatus"] == "public" and yu.load_queue() == []
