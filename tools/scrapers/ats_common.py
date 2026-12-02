"""Shared helpers for the public ATS board scrapers (Greenhouse / Lever / Ashby).

Each of those scrapers iterates `config/companies.yaml`, picks the entries whose
`ats_type` matches, hits one JSON endpoint per company, and yields RawRows.
"""

from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx
import yaml
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

COMPANIES_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "companies.yaml"
HTTP_TIMEOUT_S = 30
POLITE_DELAY_S = 0.5
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)

_WS_RE = re.compile(r"[ \t\r\f\v]+")
_BLANKS_RE = re.compile(r"\n{3,}")


def load_companies(ats_type: str | None = None, path: Path | None = None) -> list[dict[str, Any]]:
    p = path or COMPANIES_PATH
    if not p.exists():
        return []
    with p.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    out = [c for c in (raw.get("companies") or []) if isinstance(c, dict) and c.get("name")]
    if ats_type:
        out = [c for c in out if c.get("ats_type") == ats_type and c.get("board_token")]
    return out


def html_to_text(s: str | None) -> str:
    """Board APIs return HTML (Greenhouse double-escapes it). Return readable text."""
    if not s:
        return ""
    s = html.unescape(s)
    text = BeautifulSoup(s, "lxml").get_text("\n")
    text = _WS_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return _BLANKS_RE.sub("\n\n", text).strip()


def ms_to_iso_date(ms: int | float | None) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date().isoformat()


def iso_to_date(s: str | None) -> str:
    """'2026-10-07T15:23:54-04:00' -> '2026-10-07' (what normalize.parse_posting_date reads)."""
    return (s or "")[:10]


def make_client() -> httpx.Client:
    return httpx.Client(
        timeout=HTTP_TIMEOUT_S,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        follow_redirects=True,
    )


class BoardScraper:
    """Base for one-request-per-company board scrapers. Subclasses set `name`,
    implement `board_url(token)` and `parse_board(payload, company) -> Iterator[RawRow]`."""

    name = ""

    def __init__(self, companies: list[dict[str, Any]] | None = None, *, http_client: httpx.Client | None = None) -> None:
        self.companies = companies if companies is not None else load_companies(self.name)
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

    def board_url(self, token: str) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def parse_board(self, payload: Any, company: dict[str, Any]) -> Iterator[dict]:  # pragma: no cover
        raise NotImplementedError

    def fetch_jobs(self) -> Iterator[dict]:
        if not self.companies:
            logger.warning("%s: no companies with ats_type=%s in %s", self.name, self.name, COMPANIES_PATH)
            return
        for company in self.companies:
            url = self.board_url(company["board_token"])
            try:
                resp = self._client.get(url)
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as e:
                # One dead board shouldn't kill the run; record it and move on.
                logger.warning("%s: %s (%s) failed: %s", self.name, company["name"], url, e)
                self.failures.append(f"{company['name']}: {e}")
                continue
            n = 0
            for row in self.parse_board(payload, company):
                n += 1
                yield row
            logger.info("%s: %s -> %d postings", self.name, company["name"], n)
            time.sleep(POLITE_DELAY_S)
