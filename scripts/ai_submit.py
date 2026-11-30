#!/usr/bin/env python3
"""Validate an AI Markdown draft or submit it as a draft GitHub pull request.

No credentials are stored in this repository. The optional GITHUB_TOKEN is read
only from the calling environment and is never printed or sent to the website.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
from io import BytesIO
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

from build_journal import ROOT, ContentError, parse_article

API = "https://api.github.com"
SAFE_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._-]*\.(?:png|jpe?g|webp)$", re.I)


def sanitize_image(path: Path):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ContentError("image submission requires Pillow (python3 -m pip install Pillow)") from exc
    require_image(path)
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        suffix = path.suffix.lower()
        fmt = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[suffix]
        if fmt == "JPEG" and image.mode not in {"RGB", "L"}:
            image = image.convert("RGB")
        output = BytesIO()
        options = {"quality": 84, "optimize": True} if fmt in {"JPEG", "WEBP"} else {"optimize": True}
        image.save(output, format=fmt, **options)
        data = output.getvalue()
    if len(data) > 2_000_000:
        raise ContentError(f"sanitized image is still larger than 2MB: {path.name}")
    return data, mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def require_image(path: Path):
    if not path.is_file():
        raise ContentError(f"image not found: {path}")
    if not SAFE_IMAGE.fullmatch(path.name):
        raise ContentError(f"unsafe image filename: {path.name}")
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ContentError(f"unsupported image format: {path.name}")


def request(method, url, token=None, payload=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "6s-journal-ai-submit", "X-GitHub-Api-Version": "2022-11-28"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:1200]
        raise ContentError(f"GitHub API {method} {url} returned {exc.code}: {detail}") from exc


def submit(article_path, images, repo, dry_run, api_url=API):
    article = parse_article(article_path, for_ai=True)
    relative_md = article_path.resolve().relative_to(ROOT.resolve()) if article_path.resolve().is_relative_to(ROOT.resolve()) else Path("content/articles") / article_path.name
    if str(relative_md).startswith("content/articles/") is False:
        relative_md = Path("content/articles") / article_path.name
    image_payloads = []
    for image in images:
        data, media_type = sanitize_image(image)
        public_path = f"/images/journal/{image.name}"
        if public_path not in article["body"] and article.get("image") != public_path:
            raise ContentError(f"article does not reference uploaded image: {public_path}")
        image_payloads.append({"path": f"images/journal/{image.name}", "data": data, "media_type": media_type})
    branch = f"ai/journal/{article['slug']}-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S')}"
    summary = {"mode": "dry-run" if dry_run else "submit", "repo": repo, "base": "main", "branch": branch, "draft_pr": True, "article": str(relative_md), "title": article["title"], "status": article["status"], "images": [{"path": i["path"], "bytes": len(i["data"])} for i in image_payloads], "permissions": ["create branch", "upload article and declared images", "create draft PR"], "not_permitted": ["merge PR", "write main", "approve medical review", "deploy"]}
    if dry_run:
        return summary
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise ContentError("GITHUB_TOKEN is not set; use --dry-run or configure it only in the authorized calling environment")
    base = request("GET", f"{api_url}/repos/{repo}/git/ref/heads/main", token)
    request("POST", f"{api_url}/repos/{repo}/git/refs", token, {"ref": f"refs/heads/{branch}", "sha": base["object"]["sha"]})
    try:
        markdown_data = article_path.read_bytes()
        request("PUT", f"{api_url}/repos/{repo}/contents/{relative_md}", token, {"message": f"AI draft: {article['title']}", "content": base64.b64encode(markdown_data).decode("ascii"), "branch": branch})
        for image in image_payloads:
            request("PUT", f"{api_url}/repos/{repo}/contents/{image['path']}", token, {"message": f"AI draft image for {article['slug']}", "content": base64.b64encode(image["data"]).decode("ascii"), "branch": branch})
        body = "## AI draft — human review required\n\n- Generated through the constrained Markdown channel.\n- No reviewer or publication status was supplied by AI.\n- Verify medical claims, citations, privacy and images before review.\n- Do not merge until `status`, `reviewed_by` and `reviewed_on` are completed by the authorized human reviewer."
        pr = request("POST", f"{api_url}/repos/{repo}/pulls", token, {"title": f"AI draft: {article['title']}", "head": branch, "base": "main", "draft": True, "body": body})
        summary.update({"mode": "submitted", "pr_number": pr["number"], "pr_url": pr["html_url"]})
        return summary
    except Exception:
        # The branch is left for diagnosis; this script never retries uploads blindly
        # and never deletes repository content.
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="validate an AI draft without network access")
    validate.add_argument("article", type=Path)
    submit_parser = sub.add_parser("submit", help="upload an AI draft and optional images as a draft PR")
    submit_parser.add_argument("article", type=Path)
    submit_parser.add_argument("--image", type=Path, action="append", default=[], help="declared image; repeatable")
    submit_parser.add_argument("--repo", default="linco1823-6smyopia/6smyopia-site")
    submit_parser.add_argument("--dry-run", action="store_true")
    submit_parser.add_argument("--api-url", default=API, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.command == "validate":
            article = parse_article(args.article, for_ai=True)
            result = {"valid": True, "slug": article["slug"], "status": article["status"], "reviewed_by": article["reviewed_by"], "title": article["title"]}
        else:
            result = submit(args.article, args.image, args.repo, args.dry_run, args.api_url)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except ContentError as exc:
        print(f"AI SUBMISSION ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__":
    main()
