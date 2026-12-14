#!/usr/bin/env python3
"""Connect to the YouTube channel and upload finished videos.

Usage:
  youtube_upload.py auth                          one-time sign-in, saves token.json
  youtube_upload.py whoami                        show which channel is connected
  youtube_upload.py upload <video.mp4> <upload.yaml> [--slot next] [--dry-run] [--now] [--replaces ID]
        --now skips our own daily cap (YouTube may still refuse; then it is queued as usual).
        --replaces ID swaps in a new version of an uploaded video: after the new upload succeeds
        (now or later from the queue), the old video ID is deleted from YouTube and its log row is
        marked "deleted". Hold the old one first (publish ID --hold) so it can't go live meanwhile.
        --slot next picks the next free publish slot (15:00, 19:00 or 23:00 UTC, at least 4 h from
        any other video going public, across every episodes/*/uploads.csv) and writes it back
        into the yaml. Uploads are capped at 6 per rolling 24 h (new-channel limit, 2026-10-27);
        an upload over the cap, or one YouTube refuses with uploadLimitExceeded, is queued.
  youtube_upload.py sync-log
        correct every uploads.csv from YouTube (videos made public early, moved schedules).
        In the log, publish_at is when the video went or goes public.
  youtube_upload.py queue list | queue run [--wait] | queue start
        upload what's queued once allowed. --wait keeps running until the queue is empty.
        Gives up on an item after 4 refusals. Only one runner at a time (lock file).
        start = run --wait detached from this terminal and from Claude Code (own session, under
        caffeinate -i so the Mac doesn't idle-sleep), logging to .tmp/upload_queue.log. Use this
        for anything that must upload overnight: a background job started by Claude Code dies
        when the session restarts (lost the Moon/Earth uploads on 2026-10-27).
  youtube_upload.py thumbnail <video_id> <image.jpg>   set or replace a video's thumbnail
  youtube_upload.py banner <image.png>
        set the channel banner (16:9, at least 2048x1152, max 6 MB). Saves the current branding
        settings to .tmp/branding_backup_<time>.json first and keeps the description and keywords.
        The profile picture has no API: change it in YouTube Studio > Customization > Branding.
  youtube_upload.py publish <video_id> --ai yes|no [--at 2026-11-08T15:00:00Z | --hold]
        make a video public now, or move its scheduled publish time (keeps it private until then).
        --hold takes it off the schedule: private with no publish time (undo with --at).
        --ai is required: YouTube never reports the AI-content label back, and an update that
        leaves it out clears it, so it is always sent again.
  youtube_upload.py captions <video_id> <file.srt>    add English subtitles (replaces ours if present)

upload.yaml (lives in episodes/<slug>/, paths are relative to it):
  title: "What If Earth Stopped Spinning? (The Real Math)"
  description_file: description.md
  tags: [science, physics, what if]
  category: 28              # 28 = Science & Technology
  privacy: private          # private (default) | unlisted | public
  publish_at: 2026-11-08T15:00:00Z   # optional; needs privacy: private
  ai_disclosure: false      # REQUIRED: true if any realistic AI footage
  thumbnail: thumb.png      # optional, jpg/png, max 2 MB

Each upload is logged to uploads.csv next to upload.yaml (times in UTC).
Exit codes: 0 ok, 1 upload or metadata problem, 2 usage or setup problem, 3 queued for later.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CLIENT_SECRETS = ROOT / "credentials.json"
TOKEN = ROOT / "token.json"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",  # publish/schedule changes and subtitles
]
STATUS_WRITABLE = ("privacyStatus", "publishAt", "selfDeclaredMadeForKids", "containsSyntheticMedia",
                   "embeddable", "license", "publicStatsViewable")
CAPTION_NAME = "English"
PRIVACY = {"private", "unlisted", "public"}
THUMB_MAX = 2 * 1024 * 1024
RETRY_STATUS = {500, 502, 503, 504}
EPISODES = ROOT / "episodes"
QUEUE = ROOT / ".tmp" / "upload_queue.json"
QUEUE_LOG = ROOT / ".tmp" / "upload_queue.log"
QUEUE_LOCK = ROOT / ".tmp" / "upload_queue.lock"
SLOT_HOURS = (15, 19, 23)          # UTC: 11:00, 15:00, 19:00 US Eastern
MIN_GAP = dt.timedelta(hours=4)    # between any two videos going public
MIN_LEAD = dt.timedelta(hours=1)   # a new slot is at least this far ahead
DAILY_CAP = 6                      # uploads per rolling 24 h
LIMIT_RETRY = dt.timedelta(hours=6)
MAX_REFUSALS = 4
LOG_FIELDS = ["uploaded", "video_id", "url", "file", "title", "privacy", "publish_at", "ai_disclosure"]

SETUP_HELP = """\
credentials.json not found in the workspace root. One-time setup, about 10 minutes:
  1. console.cloud.google.com -> create a project (any name, e.g. "channel-uploader")
  2. APIs & Services -> Library -> "YouTube Data API v3" -> Enable
  3. OAuth consent screen (Google Auth Platform): External; app name anything;
     Audience -> add the Google account that owns the channel as a test user
  4. Clients -> Create client -> Desktop app -> download the JSON
  5. Save it as credentials.json in the workspace root (it is gitignored), then run:
     .venv/bin/python tools/youtube_upload.py auth
     and pick the channel's account (choose the Brand Account if the channel uses one).
