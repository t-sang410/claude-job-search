"""Greenhouse public job board: GET boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"""

from __future__ import annotations

from typing import Any, Iterator

from tools.scrapers.ats_common import BoardScraper, html_to_text, iso_to_date

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"


def parse_job(job: dict[str, Any], company_name: str) -> dict:
    offices = [o.get("name") for o in (job.get("offices") or []) if o.get("name")]
    loc = (job.get("location") or {}).get("name") or ""
    location = loc if loc else "; ".join(offices)
    return {
        "title": (job.get("title") or "").strip(),
        "company": company_name,
        "location": location.strip(),
        "application_url": job.get("absolute_url"),
        "jd_text": html_to_text(job.get("content")),
        "source": "greenhouse",
        "posting_date_text": iso_to_date(job.get("first_published") or job.get("updated_at")),
        "deadline_text": job.get("application_deadline") or None,
    }


class GreenhouseScraper(BoardScraper):
    name = "greenhouse"

    def board_url(self, token: str) -> str:
        return API.format(token=token)

    def parse_board(self, payload: Any, company: dict[str, Any]) -> Iterator[dict]:
        for job in payload.get("jobs") or []:
            yield parse_job(job, company["name"])
