import json

import epidemic_voice as ev
import pytest
import set_secret


class R:
    def __init__(self, status=200, body=None, sse=False, headers=None):
        self.status_code = status
        self.headers = dict(headers or {})
        if body is None:
            self.content, self.text = b"", ""
        elif sse:
            self.headers["content-type"] = "text/event-stream"
            self.text = "event: message\ndata: " + json.dumps(body) + "\n\n"
            self.content = self.text.encode()
        else:
            self.headers["content-type"] = "application/json"
            self.text = json.dumps(body)
            self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class FakeHttp:
    """Tiny Epidemic MCP: answers initialize, tools/list and tools/call."""

    def __init__(self, polls=("PROCESSING", "DONE"), status=200):
        self.polls, self.status, self.calls, self.seen_sid = list(polls), status, [], []

    def post(self, url, json, headers, timeout):
        self.seen_sid.append(headers.get("Mcp-Session-Id"))
        if self.status != 200:
            return R(self.status, {"error": "nope"})
        m = json.get("method")
        if m == "initialize":
            return R(200, {"jsonrpc": "2.0", "id": json["id"], "result": {}}, headers={"Mcp-Session-Id": "s1"})
        if m == "notifications/initialized":
            return R(202)
        if m == "tools/list":
            return R(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"tools": [
                {"name": "GenerateVoiceover", "inputSchema": {"properties": {"voiceId": {}, "script": {}, "languageCode": {}}}}]}}, sse=True)
        name, args = json["params"]["name"], json["params"]["arguments"]
        self.calls.append((name, args))
        if name == "GenerateVoiceover":
            res = {"id": "vo1", "status": "GENERATING", "failedReason": ""}
        elif name == "PollVoiceoverGenerationStatus":
            st = self.polls.pop(0)
            res = {"id": args["id"], "status": st, "failedReason": "bad text" if st == "FAILED" else ""}
        elif name == "DownloadVoiceover":
            res = {"assetUrl": f"https://cdn.example/{args['input']['id']}.wav?sig=x"}
        elif name == "ListVoices":
            more = args.get("offset", 0) == 0
            node = {"id": "v-damon" if more else "v-diana", "title": "Damon" if more else "Diana", "languages": ["en"],
                    "exampleAudioUrl": "", "metadata": {"gender": "male", "location": "American", "characteristics": "Warm"}}
            res = {"nodes": [node], "pageInfo": {"hasMoreItems": more, "offset": args.get("offset", 0), "limit": 1}}
        else:
            return R(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"isError": True, "content": [{"type": "text", "text": "unknown tool"}]}})
        return R(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"content": [{"type": "text", "text": __import__("json").dumps(res)}]}})


def test_handshake_keeps_session_id_and_parses_sse():
    http = FakeHttp()
    mcp = ev.Mcp("k", session=http).connect()
    tools = mcp.tools()
    assert tools[0]["name"] == "GenerateVoiceover"
    assert http.seen_sid == [None, "s1", "s1"]


def test_generate_polls_until_done_and_downloads(tmp_path, monkeypatch):
    http = FakeHttp()
    mcp = ev.Mcp("k", session=http).connect()

    class Dl:
        headers = {"content-type": "audio/wav"}
        content = b"RIFFdata"
        def raise_for_status(self): pass
    monkeypatch.setattr(ev.requests, "get", lambda url, timeout: Dl())
    slept = []
    p = ev.generate(mcp, "v-damon", "Hello there.", tmp_path / "part", speed=-0.1, sleep=slept.append)
    assert p.suffix == ".wav" and p.read_bytes() == b"RIFFdata"
    assert http.calls[0] == ("GenerateVoiceover", {"input": {"voiceId": "v-damon", "text": "Hello there.", "speed": -0.1}})
    assert http.calls[1] == ("PollVoiceoverGenerationStatus", {"id": "vo1"})
    assert http.calls[-1] == ("DownloadVoiceover", {"input": {"id": "vo1"}})
    assert len(slept) == 2


def test_failed_generation_raises(tmp_path):
    http = FakeHttp(polls=("FAILED",))
    mcp = ev.Mcp("k", session=http).connect()
    with pytest.raises(ev.McpError, match="failed: bad text"):
        ev.generate(mcp, "v", "x", tmp_path / "p", sleep=lambda _: None)


def test_bad_key_message():
    with pytest.raises(ev.McpError, match="expire after a year"):
        ev.Mcp("k", session=FakeHttp(status=401)).connect()


def test_tool_error_surfaces():
    mcp = ev.Mcp("k", session=FakeHttp()).connect()
    with pytest.raises(ev.McpError, match="unknown tool"):
        mcp.call("Nope", {})


def test_all_voices_follows_pages():
    mcp = ev.Mcp("k", session=FakeHttp()).connect()
    vs = ev.all_voices(mcp)
    assert [v["name"] for v in vs] == ["Damon", "Diana"]
    assert "American" in vs[0]["tags"]


def test_missing_key_explains(monkeypatch, tmp_path):
    monkeypatch.setattr(ev, "ROOT", tmp_path)
    monkeypatch.delenv(ev.KEY_NAME, raising=False)
    with pytest.raises(SystemExit, match="set_secret.py"):
        ev.client()


def test_set_secret_replaces_and_locks(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# keys\nA_KEY=old\nB=1\n")
    set_secret.set_secret("A_KEY", "new", env)
    assert env.read_text() == "# keys\nB=1\nA_KEY=new\n"
    assert oct(env.stat().st_mode & 0o777) == "0o600"
    with pytest.raises(ValueError):
        set_secret.set_secret("bad name", "x", env)


def test_unwrap_graphql_style():
    assert ev.unwrap({"data": {"voices": {"nodes": [1], "pageInfo": {}}}}) == {"nodes": [1], "pageInfo": {}}
    assert ev.unwrap({"data": {"downloadVoiceover": {"assetUrl": "u"}}}) == {"assetUrl": "u"}
    assert ev.unwrap({"id": "x", "status": "DONE"}) == {"id": "x", "status": "DONE"}