While the app is in 'Testing', Google expires the sign-in after 7 days; just rerun auth."""


class MetaError(Exception):
    pass


# ---------- metadata ----------

def load_meta(path: Path, publish_at: dt.datetime | None = None) -> dict:
    """publish_at, when given, replaces the yaml's time (and makes the video private until then)."""
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except FileNotFoundError:
        raise MetaError(f"{path}: file not found")
    if publish_at is not None:
        raw["publish_at"] = publish_at
        raw["privacy"] = "private"
    base = path.parent
    problems = []

    title = str(raw.get("title", "")).strip()
    if not title:
        problems.append("title: missing")
    elif len(title) > 100:
        problems.append(f"title: {len(title)} characters, YouTube allows 100")

    description = ""
    if raw.get("description_file"):
        f = base / raw["description_file"]
        if not f.exists():
            problems.append(f"description_file: {f} not found")
        else:
            description = f.read_text().strip()
    elif raw.get("description"):
        description = str(raw["description"]).strip()
    if len(description.encode()) > 5000:
        problems.append(f"description: {len(description.encode())} bytes, YouTube allows 5000")
    if "{{" in description:
        problems.append("description: still contains {{placeholders}}; use the rendered copy")

    for field, text in (("title", title), ("description", description)):
        if "<" in text or ">" in text:
            problems.append(f"{field}: YouTube rejects < and > characters")

    tags = [str(t).strip() for t in raw.get("tags") or [] if str(t).strip()]
    if sum(len(t) + 2 for t in tags) > 500:
        problems.append("tags: over YouTube's 500-character total")

    privacy = str(raw.get("privacy", "private")).lower()
    if privacy not in PRIVACY:
        problems.append(f"privacy: '{privacy}' is not one of {sorted(PRIVACY)}")

    publish_at = raw.get("publish_at")
    if publish_at is not None:
        if isinstance(publish_at, str):
            try:
                publish_at = dt.datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
            except ValueError:
                problems.append(f"publish_at: '{publish_at}' is not an ISO date-time")
                publish_at = None
        if isinstance(publish_at, dt.datetime):
            if publish_at.tzinfo is None:
                problems.append("publish_at: add a timezone, e.g. 2026-11-08T15:00:00Z")
            elif publish_at <= dt.datetime.now(dt.timezone.utc):
                problems.append("publish_at: is in the past (YouTube would publish immediately)")
            if privacy != "private":
                problems.append("publish_at: needs privacy: private (YouTube flips it public at that time)")

    ai = raw.get("ai_disclosure")
    if not isinstance(ai, bool):
        problems.append("ai_disclosure: required, true or false (true if any realistic AI-generated footage)")

    thumb = None
    if raw.get("thumbnail"):
        thumb = base / raw["thumbnail"]
        if not thumb.exists():
            problems.append(f"thumbnail: {thumb} not found")
        elif thumb.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            problems.append("thumbnail: must be .jpg or .png")
        elif thumb.stat().st_size > THUMB_MAX:
            problems.append(f"thumbnail: {thumb.stat().st_size // 1024} KB, YouTube allows 2048 KB")

    if problems:
        raise MetaError("\n".join(f"{path.name}: {p}" for p in problems))

    status = {
        "privacyStatus": privacy,
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": ai,
    }
    if isinstance(publish_at, dt.datetime):
        status["publishAt"] = publish_at.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": str(raw.get("category", 28)),
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en-US",
        },
        "status": status,
    }
    return {"body": body, "thumbnail": thumb, "log": base / "uploads.csv"}


# ---------- auth ----------

