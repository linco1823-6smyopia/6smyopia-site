#!/usr/bin/env python3
"""Validate the generated Journal and its integration with the static site."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup
import yaml

from build_journal import BASE_URL, CONTENT, JOURNAL, ROOT, parse_article


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def internal_target(current, href):
    parsed = urlparse(href)
    if parsed.scheme or parsed.netloc or href.startswith(("mailto:", "tel:", "javascript:")):
        return None
    path = unquote(parsed.path)
    if not path:
        target = current
    elif path.startswith("/"):
        target = ROOT / path.lstrip("/")
    else:
        target = current.parent / path
    if path.endswith("/") or target.is_dir():
        target = target / "index.html"
    return target


def run():
    articles = [parse_article(p) for p in CONTENT.glob("*.md") if p.name.lower() != "readme.md"]
    public = sorted([a for a in articles if a["status"] == "published"], key=lambda a: a["slug"])
    public_urls = {f"{BASE_URL}/journal/{a['slug']}/" for a in public}
    drafts = [a for a in articles if a["status"] != "published"]
    check((JOURNAL / "index.html").is_file(), "journal index missing")
    sitemap = (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    actual_urls = set(re.findall(r"<loc>(.*?)</loc>", sitemap))
    check(public_urls <= actual_urls, "published article missing from sitemap")
    check(not any("/journal/" in u and u != f"{BASE_URL}/journal/" and u not in public_urls for u in actual_urls), "stale or draft article in sitemap")
    for article in public:
        check((JOURNAL / article["slug"] / "index.html").is_file(), f"missing article page: {article['slug']}")
    for article in drafts:
        check(not (JOURNAL / article["slug"]).exists(), f"draft has a public directory: {article['slug']}")
        check(article["title"] not in sitemap, f"draft title in sitemap: {article['slug']}")
    robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
    check("Disallow: /admin/" in robots, "admin is not excluded in robots.txt")
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    for excluded in ["content", "scripts", "docs", "tests"]:
        check(f"--exclude='{excluded}'" in workflow, f"deployment exposes source directory: {excluded}")
    check("workflow_dispatch:" in workflow, "manual deployment entry missing")
    admin = (ROOT / "admin" / "index.html").read_text(encoding="utf-8")
    config = yaml.safe_load((ROOT / "admin" / "config.yml").read_text(encoding="utf-8"))
    check('noindex,nofollow,noarchive' in admin, "admin must be noindex")
    check(config["publish_mode"] == "editorial_workflow", "editorial review workflow disabled")
    check(config["backend"]["name"] == "turbo-github", "unexpected admin backend")
    check("GITHUB_TOKEN" not in admin and "SERVER_SSH_KEY" not in admin, "credential marker exposed in admin")
    check(len(config["collections"]) == 1 and config["collections"][0]["folder"] == "content/articles", "admin must expose only the article collection")
    fields = {field["name"]: field for field in config["collections"][0]["fields"]}
    for name in ("date", "updated", "reviewed_on"):
        field = fields[name]
        check(field.get("widget") == "datetime", f"{name} must use the supported datetime widget")
        check(field.get("date_format") == "YYYY-MM-DD" and field.get("time_format") is False, f"{name} must save a date without time")
        check(field.get("picker_utc") is True, f"{name} must use UTC to avoid date shifts")
    check(fields["date"].get("default") == "{{now}}", "article date must default to the current date")
    check(fields["body"].get("modes") == ["raw"], "body must use raw Markdown so pasted headings are preserved")

    checked_pages = 0
    checked_links = 0
    for page in ROOT.rglob("*.html"):
        rel = page.relative_to(ROOT)
        if "admin" in rel.parts:
            continue
        text = page.read_text(encoding="utf-8")
        soup = BeautifulSoup(text, "html.parser")
        for schema in soup.select('script[type="application/ld+json"]'):
            json.loads(schema.string or "")
        if "var INDEX=[" in text:
            check(text.count("// 6S-JOURNAL:START") == 1 and text.count("// 6S-JOURNAL:END") == 1, f"search markers invalid: {rel}")
            for article in public:
                check(f"/journal/{article['slug']}/" in text, f"article absent from search: {rel}")
            for article in drafts:
                check(article["title"] not in text, f"draft leaked into search: {rel}")
        if rel.parts[0] != "journal" and ('<ul class="nav-links">' in text or '<div class="footer-links">' in text):
            check('<a href="/journal/">Journal</a>' in text, f"Journal navigation missing: {rel}")
        for link in soup.find_all(["a", "img"], href=True) + soup.find_all("img", src=True):
            href = link.get("href") or link.get("src")
            target = internal_target(page, href)
            if target is not None:
                checked_links += 1
                check(target.exists(), f"broken internal link in {rel}: {href} -> {target.relative_to(ROOT) if target.is_relative_to(ROOT) else target}")
        checked_pages += 1
    print(json.dumps({"status": "PASS", "pages_checked": checked_pages, "internal_links_checked": checked_links, "published_articles": len(public), "drafts_private": len(drafts)}, indent=2))


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"VALIDATION FAILURE: {exc}", file=sys.stderr)
        raise
