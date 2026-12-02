"""Curated GitHub internship lists published only as a Markdown table in the README.

Currently: negarprh/Canadian-Tech-Internships-2027 (source "negarprh"), a
crowdsourced list of Canadian internships and co-ops for Summer, Fall and Winter 2027.

Table layout (under the "2027 Internship Listings" heading):
  | Company | Role | Location | Apply | Date Posted |
- "↳" in the Company cell means "same company as the row above".
- Closed roles have "Closed🔒" in the Apply cell instead of a link; they are skipped.
- The Apply cell is a Markdown link (often wrapped round a badge image).

Rows carry no JD text; the agent fetches the JD for the ones that pass the
hard filter (see tools/fetch_jd.py). If the README layout changes so that no
row parses, fetch_jobs records a failure instead of quietly returning nothing.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator

import httpx

from tools.scrapers.ats_common import make_client

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TableList:
    owner: str
    repo: str
    branch: str
    source: str
    section: str  # text of the heading the listings table sits under

    @property
    def url(self) -> str:
        return f"https://raw.githubusercontent.com/{self.owner}/{self.repo}/{self.branch}/README.md"


NEGARPRH = TableList("negarprh", "Canadian-Tech-Internships-2027", "main", "negarprh", "2027 Internship Listings")

_LINK = re.compile(r"\]\((https?://[^)\s]+)\)\s*$")  # last link in the cell: [![badge](img)](url)
_MD = re.compile(r"\*\*|__|`")


class TableFormatError(Exception):
    """The README no longer has the expected listings table."""


def _clean(cell: str) -> str:
    cell = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell)  # [text](url) -> text
    return _MD.sub("", cell).strip()


def _date(text: str) -> str:
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def parse_table(markdown: str, lst: TableList = NEGARPRH) -> list[dict]:
    """Open listings from the README's table. Raises TableFormatError if the table is missing."""
    lines = markdown.splitlines()
    start = next((i for i, l in enumerate(lines) if l.lstrip().startswith("#") and lst.section in l), None)
    if start is None:
        raise TableFormatError(f"heading '{lst.section}' not found")
    header = None
    rows: list[dict] = []
    company = ""
    for line in lines[start + 1:]:
        s = line.strip()
        if s.startswith("#"):
            break  # next section
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            header = [c.lower() for c in cells]
            if header[:3] != ["company", "role", "location"]:
                raise TableFormatError(f"unexpected table header: {cells}")
            continue
        if set("".join(cells)) <= set("-: "):
            continue  # |---|---| separator
        if len(cells) < 4:
            continue
        name = _clean(cells[0])
        if name and name != "↳":
            company = name
        apply = cells[3]
        if "closed" in apply.lower() or "🔒" in apply:
            continue
        link = _LINK.search(apply)
        if not company or not link:
            continue
        posted = _date(cells[4]) if len(cells) > 4 else ""
        rows.append({
            "title": _clean(cells[1]),
            "company": company,
            "location": _clean(cells[2]),
            "application_url": link.group(1),
            # Not a real JD: a stub the agent replaces via tools/fetch_jd.py.
            "jd_text": f"Listed on {lst.owner}/{lst.repo}",
            "source": lst.source,
            "posting_date_text": posted,
        })
    if header is None:
        raise TableFormatError(f"no table under '{lst.section}'")
    return rows


class GithubTableScraper:
    name = "github_md"

    def __init__(self, lists: tuple[TableList, ...] = (NEGARPRH,), *, http_client: httpx.Client | None = None) -> None:
        self.lists = lists
        self._owns_client = http_client is None
        self._client = http_client or make_client()
        self.failures: list[str] = []

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def fetch_jobs(self) -> Iterator[dict]:
        for lst in self.lists:
            try:
                resp = self._client.get(lst.url)
                resp.raise_for_status()
                rows = parse_table(resp.text, lst)
            except (httpx.HTTPError, TableFormatError) as e:
                logger.warning("%s: %s/%s failed: %s", lst.source, lst.owner, lst.repo, e)
                self.failures.append(f"{lst.owner}/{lst.repo}: {e}")
                continue
            logger.info("%s: %s/%s -> %d open listings", lst.source, lst.owner, lst.repo, len(rows))
            yield from rows
