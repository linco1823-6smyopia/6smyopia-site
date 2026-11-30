#!/usr/bin/env python3
"""Validate Markdown articles and build the public static 6S Journal.

Public pages are generated only from content/articles/*.md. The script never
rewrites reference arrays, calculator logic, case data, or printed short links.
"""
from __future__ import annotations

import argparse
import datetime as dt
from html import escape
import json
import os
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import urlparse

import markdown
from bs4 import BeautifulSoup
import yaml

from journal_templates import JOURNAL_CSS, article_page, index_page

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content" / "articles"
JOURNAL = ROOT / "journal"
BASE_URL = "https://www.6smyopia.com"
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
IMAGE_RE = re.compile(r"^/images/journal/[a-z0-9][a-z0-9._-]*\.(?:png|jpe?g|webp)$", re.I)
CATEGORIES = {"Parents Ask", "Research", "Case Notes", "6S Method", "Clinic Updates"}
ALLOWED_TAGS = {"p", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "strong", "em", "a", "img", "table", "thead", "tbody", "tr", "th", "td", "hr", "br", "code", "pre", "sup", "sub", "del"}
VOID_TAGS = {"hr", "br", "img"}
JOURNAL_START = "// 6S-JOURNAL:START"
JOURNAL_END = "// 6S-JOURNAL:END"

class ContentError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ContentError(message)


def plain_text(value):
    return str(value).strip() if value is not None else ""