def get_credentials(interactive: bool = False):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = None
    if TOKEN.exists():
        granted = set(json.loads(TOKEN.read_text()).get("scopes") or [])
        if set(SCOPES) <= granted:
            creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
        elif not interactive:
            raise SystemExit("The saved sign-in doesn't allow publishing changes and subtitles yet. "
                             "Run once: .venv/bin/python tools/youtube_upload.py auth")
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN.write_text(creds.to_json())
            return creds
        except RefreshError:
            if not interactive:
                raise SystemExit(
                    "Sign-in expired. Google expires it after 7 days while the app is in "
                    "'Testing'. Run: .venv/bin/python tools/youtube_upload.py auth"
                )
    if not interactive:
        raise SystemExit("Not signed in yet. Run: .venv/bin/python tools/youtube_upload.py auth")
    if not CLIENT_SECRETS.exists():
        raise SystemExit(SETUP_HELP)
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    TOKEN.write_text(creds.to_json())
    TOKEN.chmod(0o600)
    return creds


def build_service(interactive: bool = False):
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=get_credentials(interactive), cache_discovery=False)


def channel_info(service) -> dict:
    resp = service.channels().list(part="snippet,statistics", mine=True).execute()
    items = resp.get("items") or []
    if not items:
        raise SystemExit("Signed in, but this Google account has no YouTube channel. Create one first.")
    ch = items[0]
    return {
        "id": ch["id"],
        "title": ch["snippet"]["title"],
        "handle": ch["snippet"].get("customUrl", ""),
        "subscribers": ch.get("statistics", {}).get("subscriberCount", "?"),
    }


# ---------- upload ----------

def _resumable(request, sleep=time.sleep, say=print):
    """Drive a resumable upload, retrying server errors with backoff."""
    from googleapiclient.errors import HttpError

    response, tries = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                say(f"  uploaded {int(status.progress() * 100)}%")
        except HttpError as e:
            if e.resp.status not in RETRY_STATUS or tries >= 5:
                raise
            tries += 1
            wait = 2 ** tries
            say(f"  server error {e.resp.status}, retrying in {wait}s")
            sleep(wait)
    return response


def upload(service, video: Path, meta: dict, say=print, sleep=time.sleep) -> dict:
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True)
    req = service.videos().insert(part="snippet,status", body=meta["body"], media_body=media)
    resp = _resumable(req, sleep=sleep, say=say)
    vid = resp["id"]
    say(f"  video id {vid}")

    if meta["thumbnail"]:
        from googleapiclient.errors import HttpError

        try:
            service.thumbnails().set(
                videoId=vid, media_body=MediaFileUpload(str(meta["thumbnail"]))
            ).execute()
            say("  thumbnail set")
        except HttpError as e:
            if e.resp.status == 403:
                say("  thumbnail NOT set: custom thumbnails need a phone-verified channel "
                    "(youtube.com/verify). The video itself uploaded fine.")
            else:
                raise
    return resp


def log_upload(log: Path, video: Path, resp: dict, body: dict):
    new = not log.exists()
    with log.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow({
            "uploaded": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "video_id": resp["id"],
            "url": f"https://youtu.be/{resp['id']}",
            "file": video.name,
            "title": body["snippet"]["title"],
            "privacy": body["status"]["privacyStatus"],
            "publish_at": body["status"].get("publishAt", ""),
            "ai_disclosure": body["status"]["containsSyntheticMedia"],
        })


# ---------- schedule, daily cap, queue ----------

def _when(text: str) -> dt.datetime | None:
    """uploads.csv time: '...Z' is UTC; older rows without a zone were written in local time."""
    if not text:
        return None
    t = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return (t if t.tzinfo else t.astimezone()).astimezone(dt.timezone.utc)


def read_logs(episodes: Path | None = None) -> list[dict]:
    rows = []
    for log in sorted((episodes or EPISODES).glob("*/uploads.csv")):
        with log.open(newline="") as f:
            for r in csv.DictReader(f):
                r["_uploaded"] = _when(r.get("uploaded", ""))
                r["_publish"] = _when(r.get("publish_at", ""))
                r["_log"] = log
                rows.append(r)
    return rows


def go_live_times(rows: list[dict]) -> list[dt.datetime]:
    """When each logged video goes (or went) public."""
    out = []
    for r in rows:
        if r["_publish"]:
            out.append(r["_publish"])
        elif r.get("privacy") == "public" and r["_uploaded"]:
            out.append(r["_uploaded"])
    return out


def clashes(t: dt.datetime, rows: list[dict]) -> list[dict]:
    return [r for r in rows if (r["_publish"] or (r["_uploaded"] if r.get("privacy") == "public" else None))
            and abs((r["_publish"] or r["_uploaded"]) - t) < MIN_GAP]


def next_slot(rows: list[dict], now: dt.datetime, taken: tuple = ()) -> dt.datetime:
    """First 15/19/23:00 UTC slot at least MIN_LEAD ahead and MIN_GAP from every other go-live."""
    busy = go_live_times(rows) + list(taken)
    day = now.date()
    for _ in range(90):
        for h in SLOT_HOURS:
            t = dt.datetime(day.year, day.month, day.day, h, tzinfo=dt.timezone.utc)
            if t >= now + MIN_LEAD and all(abs(t - b) >= MIN_GAP for b in busy):
                return t
        day += dt.timedelta(days=1)
    raise RuntimeError("no free slot in the next 90 days")


