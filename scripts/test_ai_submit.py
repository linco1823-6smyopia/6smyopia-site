#!/usr/bin/env python3
"""Exercise the AI GitHub protocol against a local mock; never uses real credentials."""
from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading

from ai_submit import ROOT, submit

REPO = "linco1823-6smyopia/6smyopia-site"
ARTICLE = ROOT / "content" / "articles" / "example-ai-draft.md"
TOKEN = "local-mock-token-not-a-credential"
requests_seen = []


class MockGitHub(BaseHTTPRequestHandler):
    def record(self, payload=None):
        requests_seen.append({
            "method": self.command,
            "path": self.path,
            "payload": payload,
            "authorized": self.headers.get("Authorization") == f"Bearer {TOKEN}",
        })

    def receive(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b""
        payload = json.loads(raw) if raw else None
        self.record(payload)
        return payload

    def reply(self, value):
        data = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.record()
        assert self.path == f"/repos/{REPO}/git/ref/heads/main"
        self.reply({"object": {"sha": "a" * 40}})

    def do_POST(self):
        payload = self.receive()
        if self.path == f"/repos/{REPO}/git/refs":
            self.reply({"ref": payload["ref"]})
        elif self.path == f"/repos/{REPO}/pulls":
            self.reply({"number": 123, "html_url": "https://example.invalid/draft-pr-123"})
        else:
            self.send_error(404)

    def do_PUT(self):
        payload = self.receive()
        assert self.path.startswith(f"/repos/{REPO}/contents/")
        self.reply({"content": {"path": payload.get("path", "uploaded")}})

    def log_message(self, *args):
        pass


def run():
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockGitHub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    previous = os.environ.get("GITHUB_TOKEN")
    os.environ["GITHUB_TOKEN"] = TOKEN
    try:
        result = submit(
            ARTICLE,
            [],
            REPO,
            False,
            f"http://127.0.0.1:{server.server_port}",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        if previous is None:
            os.environ.pop("GITHUB_TOKEN", None)
        else:
            os.environ["GITHUB_TOKEN"] = previous

    expected = [
        ("GET", f"/repos/{REPO}/git/ref/heads/main"),
        ("POST", f"/repos/{REPO}/git/refs"),
        ("PUT", f"/repos/{REPO}/contents/content/articles/example-ai-draft.md"),
        ("POST", f"/repos/{REPO}/pulls"),
    ]
    actual = [(item["method"], item["path"]) for item in requests_seen]
    assert actual == expected, f"unexpected request sequence: {actual}"
    assert all(item["authorized"] for item in requests_seen), "missing mock authorization"

    ref_payload = requests_seen[1]["payload"]
    branch = ref_payload["ref"].removeprefix("refs/heads/")
    assert branch.startswith("ai/journal/example-ai-draft-")
    assert ref_payload["sha"] == "a" * 40

    upload = requests_seen[2]["payload"]
    assert upload["branch"] == branch
    assert base64.b64decode(upload["content"]) == ARTICLE.read_bytes()

    pr = requests_seen[3]["payload"]
    assert pr["draft"] is True and pr["base"] == "main" and pr["head"] == branch
    assert "human review required" in pr["body"]
    assert result["mode"] == "submitted" and result["draft_pr"] is True
    assert result["pr_number"] == 123 and result["status"] == "draft"

    serialized = json.dumps(result, ensure_ascii=False)
    assert TOKEN not in serialized
    assert all("merge" not in item["path"] and "deploy" not in item["path"] for item in requests_seen)
    assert all(item["payload"].get("branch") != "main" for item in requests_seen[2:3])
    print("PASS: AI creates an isolated branch, uploads Markdown and opens only a Draft PR")
    print("PASS: no main write, merge, deployment, self-review or token disclosure occurred")


if __name__ == "__main__":
    run()