def parse_date(value, field):
    text = plain_text(value)
    require(bool(DATE_RE.fullmatch(text)), f"{field} must use YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(text)
    except ValueError as exc:
        raise ContentError(f"{field} is not a real calendar date") from exc


def split_markdown(text):
    require(text.startswith("---\n"), "file must start with YAML front matter (---)")
    match = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", text, re.S)
    require(match is not None, "front matter must end with a line containing ---")
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise ContentError(f"invalid YAML front matter: {exc}") from exc
    require(isinstance(data, dict), "front matter must be a YAML object")
    return data, match.group(2).strip()


def validate_compliance(data, body):
    combined = f"{data.get('title', '')}\n{data.get('description', '')}\n{body}"
    lower = combined.lower()
    forbidden = {
        r"\bguaranteed\b": "guaranteed outcome claim",
        r"\bcure[sd]?\b": "cure claim",
        r"\breverse\s+myopia\b": "myopia reversal claim",
        r"\b100%\s+effective\b": "absolute efficacy claim",
        r"\b6s\s+therapy\b": "prohibited method name '6S therapy'",
        r"\bthe\s+6s\s+myopia\s+method\b": "retired method name",
        r"\bnear-to-far\s+conversion\b": "retired S4 name",
        r"\boptical\s+correction\b": "retired S3 name",
    }
    for pattern, label in forbidden.items():
        require(not re.search(pattern, lower), f"compliance: {label}")
    require(not re.search(r"the\s+6s\s+method(?!\s+for\s+myopia\s+prevention\s+and\s+control)", lower), "use '6S Myopia' or the full defining method name")
    if re.search(r"\brlrl\b|\bred[- ]light\b", lower):
        require("not fda-cleared in the us" in lower or "not fda cleared in the us" in lower, "red-light content must state 'not FDA-cleared in the US'")
        require("professional guidance and monitoring" in lower, "red-light content must include professional guidance and monitoring")
    if "atropine" in lower:
        require("prescription-only" in lower or "prescription only" in lower, "atropine content must say prescription-only")
        require("physician guidance" in lower, "atropine content must include physician guidance")
    require(not re.search(r"amazon\.(?:com|co\.[a-z]+)/[^\s)]*[?&]tag=", lower), "Amazon Associates tags are not allowed")


def parse_article(path: Path, today: dt.date | None = None, for_ai: bool = False):
    today = today or dt.date.today()
    require(path.is_file(), f"article not found: {path}")
    require(path.suffix == ".md", "article filename must end in .md")
    slug = path.stem
    require(bool(SLUG_RE.fullmatch(slug)), "slug must be lowercase ASCII words separated by hyphens")
    data, body = split_markdown(path.read_text(encoding="utf-8"))
    known = {"title", "description", "date", "updated", "category", "tags", "image", "image_alt", "references", "status", "reviewed_by", "reviewed_on", "language"}
    unknown = sorted(set(data) - known)
    require(not unknown, f"unknown front matter fields: {', '.join(unknown)}")
    title = plain_text(data.get("title"))
    description = plain_text(data.get("description"))
    require(10 <= len(title) <= 90, "title must be 10–90 characters")
    require(50 <= len(description) <= 170, "description must be 50–170 characters")
    require(len(body) >= 180, "body must contain at least 180 characters")
    require(not re.search(r"^\s*#\s+", body, re.M), "use ## for body headings; the page supplies the single H1")
    require(not re.search(r"<[A-Za-z][^>]*>", body), "raw HTML is not allowed; use Markdown only")
    date = parse_date(data.get("date"), "date")
    updated = parse_date(data["updated"], "updated") if data.get("updated") else None
    require(updated is None or updated >= date, "updated cannot be earlier than date")
    category = plain_text(data.get("category"))
    require(category in CATEGORIES, f"category must be one of: {', '.join(sorted(CATEGORIES))}")
    tags = data.get("tags")
    require(isinstance(tags, list) and 1 <= len(tags) <= 8, "tags must be a list of 1–8 items")
    tags = [plain_text(t) for t in tags]
    require(all(tags) and all(len(t) <= 40 for t in tags), "each tag must be non-empty and at most 40 characters")
    require(plain_text(data.get("language")) == "en", "language must be en")
    status = plain_text(data.get("status"))
    require(status in {"draft", "published"}, "status must be draft or published")
    reviewed_by = plain_text(data.get("reviewed_by"))
    reviewed_on = data.get("reviewed_on")
    if status == "published":
        require(reviewed_by == "Linco Lin", "published articles require reviewed_by: Linco Lin after human review")
        parsed_review = parse_date(reviewed_on, "reviewed_on")
        require(parsed_review <= today, "reviewed_on cannot be in the future")
    if for_ai:
        require(status == "draft", "AI submissions must remain status: draft")
        require(not reviewed_by and not reviewed_on, "AI cannot set reviewed_by or reviewed_on")
    image = plain_text(data.get("image"))
    image_alt = plain_text(data.get("image_alt"))
    require(not image or bool(IMAGE_RE.fullmatch(image)), "image must use /images/journal/ and a safe filename")
    require(bool(image) == bool(image_alt), "image and image_alt must be supplied together")
    if image:
        require(10 <= len(image_alt) <= 160, "image_alt must be 10–160 characters")
        require((ROOT / image.lstrip("/")).is_file(), f"image does not exist: {image}")
    references = data.get("references") or []
    require(isinstance(references, list) and len(references) <= 20, "references must be a list of at most 20 items")
    normalized_refs = []
    for ref in references:
        require(isinstance(ref, dict) and set(ref) == {"title", "url"}, "each reference needs only title and url")
        ref_title, ref_url = plain_text(ref.get("title")), plain_text(ref.get("url"))
        require(4 <= len(ref_title) <= 220, "reference title must be 4–220 characters")
        parsed = urlparse(ref_url)
        require(parsed.scheme == "https" and bool(parsed.netloc), "reference URLs must use HTTPS")
        normalized_refs.append({"title": ref_title, "url": ref_url})
    if category == "Research" and status == "published":
        require(bool(normalized_refs), "published Research articles require at least one reference")
    validate_compliance(data, body)
    words = len(re.findall(r"\b[\w’'-]+\b", BeautifulSoup(body, "html.parser").get_text(" ")))
    return {"slug": slug, "title": title, "description": description, "date": date.isoformat(), "updated": updated.isoformat() if updated else None, "category": category, "tags": tags, "image": image or None, "image_alt": image_alt or None, "references": normalized_refs, "status": status, "reviewed_by": reviewed_by, "reviewed_on": plain_text(reviewed_on) or None, "language": "en", "body": body, "reading_minutes": max(2, round(words / 220)), "source": str(path.resolve().relative_to(ROOT.resolve()))}


def sanitize_markdown(body):
    # Escape raw HTML before rendering, then enforce a second allowlist afterward.
    rendered = markdown.markdown(escape(body, quote=False), extensions=["extra", "sane_lists", "toc"])
    soup = BeautifulSoup(rendered, "html.parser")
    for tag in list(soup.find_all(True)):
        if tag.name not in ALLOWED_TAGS:
            tag.unwrap()
            continue
        attrs = dict(tag.attrs)
        for attr in attrs:
            if attr not in {"href", "src", "alt", "title", "id"}:
                del tag.attrs[attr]
        if tag.name == "a":
            href = tag.get("href", "")
            require(href.startswith(("/", "#", "https://")), f"unsafe or relative article link: {href}")
            if href.startswith("https://"):
                tag["rel"] = "noopener noreferrer"
        elif tag.name == "img":
            src = tag.get("src", "")
            require(bool(IMAGE_RE.fullmatch(src)), f"body image must use /images/journal/: {src}")
            require((ROOT / src.lstrip("/")).is_file(), f"body image does not exist: {src}")
            require(bool(plain_text(tag.get("alt"))), "body images require alt text")
            tag["loading"] = "lazy"
        elif tag.name not in {"h2", "h3", "h4"}:
            tag.attrs.pop("id", None)
    require(soup.find("h1") is None, "article body cannot contain H1")
    return "".join(str(node) for node in soup.contents)


def base_index_js():
    text = (ROOT / "index.html").read_text(encoding="utf-8")
    match = re.search(r"var INDEX=\[\n(.*?)\n\s*\];", text, re.S)
    if not match:
        raise ContentError("could not locate the existing homepage search index")
    content = match.group(1)
    content = re.sub(re.escape(JOURNAL_START) + r".*?" + re.escape(JOURNAL_END) + r"\n?", "", content, flags=re.S)
    return content.rstrip()


def journal_index_js(articles):
    lines = [JOURNAL_START]
    for a in articles:
        item = {"section": "Journal", "title": a["title"], "url": f"/journal/{a['slug']}/", "excerpt": a["description"], "tags": " ".join(a["tags"] + [a["category"]])}
        lines.append("    " + json.dumps(item, ensure_ascii=False) + ",")
    lines.append(JOURNAL_END)
    return "\n".join(lines)


def update_search_indexes(articles):
    block = journal_index_js(articles)
    count = 0
    for path in ROOT.rglob("*.html"):
        if "admin" in path.relative_to(ROOT).parts:
            continue
        text = path.read_text(encoding="utf-8")
        if "var INDEX=[" not in text:
            continue
        if JOURNAL_START in text:
            text, n = re.subn(re.escape(JOURNAL_START) + r".*?" + re.escape(JOURNAL_END), lambda _: block, text, flags=re.S)
        else:
            text, n = re.subn(r"var INDEX=\[\n", lambda _: "var INDEX=[\n" + block + "\n", text, count=1)
        require(n == 1, f"could not update search index: {path.relative_to(ROOT)}")
        path.write_text(text, encoding="utf-8")
        count += 1
    return count


def latest_html(articles):
    arrow = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#2E9C8C" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>'
    items = []
    for a in articles[:3]:
        items.append(f'''      <a class="latest-item reveal" href="/journal/{a['slug']}/">\n        <span class="latest-date">{a['date']}</span>\n        <span class="latest-tag">Journal</span>\n        <span class="latest-title">{escape(a['title'])}</span>\n        {arrow}\n      </a>''')
    return "\n".join(items)


def update_homepage(articles):
    path = ROOT / "index.html"
    text = path.read_text(encoding="utf-8")
    new_items = latest_html(articles)
    pattern = r"(<!-- LATEST:START[^>]*-->\n)(?:\s*<!-- 6S-JOURNAL-LATEST:START -->.*?<!-- 6S-JOURNAL-LATEST:END -->\n)?"
    replacement = lambda m: m.group(1) + ("    <!-- 6S-JOURNAL-LATEST:START -->\n" + new_items + "\n    <!-- 6S-JOURNAL-LATEST:END -->\n" if new_items else "")
    text, n = re.subn(pattern, replacement, text, count=1, flags=re.S)
    require(n == 1, "homepage LATEST marker not found")
    if '<a href="/journal/">View all Journal articles' not in text:
        text = text.replace("<!-- LATEST:END -->\n    </div>", '<!-- LATEST:END -->\n    </div>\n    <p style="margin-top:24px;font-size:14px"><a href="/journal/">View all Journal articles →</a></p>', 1)
    path.write_text(text, encoding="utf-8")


def update_navigation():
    count = 0
    for path in ROOT.rglob("*.html"):
        rel = path.relative_to(ROOT)
        if "admin" in rel.parts or "journal" in rel.parts:
            continue
        text = original = path.read_text(encoding="utf-8")
        nav_segment = text.split('</ul>', 1)[0]
        if '<ul class="nav-links">' in nav_segment and 'href="/journal/"' not in nav_segment:
            text = text.replace('<li><a href="/#parents-ask">Parents Ask</a></li>', '<li><a href="/#parents-ask">Parents Ask</a></li>\n      <li><a href="/journal/">Journal</a></li>', 1)
        footer_start = text.find('<div class="footer-links">')
        if footer_start >= 0:
            footer_end = text.find('</div>', footer_start)
            footer_segment = text[footer_start:footer_end]
            evidence_link = '<a href="/research/evidence-library.html">Evidence Library</a>'
            if '<a href="/journal/">Journal</a>' not in footer_segment and evidence_link in footer_segment:
                insert_at = text.find(evidence_link, footer_start, footer_end)
                text = text[:insert_at] + '<a href="/journal/">Journal</a>\n      ' + text[insert_at:]
        if text != original:
            path.write_text(text, encoding="utf-8")
            count += 1
    return count


def update_sitemap(articles):
    path = ROOT / "sitemap.xml"
    text = path.read_text(encoding="utf-8")
    urls = re.findall(r"<loc>(.*?)</loc>", text)
    urls = [u for u in urls if "/journal" not in u]
    urls.append(BASE_URL + "/journal/")
    urls.extend(f"{BASE_URL}/journal/{a['slug']}/" for a in articles)
    seen, ordered = set(), []
    for url in urls:
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    body = "\n".join(f"  <url><loc>{escape(u)}</loc></url>" for u in ordered)
    path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + body + '\n</urlset>\n', encoding="utf-8")