def cap_free_at(rows: list[dict], now: dt.datetime, cap: int = DAILY_CAP) -> dt.datetime | None:
    """None if another upload fits under the cap now, else when the next one will."""
    recent = sorted(r["_uploaded"] for r in rows if r["_uploaded"] and now - r["_uploaded"] < dt.timedelta(hours=24))
    if len(recent) < cap:
        return None
    return recent[len(recent) - cap] + dt.timedelta(hours=24, minutes=5)


def already_uploaded(video: Path, meta_path: Path, replaces: str | None = None) -> str | None:
    """ID of a live upload of this file with this title. The video being replaced and deleted ones don't count."""
    log = meta_path.parent / "uploads.csv"
    if not log.exists():
        return None
    title = str((yaml.safe_load(meta_path.read_text()) or {}).get("title", "")).strip()
    with log.open(newline="") as f:
        for r in csv.DictReader(f):
            if r["video_id"] == replaces or r["privacy"] == "deleted":
                continue
            if r["file"] == video.name and r["title"] == title:
                return r["video_id"]
    return None


def delete_old(service, video_id: str, say=print) -> bool:
    """Delete a replaced video from YouTube and mark its log row. A failure is reported, not raised:
    the new upload already worked, and the old one is held private."""
    try:
        service.videos().delete(id=video_id).execute()
    except Exception as e:  # noqa: BLE001
        say(f"  WARNING: could not delete old video {video_id}: {e}. It is still private; delete it in Studio.")
        return False
    update_log_row(video_id, "deleted", "")
    say(f"  deleted old version {video_id}")
    return True


def write_publish_at(meta_path: Path, t: dt.datetime):
    """Record the chosen slot in the yaml so it matches what YouTube has."""
    text = meta_path.read_text()
    stamp = t.strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = text.splitlines()
    for key, val in (("publish_at", stamp), ("privacy", "private")):
        for i, ln in enumerate(lines):
            if ln.startswith(f"{key}:"):
                comment = ln[ln.index("#"):] if "#" in ln else ""
                lines[i] = f"{key}: {val}" + (f"  {comment}" if comment else "")
                break
        else:
            lines.append(f"{key}: {val}")
    meta_path.write_text("\n".join(lines) + "\n")


def update_log_row(video_id: str, privacy: str, publish_at: str, episodes: Path | None = None) -> bool:
    """Set privacy and publish_at of one logged video. Returns True if a row changed."""
    for log in (episodes or EPISODES).glob("*/uploads.csv"):
        with log.open(newline="") as f:
            rows = list(csv.DictReader(f))
        hit = [r for r in rows if r["video_id"] == video_id]
        if not hit:
            continue
        r = hit[0]
        if (r["privacy"], r["publish_at"]) == (privacy, publish_at):
            return False
        r["privacy"], r["publish_at"] = privacy, publish_at
        with log.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
            w.writeheader()
            w.writerows(rows)
        return True
    return False


def sync_log(service, episodes: Path | None = None, say=print) -> int:
    """Make every uploads.csv match YouTube. Returns the number of rows changed."""
    rows = read_logs(episodes)
    ids = [r["video_id"] for r in rows if r.get("video_id")]
    status = {}
    for i in range(0, len(ids), 50):
        resp = service.videos().list(part="status,snippet", id=",".join(ids[i:i + 50])).execute()
        status.update({it["id"]: it for it in resp.get("items") or []})
    changed = 0
    for r in rows:
        it = status.get(r["video_id"])
        if not it:
            say(f"  {r['video_id']}: not found on the channel (deleted?); log left as is")
            continue
        st = it["status"]
        privacy = st["privacyStatus"]
        if privacy == "public":
            pub = it["snippet"].get("publishedAt", "")
            pub = pub.replace(".000Z", "Z") if pub else r["publish_at"]
        else:
            pub = st.get("publishAt", "").replace(".000Z", "Z")
        if update_log_row(r["video_id"], privacy, pub, episodes):
            changed += 1
            say(f"  {r['video_id']}: log was {r['privacy']} {r['publish_at'] or '-'}, now {privacy} {pub or '-'}")
    return changed


def is_upload_limit(err) -> bool:
    return b"uploadLimitExceeded" in (getattr(err, "content", b"") or b"") or "uploadLimitExceeded" in str(err)


def load_queue(path: Path | None = None) -> list[dict]:
    path = path or QUEUE
    return json.loads(path.read_text()) if path.exists() else []


