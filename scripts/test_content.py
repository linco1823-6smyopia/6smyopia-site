#!/usr/bin/env python3
"""Content-policy and publish/unpublish integration tests (no network)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from bs4 import BeautifulSoup

from build_journal import CONTENT, JOURNAL, ROOT, ContentError, build, parse_article

TODAY = dt.date(2026, 11, 30)
TEST_PATH = CONTENT / "test-publishing-pipeline.md"
TEST_SLUG = TEST_PATH.stem
TEST_TITLE = "Publishing pipeline test: a calm follow-up record"

TEST_ARTICLE = """---
title: "Publishing pipeline test: a calm follow-up record"
description: "A temporary integration fixture used to verify static article generation, search, homepage links, sitemap updates and clean removal."
date: 2026-11-30
category: Parents Ask
tags:
  - follow-up
  - testing
status: published
reviewed_by: Linco Lin
reviewed_on: 2026-11-30
language: en
references:
  - title: "6S axial length tools"
    url: "https://www.6smyopia.com/tools/"
---

## A bounded test article

This temporary fixture checks that reviewed Markdown becomes a real static page with navigation, article metadata, references, a medical disclaimer and links to established 6S resources.

The public calculators remain separate from editorial content. A parent can use the [two-visit calculator](/tools/axial-growth-rate-calculator.html) without saving personal measurements on the public website.

## Removal must be clean

The test harness deletes this source file after verification. The generated page, search entry, homepage item and sitemap URL must then disappear on the next build.
"""


def expect_error(path, for_ai=False):
    try:
        parse_article(path, today=TODAY, for_ai=for_ai)
    except ContentError:
        return True
    raise AssertionError(f"expected content rejection: {path} (for_ai={for_ai})")


def mutate_temp(source, replacements, name):
    path = CONTENT / name
    text = source
    for old, new in replacements:
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
    return path


def critical_hashes():
    paths = [ROOT / "data" / "normal-axial-length-by-age.html", ROOT / "data" / "axial-growth-rate-by-age.html", ROOT / "tools" / "axial-length-projector.html", ROOT / "tools" / "axial-growth-rate-calculator.html", ROOT / "case" / "1" / "index.html", ROOT / "case" / "2" / "index.html", ROOT / "case" / "3" / "index.html"]
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def run():
    example = CONTENT / "example-ai-draft.md"
    article = parse_article(example, today=TODAY, for_ai=True)
    assert article["status"] == "draft" and not article["reviewed_by"]
    source = example.read_text(encoding="utf-8")
    temps = []
    try:
        temps.append(mutate_temp(source, [("status: draft", "status: published")], "test-ai-self-publish.md"))
        expect_error(temps[-1], for_ai=True)
        temps.append(mutate_temp(source, [("status: draft", "status: published\nreviewed_by: Linco Lin\nreviewed_on: 2026-11-30")], "test-ai-self-review.md"))
        expect_error(temps[-1], for_ai=True)
        temps.append(mutate_temp(source, [("A single axial-length measurement", "<script>alert(1)</script>\nA single axial-length measurement")], "test-raw-html.md"))
        expect_error(temps[-1])
        red = source + "\nRed-light therapy is discussed here without the required United States regulatory statement.\n"
        path = CONTENT / "test-red-light-compliance.md"
        path.write_text(red, encoding="utf-8")
        temps.append(path)
        expect_error(path)
        print("PASS: AI self-publishing, self-review, raw HTML and missing red-light qualifiers are rejected")
    finally:
        for path in temps:
            path.unlink(missing_ok=True)

    before = critical_hashes()
    try:
        TEST_PATH.write_text(TEST_ARTICLE, encoding="utf-8")
        build(today=TODAY)
        page_path = JOURNAL / TEST_SLUG / "index.html"
        assert page_path.is_file(), "reviewed article did not generate a static page"
        page = page_path.read_text(encoding="utf-8")
        assert TEST_TITLE in page
        assert "Medical disclaimer:" in page
        assert "GENERATED:6S-JOURNAL" in page
        soup = BeautifulSoup(page, "html.parser")
        schemas = [json.loads(tag.string) for tag in soup.select('script[type="application/ld+json"]')]
        assert schemas[0]["@type"] == "Article"
        assert schemas[0]["reviewedBy"]["name"] == "Linco Lin"
        for number, script in enumerate(soup.find_all("script")):
            if script.get("src") or script.get("type") == "application/ld+json":
                continue
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as handle:
                handle.write(script.get_text())
                script_path = handle.name
            result = subprocess.run(["node", "--check", script_path], capture_output=True, text=True)
            assert result.returncode == 0, f"generated article script {number} is invalid: {result.stderr}"
        assert f"https://www.6smyopia.com/journal/{TEST_SLUG}/" in (ROOT / "sitemap.xml").read_text(encoding="utf-8")
        assert TEST_TITLE in (ROOT / "journal" / "index.html").read_text(encoding="utf-8")
        assert TEST_TITLE in (ROOT / "index.html").read_text(encoding="utf-8")
        assert TEST_TITLE in (ROOT / "qa" / "what-is-axial-length.html").read_text(encoding="utf-8")
        print("PASS: reviewed Markdown generates article, collection, homepage, search and sitemap")
    finally:
        TEST_PATH.unlink(missing_ok=True)
        build(today=TODAY)
    assert not (JOURNAL / TEST_SLUG).exists(), "stale generated article remains after source removal"
    assert TEST_SLUG not in (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    assert TEST_TITLE not in (ROOT / "journal" / "index.html").read_text(encoding="utf-8")
    assert TEST_TITLE not in (ROOT / "index.html").read_text(encoding="utf-8")
    assert TEST_TITLE not in (ROOT / "qa" / "what-is-axial-length.html").read_text(encoding="utf-8")
    assert before == critical_hashes(), "reference arrays, calculators or case files were modified"
    print("PASS: unpublishing cleans every index and preserves calculators, reference data and cases")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"TEST FAILURE: {exc}", file=sys.stderr)
        raise