def update_robots():
    path = ROOT / "robots.txt"
    text = path.read_text(encoding="utf-8")
    if "Disallow: /admin/" not in text:
        text = text.replace("Allow: /", "Allow: /\nDisallow: /admin/", 1)
    path.write_text(text, encoding="utf-8")


def configure_admin():
    path = ROOT / "admin" / "config.yml"
    text = path.read_text(encoding="utf-8")
    site_id = os.environ.get("DECAP_TURBO_SITE_ID", "").strip()
    if site_id:
        require(bool(re.fullmatch(r"[0-9a-fA-F-]{36}", site_id)), "DECAP_TURBO_SITE_ID must be a UUID")
        text = text.replace("__DECAP_TURBO_SITE_ID__", site_id)
    path.write_text(text, encoding="utf-8")


def clean_generated(keep_slugs):
    JOURNAL.mkdir(exist_ok=True)
    for child in JOURNAL.iterdir():
        if not child.is_dir():
            continue
        index = child / "index.html"
        if child.name not in keep_slugs and index.exists() and "GENERATED:6S-JOURNAL" in index.read_text(encoding="utf-8"):
            shutil.rmtree(child)


def build(today=None):
    require(CONTENT.is_dir(), "content/articles directory is missing")
    article_paths = [path for path in sorted(CONTENT.glob("*.md")) if path.name.lower() != "readme.md"]
    all_articles = [parse_article(path, today=today) for path in article_paths]
    require(len({a['slug'] for a in all_articles}) == len(all_articles), "duplicate article slugs")
    current = dt.date.today() if today is None else today
    public = [a for a in all_articles if a["status"] == "published" and dt.date.fromisoformat(a["date"]) <= current]
    public.sort(key=lambda a: (a["date"], a["slug"]), reverse=True)
    clean_generated({a["slug"] for a in public})
    (ROOT / "assets").mkdir(exist_ok=True)
    (ROOT / "assets" / "journal.css").write_text(JOURNAL_CSS.strip() + "\n", encoding="utf-8")
    base = base_index_js()
    index_js = journal_index_js(public) + "\n" + base
    (JOURNAL / "index.html").write_text(index_page(public, index_js, BASE_URL), encoding="utf-8")
    for article in public:
        target = JOURNAL / article["slug"]
        target.mkdir(parents=True, exist_ok=True)
        body_html = sanitize_markdown(article["body"])
        (target / "index.html").write_text(article_page(article, body_html, index_js, BASE_URL), encoding="utf-8")
    update_navigation()
    update_homepage(public)
    search_count = update_search_indexes(public)
    update_sitemap(public)
    update_robots()
    configure_admin()
    print(json.dumps({"articles_total": len(all_articles), "articles_published": len(public), "articles_draft_or_scheduled": len(all_articles)-len(public), "search_pages_updated": search_count}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--today", help="override today's date for deterministic tests (YYYY-MM-DD)")
    args = parser.parse_args()
    today = dt.date.fromisoformat(args.today) if args.today else None
    try:
        build(today=today)
    except ContentError as exc:
        print(f"CONTENT ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__":
    main()