def save_queue(items: list[dict], path: Path | None = None):
    path = path or QUEUE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=1))


def enqueue(video: Path, meta_path: Path, slot: str, not_before: dt.datetime, why: str, say=print,
            replaces: str | None = None):
    items = [i for i in load_queue() if not (i["video"] == str(video.resolve()) and i["meta"] == str(meta_path.resolve()))]
    items.append({"video": str(video.resolve()), "meta": str(meta_path.resolve()), "slot": slot,
                  "not_before": not_before.strftime("%Y-%m-%dT%H:%M:%SZ"), "refusals": 0, "why": why})
    if replaces:
        items[-1]["replaces"] = replaces
    save_queue(items)
    say(f"QUEUED {video.name}: {why}. Will try after {items[-1]['not_before']}. "
        f"Run: .venv/bin/python tools/youtube_upload.py queue run --wait")


def attempt(service, video: Path, meta_path: Path, slot: str, now: dt.datetime, say=print,
            replaces: str | None = None, force: bool = False) -> dict:
    """One upload under the schedule rules. Returns {"ok": resp} | {"later": time, "why": ...}.
    force skips our daily cap; replaces deletes that old video once the new one is up."""
    rows = read_logs()
    blocked = None if force else cap_free_at(rows, now)
    if blocked:
        return {"later": blocked, "why": f"{DAILY_CAP} uploads in the last 24 h"}
    when = None
    if slot == "next":
        when = next_slot(rows, now)
    else:
        fixed = (yaml.safe_load(meta_path.read_text()) or {}).get("publish_at")
        fixed = _when(fixed.isoformat() if isinstance(fixed, dt.datetime) else str(fixed)) if fixed else None
        if fixed and fixed < now + MIN_LEAD:
            when = next_slot(rows, now)
            say(f"  its slot {fixed:%Y-%m-%d %H:%M}Z has passed; moved to {when:%Y-%m-%d %H:%M}Z")
    meta = load_meta(meta_path, when)
    pub = meta["body"]["status"].get("publishAt")
    if pub:
        near = [r for r in clashes(_when(pub), rows) if r["video_id"]]
        if near:
            raise MetaError(f"{meta_path.name}: publish_at {pub} is within 4 h of \"{near[0]['title']}\" "
                            f"({near[0]['publish_at'] or near[0]['uploaded']}). Use --slot next.")
    from googleapiclient.errors import HttpError

    try:
        resp = upload(service, video, meta, say=say)
    except HttpError as e:
        if is_upload_limit(e):
            return {"later": now + LIMIT_RETRY, "why": "YouTube refused: uploadLimitExceeded", "refused": True}
        raise
    log_upload(meta["log"], video, resp, meta["body"])
    if when:
        write_publish_at(meta_path, when)
    if replaces:
        delete_old(service, replaces, say=say)
    return {"ok": resp, "publish_at": pub}


