"""Curated GitHub internship lists in the SimplifyJobs listings.json format.

One JSON file per repo, updated many times a day:
  raw.githubusercontent.com/<owner>/<repo>/<branch>/.github/scripts/listings.json
Used for SimplifyJobs/Summer2027-Internships (source "simplify") and
vanshb03/Summer2027-Internships (source "vansh", same format, adds Fall/Spring).

Entries carry company, title, locations, terms, sponsorship, active and
date_posted (epoch seconds) but no JD text; the agent fetches the JD for
the ones that pass the hard filter (see tools/fetch_jd.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

import httpx

from tools import hunt_filter
from tools.scrapers.ats_common import make_client

logger = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/{owner}/{repo}/{branch}/.github/scripts/listings.json"


@dataclass(frozen=True)
class ListRepo:
    owner: str
    repo: str
    branch: str
    source: str  # value written to jobs.source

    @property
    def url(self) -> str:
        return URL.format(owner=self.owner, repo=self.repo, branch=self.branch)


SIMPLIFY = ListRepo("SimplifyJobs", "Summer2027-Internships", "dev", "simplify")
VANSH = ListRepo("vanshb03", "Summer2027-Internships", "dev", "vansh")
DEFAULT_REPOS = (SIMPLIFY,)
LIST_NAMES = {"simplify": "Simplify", "vansh": "vanshb03 list"}
# Non-Canadian listings older than this are skipped (stale, or seen in earlier runs).
# Canadian listings are kept at any age while the list still marks them active:
# The candidate applies to almost anything in Canada, so an older open role is still worth it.
MAX_AGE_DAYS = 45
CANADA_REGIONS = {"vancouver", "toronto", "canada_remote", "canada_other"}


def is_canadian(locations: list[str]) -> bool:
    return any(hunt_filter.classify_region(loc or "") in CANADA_REGIONS for loc in locations)


def parse_listing(item: dict[str, Any], source: str = "simplify") -> dict:
    terms = [t for t in (item.get("terms") or []) if t and t != "N/A"]
    posted = item.get("date_posted")
    posted_iso = datetime.fromtimestamp(posted, tz=timezone.utc).date().isoformat() if posted else ""
    header = []
    if terms:
        header.append(f"Terms: {', '.join(terms)}")
    elif item.get("season"):
        header.append(f"Season: {item['season']}")
    if item.get("sponsorship"):
        header.append(f"Sponsorship (per {LIST_NAMES.get(source, source)}): {item['sponsorship']}")
    if item.get("category"):
        header.append(f"Category: {item['category']}")
    return {
        "title": (item.get("title") or "").strip(),
        "company": (item.get("company_name") or "").strip(),
        "location": "; ".join(item.get("locations") or []),
        "application_url": item.get("url"),
        # Not a real JD: a stub the agent replaces via tools/fetch_jd.py.
        "jd_text": "\n".join(header),
        "source": source,
        "posting_date_text": posted_iso,
    }


class SimplifyScraper:
    name = "simplify"

    def __init__(self, repos: tuple[ListRepo, ...] = DEFAULT_REPOS, *, http_client: httpx.Client | None = None,
                 max_age_days: int = MAX_AGE_DAYS) -> None:
        self.repos = repos
        self.max_age_days = max_age_days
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

    def iter_listings(self, items: list[dict[str, Any]], *, now: datetime | None = None,
                      source: str = "simplify") -> Iterator[dict]:
        cutoff = (now or datetime.now(timezone.utc)).timestamp() - self.max_age_days * 86400
        for item in items:
            if not item.get("active") or item.get("is_visible") is False:
                continue
            if not item.get("title") or not item.get("company_name"):
                continue
            if (item.get("date_posted") or 0) < cutoff and not is_canadian(item.get("locations") or []):
                continue
            yield parse_listing(item, source)

    def fetch_jobs(self) -> Iterator[dict]:
        for repo in self.repos:
            try:
                resp = self._client.get(repo.url)
                resp.raise_for_status()
                items = resp.json()
            except (httpx.HTTPError, ValueError) as e:
                logger.warning("%s: %s/%s failed: %s", repo.source, repo.owner, repo.repo, e)
                self.failures.append(f"{repo.owner}/{repo.repo}: {e}")
                continue
            n = 0
            for row in self.iter_listings(items, source=repo.source):
                n += 1
                yield row
            logger.info("%s: %s/%s -> %d active listings", repo.source, repo.owner, repo.repo, n)
