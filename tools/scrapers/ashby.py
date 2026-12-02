"""Ashby public job board: GET api.ashbyhq.com/posting-api/job-board/{token}"""

from __future__ import annotations

from typing import Any, Iterator

from tools.scrapers.ats_common import BoardScraper, html_to_text, iso_to_date

API = "https://api.ashbyhq.com/posting-api/job-board/{token}"


def parse_job(job: dict[str, Any], company_name: str) -> dict:
    locs = [job.get("location") or ""]
    locs += [s.get("location") or "" for s in (job.get("secondaryLocations") or [])]
    if job.get("isRemote") and not any("remote" in l.lower() for l in locs):
        locs.append("Remote")
    jd = job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml"))
    if job.get("employmentType"):
        jd = f"Employment type: {job['employmentType']}\n\n{jd}"
    return {
        "title": (job.get("title") or "").strip(),
        "company": company_name,
        "location": "; ".join(l for l in locs if l),
        "application_url": job.get("jobUrl"),
        "jd_text": jd.strip(),
        "source": "ashby",
        "posting_date_text": iso_to_date(job.get("publishedAt")),
    }


class AshbyScraper(BoardScraper):
    name = "ashby"

    def board_url(self, token: str) -> str:
        return API.format(token=token)

    def parse_board(self, payload: Any, company: dict[str, Any]) -> Iterator[dict]:
        for job in payload.get("jobs") or []:
            if job.get("isListed") is False:
                continue
            yield parse_job(job, company["name"])