def runner_lock(path: Path | None = None):
    """Hold the queue-runner lock. Returns the open file (keep it) or None if another runner has it."""
    path = path or QUEUE_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    f = path.open("a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


def runner_pid(path: Path | None = None) -> int | None:
    """PID of the runner holding the lock, or None if no runner is running."""
    path = path or QUEUE_LOCK
    if not path.exists():
        return None
    f = runner_lock(path)
    if f:                      # we got it, so nobody else holds it
        f.close()
        return None
    try:
        return int(path.read_text().strip() or 0) or None
    except ValueError:
        return None


def start_runner(popen=subprocess.Popen, say=print) -> int:
    """Start `queue run --wait` detached (own session, caffeinate -i), unless one is running."""
    pid = runner_pid()
    if pid:
        say(f"Queue runner already running (pid {pid}); log: {QUEUE_LOG}")
        return 0
    QUEUE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with QUEUE_LOG.open("a") as log:
        proc = popen(["caffeinate", "-i", sys.executable, "-u", str(Path(__file__).resolve()), "queue", "run", "--wait"],
                     cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                     start_new_session=True)
    say(f"Queue runner started (pid {proc.pid}), detached; log: {QUEUE_LOG}")
    return 0


def run_queue(service_fn, wait: bool, now_fn=lambda: dt.datetime.now(dt.timezone.utc),
              sleep=time.sleep, say=print) -> int:
    code = 0
    while True:
        items = load_queue()
        if not items:
            say("Queue empty.")
            return code
        now = now_fn()
        due = [i for i in items if _when(i["not_before"]) <= now]
        for item in due:
            video, meta_path = Path(item["video"]), Path(item["meta"])
            done = already_uploaded(video, meta_path, item.get("replaces"))
            if done:
                say(f"{video.name}: already uploaded as https://youtu.be/{done}; dropped from queue")
                items.remove(item)
                continue
            try:
                r = attempt(service_fn(), video, meta_path, item["slot"], now, say=say, replaces=item.get("replaces"))
            except MetaError as e:
                say(f"{video.name}: {e}; dropped from queue")
                items.remove(item)
                code = 1
                continue
            if "ok" in r:
                say(f"UPLOADED {video.name}: https://youtu.be/{r['ok']['id']}"
                    + (f", goes public {r['publish_at']}" if r.get("publish_at") else ""))
                items.remove(item)
                continue
            item["refusals"] += 1 if r.get("refused") else 0
            if item["refusals"] >= MAX_REFUSALS:
                say(f"GAVE UP {video.name}: YouTube refused {item['refusals']} times. Check Studio for a limit notice.")
                items.remove(item)
                code = 1
                continue
            item["not_before"] = r["later"].strftime("%Y-%m-%dT%H:%M:%SZ")
            say(f"{video.name}: {r['why']}; next try after {item['not_before']}")
            # one upload per pass, so the cap and slots are recomputed with fresh logs
        save_queue(items)
        if not items:
            say("Queue empty.")
            return code
        if not wait:
            for i in items:
                say(f"  waiting: {Path(i['video']).name} after {i['not_before']} ({i['why']})")
            return code
        nxt = min(_when(i["not_before"]) for i in items)
        sleep(max((nxt - now_fn()).total_seconds(), 1))


def set_thumbnail(service, video_id: str, image: Path) -> int:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    if not image.exists() or image.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        print(f"{image}: need an existing .jpg or .png", file=sys.stderr)
        return 2
    if image.stat().st_size > THUMB_MAX:
        print(f"{image}: over 2 MB", file=sys.stderr)
        return 1
    try:
        service.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image))).execute()
    except HttpError as e:
        if e.resp.status == 403:
            print("Thumbnail NOT set: this channel can't use custom thumbnails yet. Switch to the channel "
                  "in YouTube, open youtube.com/verify and finish the phone check, then rerun.", file=sys.stderr)
            return 1
        raise
    print(f"Thumbnail set on https://youtu.be/{video_id}")
    return 0


BANNER_MAX = 6 * 1024 * 1024
BANNER_MIN = (2048, 1152)


def set_banner(service, image: Path, backup_dir: Path | None = None, say=print) -> int:
    """Upload a channel banner and make it the channel's banner.

    channels.update wipes any brandingSettings field it isn't sent, so the current settings are read
    first, saved as a backup, and sent back with only the banner URL changed.
    """
    from googleapiclient.http import MediaFileUpload
    from PIL import Image

    if not image.exists() or image.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        print(f"{image}: need an existing .jpg or .png", file=sys.stderr)
        return 2
    if image.stat().st_size > BANNER_MAX:
        print(f"{image}: over 6 MB", file=sys.stderr)
        return 1
    with Image.open(image) as im:
        w, h = im.size
    if w < BANNER_MIN[0] or h < BANNER_MIN[1] or abs(w / h - 16 / 9) > 0.01:
        print(f"{image}: {w}x{h}; YouTube wants 16:9, at least 2048x1152 (2560x1440 is best)", file=sys.stderr)
        return 1

    items = service.channels().list(part="brandingSettings", mine=True).execute().get("items") or []
    if not items:
        raise SystemExit("Signed in, but this Google account has no YouTube channel.")
    cid, bs = items[0]["id"], items[0].get("brandingSettings", {})
    backup_dir = backup_dir or ROOT / ".tmp"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"branding_backup_{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}.json"
    backup.write_text(json.dumps(items[0], indent=2))

    url = service.channelBanners().insert(media_body=MediaFileUpload(str(image))).execute()["url"]
    new = {"channel": bs.get("channel", {}), "image": {**bs.get("image", {}), "bannerExternalUrl": url}}
    service.channels().update(part="brandingSettings", body={"id": cid, "brandingSettings": new}).execute()
    say(f"Banner set on channel {cid}. Previous settings saved to {backup}. "
        "YouTube can take a few minutes to show it everywhere.")
    return 0


