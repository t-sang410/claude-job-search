"""Big-tech internships in Europe: Emjumaev/FAANG-2027-Internships-Tracker-Europe.

The repo's GitHub Action reads ~35 companies' careers APIs every 6 hours and writes
  raw.githubusercontent.com/Emjumaev/FAANG-2027-Internships-Tracker-Europe/main/data/jobs.json
as {"updated_at": ..., "jobs": {<key>: {company, title, locations, url, posted,
first_seen, last_seen, active, category, degrees, external_id}}}.

Like the other GitHub lists there is no JD text; the agent fetches it for the
rows that pass the hard filter. Source name: "europe".
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Iterator

import httpx

from tools.scrapers.ats_common import make_client

logger = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/Emjumaev/FAANG-2027-Internships-Tracker-Europe/main/data/jobs.json"
SOURCE = "europe"
# No age cutoff by default (unlike Simplify's 45 days): the tracker re-checks every role
# against the company's careers API every 6 hours, so `active` is reliable, and big-tech
# Europe roles are often posted months early (Amazon Dublin 2027 SDE: posted May, still open).
MAX_AGE_DAYS: int | None = None


class EuropeFormatError(ValueError):
    pass


def _posted(item: dict[str, Any]) -> str:
    return (item.get("posted") or item.get("first_seen") or "")[:10]


def parse_listing(item: dict[str, Any]) -> dict:
    header = ["Listed on Emjumaev/FAANG-2027-Internships-Tracker-Europe (big tech, Europe)"]
    if item.get("category"):
        header.append(f"Category: {item['category']}")
    if item.get("degrees"):
        header.append(f"Degree named in title: {', '.join(item['degrees'])}")
    return {
        "title": (item.get("title") or "").strip(),
        "company": (item.get("company") or "").strip(),
        "location": "; ".join(item.get("locations") or []),
        "application_url": item.get("url"),
        "jd_text": "\n".join(header),  # stub; the agent fetches the real JD
        "source": SOURCE,
        "posting_date_text": _posted(item),
    }


def iter_listings(payload: dict[str, Any], *, today: date | None = None,
                  max_age_days: int | None = MAX_AGE_DAYS) -> Iterator[dict]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, dict):
        raise EuropeFormatError("expected {'jobs': {...}} in jobs.json; the list's format changed")
    today = today or datetime.now(timezone.utc).date()
    for item in jobs.values():
        if not item.get("active") or not item.get("title") or not item.get("company") or not item.get("url"):
            continue
        posted = _posted(item)
        try:
            if max_age_days is not None and posted and (today - date.fromisoformat(posted)).days > max_age_days:
                continue
        except ValueError:
            pass
        yield parse_listing(item)


class EuropeScraper:
    name = SOURCE

    def __init__(self, *, http_client: httpx.Client | None = None, max_age_days: int | None = MAX_AGE_DAYS) -> None:
        self.max_age_days = max_age_days
        self._owns_client = http_client is None
        self._client = http_client or make_client()
        self.failures: list[str] = []

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch_jobs(self) -> Iterator[dict]:
        try:
            resp = self._client.get(URL)
            resp.raise_for_status()
            rows = list(iter_listings(resp.json(), max_age_days=self.max_age_days))
        except (httpx.HTTPError, ValueError) as e:  # EuropeFormatError is a ValueError
            logger.warning("europe list failed: %s", e)
            self.failures.append(f"Emjumaev/FAANG-2027-Internships-Tracker-Europe: {e}")
            return
        logger.info("europe: %d active listings", len(rows))
        yield from rows
