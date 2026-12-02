"""Fetch a posting page and return its readable text (for Simplify stubs).

  python -m tools.fetch_jd <url> [--out jd.txt]

Tries a plain HTTP GET first; if that yields too little text (JS-rendered
pages such as Workday), falls back to headless Chromium via Playwright.
Exit code 2 = could not get a usable JD.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from tools.scrapers.ats_common import USER_AGENT, html_to_text

MIN_CHARS = 600


def _clean(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "svg"]):
        tag.decompose()
    main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.body or soup
    return html_to_text(str(main))


def fetch_http(url: str) -> str:
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as c:
        r = c.get(url)
        r.raise_for_status()
        return _clean(r.text)


def fetch_browser(url: str) -> str:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            page = b.new_page(user_agent=USER_AGENT)
            page.goto(url, wait_until="networkidle", timeout=45000)
            return _clean(page.content())
        finally:
            b.close()


_ASHBY = re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f-]{36})", re.I)
_GH = re.compile(r"greenhouse\.io/(?:embed/job_app\?for=)?([^/?#&]+)/jobs/(\d+)|[?&]for=([^&]+).*?[?&]token=(\d+)", re.I)
_LEVER = re.compile(r"jobs\.lever\.co/([^/?#]+)/([0-9a-f-]{36})", re.I)


def fetch_ats_api(url: str) -> str:
    """Known ATS hosts expose the JD as JSON: no browser needed."""
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as c:
        m = _ASHBY.search(url)
        if m:
            org, jid = m.groups()
            jobs = c.get(f"https://api.ashbyhq.com/posting-api/job-board/{org}").raise_for_status().json().get("jobs", [])
            job = next((j for j in jobs if j.get("id") == jid), None)
            if job:
                return f"{job.get('title', '')}\n{job.get('location', '')}\n\n" + (
                    job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml")))
            return ""
        m = _GH.search(url)
        if m:
            board, jid = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            job = c.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}").raise_for_status().json()
            return f"{job.get('title', '')}\n{(job.get('location') or {}).get('name', '')}\n\n" + html_to_text(job.get("content"))
        m = _LEVER.search(url)
        if m:
            org, jid = m.groups()
            job = c.get(f"https://api.lever.co/v0/postings/{org}/{jid}").raise_for_status().json()
            from tools.scrapers.lever import parse_job
            return parse_job(job, org)["jd_text"]
    return ""


def fetch(url: str) -> str:
    text = ""
    try:
        text = fetch_ats_api(url)
    except (httpx.HTTPError, ValueError):
        text = ""
    if len(text) >= MIN_CHARS:
        return text
    try:
        text = fetch_http(url)
    except httpx.HTTPError:
        pass
    if len(text) < MIN_CHARS:
        try:
            text = fetch_browser(url)
        except Exception:
            pass
    return text


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("url")
    p.add_argument("--out")
    a = p.parse_args(argv)
    text = fetch(a.url)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if len(text) >= MIN_CHARS else 2


if __name__ == "__main__":
    sys.exit(main())