def _parse_time(text: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("add a timezone, e.g. 2026-11-08T15:00:00Z")
    if t <= dt.datetime.now(dt.timezone.utc):
        raise ValueError("that time is in the past")
    return t.astimezone(dt.timezone.utc)


def set_publish(service, video_id: str, ai: bool, at: dt.datetime | None = None, hold: bool = False) -> dict:
    """Public now (at=None), private with a new scheduled time, or held (private, no time). Keeps the
    other status fields: videos.update clears any status field that isn't sent back."""
    items = service.videos().list(part="status", id=video_id).execute().get("items") or []
    if not items:
        raise SystemExit(f"{video_id}: no such video on this channel")
    status = {k: v for k, v in items[0]["status"].items() if k in STATUS_WRITABLE}
    status["containsSyntheticMedia"] = ai
    if hold:
        status["privacyStatus"] = "private"
        status.pop("publishAt", None)
    elif at is None:
        status["privacyStatus"] = "public"
        status.pop("publishAt", None)
    else:
        status["privacyStatus"] = "private"
        status["publishAt"] = at.strftime("%Y-%m-%dT%H:%M:%SZ")
    resp = service.videos().update(part="status", body={"id": video_id, "status": status}).execute()
    return resp["status"]


SNIPPET_WRITABLE = ("title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")


def set_metadata(service, video_id: str, meta: dict) -> dict:
    """Replace title, description, tags and category on a live video. Other snippet fields
    are sent back unchanged, because videos.update clears any field it doesn't receive."""
    items = service.videos().list(part="snippet", id=video_id).execute().get("items") or []
    if not items:
        raise SystemExit(f"{video_id}: no such video on this channel")
    snippet = {k: v for k, v in items[0]["snippet"].items() if k in SNIPPET_WRITABLE}
    new = meta["body"]["snippet"]
    for k in ("title", "description", "tags", "categoryId"):
        if k in new:
            snippet[k] = new[k]
    resp = service.videos().update(part="snippet", body={"id": video_id, "snippet": snippet}).execute()
    return resp["snippet"]


def set_captions(service, video_id: str, srt: Path) -> str:
    from googleapiclient.http import MediaFileUpload

    if not srt.exists() or srt.suffix.lower() != ".srt":
        raise SystemExit(f"{srt}: need an existing .srt file")
    old = service.captions().list(part="snippet", videoId=video_id).execute().get("items") or []
    for c in old:
        if c["snippet"].get("name") == CAPTION_NAME and c["snippet"].get("trackKind") != "asr":
            service.captions().delete(id=c["id"]).execute()
    body = {"snippet": {"videoId": video_id, "language": "en", "name": CAPTION_NAME, "isDraft": False}}
    resp = service.captions().insert(part="snippet", body=body,
                                     media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream")).execute()
    return resp["id"]


def main(argv=None, service=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth")
    sub.add_parser("whoami")
    up = sub.add_parser("upload")
    up.add_argument("video", type=Path)
    up.add_argument("meta", type=Path)
    up.add_argument("--dry-run", action="store_true", help="check metadata only, upload nothing")
    up.add_argument("--slot", choices=["next"], help="pick the next free publish slot (overrides publish_at)")
    up.add_argument("--now", action="store_true", help="skip our daily cap (YouTube may still refuse)")
    up.add_argument("--replaces", metavar="VIDEO_ID", help="delete this old version once the new upload works")
    sub.add_parser("sync-log", help="correct uploads.csv files from YouTube")
    qu = sub.add_parser("queue", help="list or run queued uploads")
    qu.add_argument("action", choices=["list", "run", "start"])
    qu.add_argument("--wait", action="store_true", help="keep running until the queue is empty")
    th = sub.add_parser("thumbnail")
    th.add_argument("video_id")
    th.add_argument("image", type=Path)
    bn = sub.add_parser("banner", help="set the channel banner (2560x1440 png/jpg)")
    bn.add_argument("image", type=Path)
    pb = sub.add_parser("publish")
    pb.add_argument("video_id")
    pb.add_argument("--at", help="ISO time with timezone; omit to publish now")
    pb.add_argument("--hold", action="store_true", help="take it off the schedule: private, no publish time")
    pb.add_argument("--ai", choices=["yes", "no"], required=True,
                    help="AI-content label (same as ai_disclosure in upload.yaml)")
    ud = sub.add_parser("update", help="fix title/description/tags of a live video from its upload yaml")
    ud.add_argument("video_id")
    ud.add_argument("meta", type=Path)
    cp = sub.add_parser("captions")
    cp.add_argument("video_id")
    cp.add_argument("srt", type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "publish":
        try:
            at = _parse_time(args.at) if args.at else None
        except ValueError as e:
            print(f"--at: {e}", file=sys.stderr)
            return 2
        if args.hold and at:
            print("--hold and --at don't go together", file=sys.stderr)
            return 2
        st = set_publish(service or build_service(), args.video_id, args.ai == "yes", at, hold=args.hold)
        if args.hold:
            update_log_row(args.video_id, "private", "")
            print(f"https://youtu.be/{args.video_id}: held (private, not scheduled)")
            return 0
        update_log_row(args.video_id, "public" if at is None else "private",
                       dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if at is None
                       else at.strftime("%Y-%m-%dT%H:%M:%SZ"))
        print(f"https://youtu.be/{args.video_id}: " + ("PUBLIC now" if at is None else f"private, goes public {st.get('publishAt')}"))
        return 0

    if args.cmd == "update":
        try:
            meta = load_meta(args.meta)
        except MetaError as e:
            print(e, file=sys.stderr)
            return 1
        sn = set_metadata(service or build_service(), args.video_id, meta)
        print(f"https://youtu.be/{args.video_id}: title now \"{sn['title']}\"")
        return 0

    if args.cmd == "captions":
        cid = set_captions(service or build_service(), args.video_id, args.srt)
        print(f"Subtitles added to https://youtu.be/{args.video_id} (caption id {cid})")
        return 0

    if args.cmd == "thumbnail":
        return set_thumbnail(service or build_service(), args.video_id, args.image)

    if args.cmd == "banner":
        return set_banner(service or build_service(), args.image)

    if args.cmd == "sync-log":
        n = sync_log(service or build_service())
        print(f"{n} log row(s) corrected")
        return 0

    if args.cmd == "queue":
        if args.action == "list":
            items = load_queue()
            for i in items:
                print(f"{Path(i['video']).name}  ({Path(i['meta']).name})  after {i['not_before']}  "
                      f"slot {i['slot']}  refusals {i['refusals']}  {i['why']}"
                      + (f"  replaces {i['replaces']}" if i.get("replaces") else ""))
            pid = runner_pid()
            print(f"{len(items)} queued; runner " + (f"running (pid {pid})" if pid else "NOT running"))
            return 0
        if args.action == "start":
            return start_runner()
        lock = runner_lock()
        if lock is None:
            print(f"Another queue runner is already running (pid {runner_pid()}); not starting a second.")
            return 0

        def say(msg):
            print(f"[{dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M:%S}Z] {msg}", flush=True)
        cache = {}
        try:
            return run_queue(lambda: cache.get("s") or cache.setdefault("s", service or build_service()),
                             args.wait, say=say)
        finally:
            lock.close()

    if args.cmd in ("auth", "whoami"):
        service = service or build_service(interactive=args.cmd == "auth")
        ch = channel_info(service)
        print(f"Connected: {ch['title']} {ch['handle']} ({ch['subscribers']} subscribers), id {ch['id']}")
        return 0

    if not args.video.exists():
        print(f"{args.video}: video file not found", file=sys.stderr)
        return 2
    now = dt.datetime.now(dt.timezone.utc)
    rows = read_logs()
    slot = next_slot(rows, now) if args.slot == "next" else None
    try:
        meta = load_meta(args.meta, slot)
    except MetaError as e:
        print(e, file=sys.stderr)
        return 1

    s = meta["body"]["status"]
    print(f"{args.video.name}: \"{meta['body']['snippet']['title']}\"")
    print(f"  privacy {s['privacyStatus']}" + (f", goes public {s['publishAt']}" if "publishAt" in s else "")
          + f", AI disclosure {'ON' if s['containsSyntheticMedia'] else 'off'}, made for kids: no")
    if "publishAt" in s:
        near = [r for r in clashes(_when(s["publishAt"]), rows) if r["video_id"]]
        if near:
            print(f"{args.meta.name}: publish_at {s['publishAt']} is within 4 h of \"{near[0]['title']}\" "
                  f"({near[0]['publish_at'] or near[0]['uploaded']}). Use --slot next.", file=sys.stderr)
            return 1
    blocked = None if args.now else cap_free_at(rows, now)
    if args.dry_run:
        print("Dry run: metadata OK, nothing uploaded."
              + (f" Over the daily cap: it would be queued until {blocked:%Y-%m-%d %H:%M}Z." if blocked else ""))
        return 0
    done = already_uploaded(args.video, args.meta, args.replaces)
    if done:
        print(f"{args.video.name} with this title is already uploaded: https://youtu.be/{done}", file=sys.stderr)
        return 1
    slot_mode = "next" if args.slot else "fixed"
    if blocked:
        enqueue(args.video, args.meta, slot_mode, blocked, f"{DAILY_CAP} uploads in the last 24 h", replaces=args.replaces)
        return 3
    try:
        r = attempt(service or build_service(), args.video, args.meta, slot_mode, now,
                    replaces=args.replaces, force=args.now)
    except MetaError as e:
        print(e, file=sys.stderr)
        return 1
    if "later" in r:
        enqueue(args.video, args.meta, slot_mode, r["later"], r["why"], replaces=args.replaces)
        return 3
    print(f"Done: https://youtu.be/{r['ok']['id']}  (logged in {meta['log']})"
          + (f", goes public {r['publish_at']}" if r.get("publish_at") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
