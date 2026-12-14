#!/usr/bin/env python3
"""Epidemic Sound voiceovers (and music search) through Epidemic's MCP server.

Needs EPIDEMIC_SOUND_MCP_API_KEY in .env (Epidemic -> Account -> API Keys;
save it with tools/set_secret.py). Keys last one year.

Usage:
  epidemic_voice.py tools                       list the server's tools and their inputs
  epidemic_voice.py voices [--filter American]  list stock voices with their ids
  epidemic_voice.py say --voice ID part1.txt [part2.txt ...] [--out DIR]
        one audio file per text file, named after it; skips files already made
  epidemic_voice.py music "dark ambient space" [--min 120]   search music (ids, length, tags, preview)
  epidemic_voice.py music-get ID --out FILE.mp3           download a track (needs the channel allowlisted)
  epidemic_voice.py sfx "deep whoosh"                       search sound effects
  epidemic_voice.py sfx-get ID --out tools/sfx/NAME.mp3     download one (no credits; add it to tools/sfx/SOURCES.md)
  epidemic_voice.py call ToolName '{"json": "arguments"}'   raw call, for debugging

Voiceovers use Epidemic voice credits (Pro: 250,000 a month, 1 credit per character).
Exit codes: 0 ok, 1 server or generation problem, 2 setup or usage problem.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
URL = "https://www.epidemicsound.com/a/mcp-service/mcp"
KEY_NAME = "EPIDEMIC_SOUND_MCP_API_KEY"
PROTOCOL = "2025-06-18"


class McpError(Exception):
    pass


def _parse(resp: requests.Response) -> dict | None:
    """A response is plain JSON or a server-sent-events stream; return the JSON-RPC message."""
    if resp.status_code == 202 or not resp.content:
        return None
    ctype = resp.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        msg = None
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data:
                    msg = json.loads(data)
        return msg
    return resp.json()


class Mcp:
    def __init__(self, key: str, session: requests.Session | None = None, url: str = URL):
        self.url, self.http, self.sid, self.n = url, session or requests.Session(), None, 0
        self.headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream"}

    def _post(self, payload: dict) -> dict | None:
        h = dict(self.headers)
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
            h["MCP-Protocol-Version"] = PROTOCOL
        r = self.http.post(self.url, json=payload, headers=h, timeout=120)
        if r.status_code == 401:
            raise McpError("Epidemic rejected the API key (401). Keys expire after a year; make a new one "
                           "under Account -> API Keys and save it with tools/set_secret.py.")
        if r.status_code >= 400:
            raise McpError(f"HTTP {r.status_code} from Epidemic: {r.text[:300]}")
        self.sid = r.headers.get("Mcp-Session-Id", self.sid)
        msg = _parse(r)
        if msg and "error" in msg:
            raise McpError(f"{msg['error'].get('message', msg['error'])}")
        return msg

    def request(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        msg = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        return (msg or {}).get("result", {})

    def connect(self) -> "Mcp":
        self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                    "clientInfo": {"name": "run-the-numbers", "version": "1.0"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def tools(self) -> list[dict]:
        return self.request("tools/list").get("tools", [])

    def call(self, name: str, args: dict) -> dict:
        res = self.request("tools/call", {"name": name, "arguments": args})
        if res.get("isError"):
            raise McpError(f"{name}: " + " ".join(c.get("text", "") for c in res.get("content", [])))
        if res.get("structuredContent") is not None:
            return unwrap(res["structuredContent"])
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return unwrap(json.loads(joined))
        except (json.JSONDecodeError, ValueError):
            return {"text": joined}


def unwrap(obj):
    """Epidemic answers GraphQL-style: {"data": {"voices": {...}}}. Peel the single-key wrappers."""
    if isinstance(obj, dict) and set(obj) == {"data"}:
        obj = obj["data"]
    while isinstance(obj, dict) and len(obj) == 1 and isinstance(next(iter(obj.values())), dict):
        obj = next(iter(obj.values()))
    return obj


def voice_list(result) -> list[dict]:
    """ListVoices returns {nodes: [{id, title, languages, metadata: {gender, location, characteristics}}]}."""
    out = []
    for v in (result or {}).get("nodes", []):
        md = v.get("metadata") or {}
        out.append({"id": v["id"], "name": v.get("title", ""), "languages": v.get("languages", []),
                     "tags": f"{md.get('location', '')}, {md.get('gender', '')}, {md.get('characteristics', '')}",
                     "sample": v.get("exampleAudioUrl", "")})
    return out


def all_voices(mcp: "Mcp") -> list[dict]:
    voices, offset = [], 0
    while True:
        res = mcp.call("ListVoices", {"offset": offset, "limit": 50})
        voices += voice_list(res)
        page = res.get("pageInfo") or {}
        if not page.get("hasMoreItems"):
            return voices
        offset = page.get("offset", offset) + page.get("limit", 50)


def generate(mcp: Mcp, voice: str, text: str, out: Path, speed: float | None = None,
             poll_every: float = 3.0, timeout: float = 600, sleep=time.sleep) -> Path:
    inp = {"voiceId": voice, "text": text}
    if speed is not None:
        inp["speed"] = speed
    st = mcp.call("GenerateVoiceover", {"input": inp})
    vid = st.get("id")
    if not vid:
        raise McpError(f"GenerateVoiceover gave no id: {json.dumps(st)[:300]}")
    deadline = time.monotonic() + timeout
    while st.get("status") not in ("DONE", "FAILED"):
        if time.monotonic() > deadline:
            raise McpError(f"voiceover {vid} still {st.get('status')} after {timeout:.0f}s")
        sleep(poll_every)
        st = mcp.call("PollVoiceoverGenerationStatus", {"id": vid})
    if st["status"] == "FAILED":
        raise McpError(f"voiceover {vid} failed: {st.get('failedReason') or 'no reason given'}")
    link = mcp.call("DownloadVoiceover", {"input": {"id": vid}}).get("assetUrl")
    if not link:
        raise McpError(f"DownloadVoiceover gave no link for {vid}")
    r = requests.get(link, timeout=300)
    r.raise_for_status()
    path_part = link.split("?")[0].lower()
    ext = ".wav" if path_part.endswith(".wav") or "wav" in r.headers.get("content-type", "") else ".mp3"
    path = out.with_suffix(ext)
    path.write_bytes(r.content)
    return path


def search_music(mcp: Mcp, term: str, min_seconds: int = 0, first: int = 15) -> list[dict]:
    """SearchRecordings -> [{id, title, seconds, bpm, tags, vocals, preview}]."""
    args = {"query": {"term": term}, "first": first}
    if min_seconds:
        args["filter"] = {"duration": {"min": min_seconds * 1000}}
    res = mcp.call("SearchRecordings", args)
    out = []
    for n in res.get("nodes", []):
        r = n.get("recording", n)
        tags = [tg.get("displayName", "") for tg in r.get("tags", [])]
        stems = {s.get("type") for s in r.get("stems", [])}
        out.append({"id": r["id"], "title": r.get("title", ""), "bpm": r.get("bpm"),
                    "seconds": round(r.get("audioFile", {}).get("durationInMilliseconds", 0) / 1000),
                    "tags": ", ".join(tags[:6]), "vocals": bool(stems & {"VOCALS", "CLEAN_VOCALS"}),
                    "preview": r.get("audioFile", {}).get("lqmp3Url", "")})
    return out


def download_music(mcp: Mcp, track_id: str, out: Path, file_type: str = "MP3") -> Path:
    link = mcp.call("DownloadRecording", {"id": track_id, "options": {"fileType": file_type, "stemType": "FULL"}}).get("assetUrl")
    if not link:
        raise McpError(f"DownloadRecording gave no link for {track_id}")
    r = requests.get(link, timeout=300)
    r.raise_for_status()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    return out


def search_sfx(mcp: Mcp, term: str, first: int = 10) -> list[dict]:
    """SearchSoundEffects -> [{id, title, seconds, preview}]."""
    res = mcp.call("SearchSoundEffects", {"query": {"term": term}, "first": first})
    out = []
    for n in res.get("nodes", []):
        e = n.get("soundEffect", n)
        af = e.get("audioFile", {})
        out.append({"id": e["id"], "title": e.get("title", ""),
                    "seconds": round(af.get("durationInMilliseconds", 0) / 1000, 1), "preview": af.get("lqmp3Url", "")})
    return out


def download_sfx(mcp: Mcp, sfx_id: str, out: Path) -> Path:
    """One sound effect as MP3 (covered by the Epidemic subscription, like music; no voice credits)."""
    link = mcp.call("DownloadSoundEffect", {"id": sfx_id, "options": {"fileType": "MP3"}}).get("assetUrl")
    if not link:
        raise McpError(f"DownloadSoundEffect gave no link for {sfx_id}")
    r = requests.get(link, timeout=120)
    r.raise_for_status()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    return out


def client() -> Mcp:
    load_dotenv(ROOT / ".env")
    key = os.environ.get(KEY_NAME, "").strip()
    if not key:
        raise SystemExit(f"{KEY_NAME} is not in .env. In Epidemic: Account -> API Keys -> Generate API key, "
                         f"then run: .venv/bin/python tools/set_secret.py {KEY_NAME}")
    return Mcp(key).connect()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tools")
    v = sub.add_parser("voices"); v.add_argument("--filter", default="")
    s = sub.add_parser("say"); s.add_argument("--voice", required=True); s.add_argument("texts", nargs="+", type=Path)
    s.add_argument("--out", type=Path)
    s.add_argument("--speed", type=float, default=None, help="-1 slower .. 1 faster, default 0")
    mu = sub.add_parser("music"); mu.add_argument("term"); mu.add_argument("--min", type=int, default=0)
    mg = sub.add_parser("music-get"); mg.add_argument("id"); mg.add_argument("--out", type=Path, required=True)
    fx = sub.add_parser("sfx"); fx.add_argument("term")
    fg = sub.add_parser("sfx-get"); fg.add_argument("id"); fg.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("call"); c.add_argument("tool"); c.add_argument("args", nargs="?", default="{}")
    a = ap.parse_args(argv)
    try:
        mcp = client()
        if a.cmd == "tools":
            for t in mcp.tools():
                props = ", ".join((t.get("inputSchema", {}).get("properties") or {}).keys())
                print(f"{t['name']}({props})\n    {(t.get('description') or '').strip()[:160]}")
        elif a.cmd == "voices":
            for vo in all_voices(mcp):
                line = f"{vo['id']}  {vo['name']:12} {vo['tags']}"
                if a.filter.lower() in line.lower():
                    print(line)
        elif a.cmd == "music":
            for m in search_music(mcp, a.term, a.min):
                print(f"{m['id']}  {m['seconds']:4d}s {m['bpm']:>3} bpm {'VOCALS ' if m['vocals'] else ''}{m['title'][:28]:28} {m['tags']}")
        elif a.cmd == "music-get":
            print(download_music(mcp, a.id, a.out))
        elif a.cmd == "sfx":
            for e in search_sfx(mcp, a.term):
                print(f"{e['id']}  {e['seconds']:5.1f}s  {e['title'][:70]}")
        elif a.cmd == "sfx-get":
            print(download_sfx(mcp, a.id, a.out))
        elif a.cmd == "call":
            print(json.dumps(mcp.call(a.tool, json.loads(a.args)), indent=1)[:4000])
        else:
            for f in a.texts:
                if not f.exists():
                    print(f"{f}: not found", file=sys.stderr); return 2
                outdir = a.out or f.parent
                outdir.mkdir(parents=True, exist_ok=True)
                stem = outdir / f"{f.stem}.{a.voice[:12]}"
                done = [p for p in (stem.with_suffix(".wav"), stem.with_suffix(".mp3")) if p.exists()]
                if done:
                    print(f"{f.name}: already made -> {done[0].name}"); continue
                text = f.read_text().strip()
                path = generate(mcp, a.voice, text, stem, speed=a.speed)
                print(f"{f.name}: {len(text)} credits -> {path}")
    except McpError as e:
        print(f"Epidemic: {e}", file=sys.stderr)
        return 1
    except requests.RequestException as e:
        print(f"Network problem talking to Epidemic: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
