"""Lever public postings: GET api.lever.co/v0/postings/{token}?mode=json"""

from __future__ import annotations

from typing import Any, Iterator

from tools.scrapers.ats_common import BoardScraper, html_to_text, ms_to_iso_date

API = "https://api.lever.co/v0/postings/{token}?mode=json"


def parse_job(job: dict[str, Any], company_name: str) -> dict:
    cats = job.get("categories") or {}
    locs = cats.get("allLocations") or ([cats["location"]] if cats.get("location") else [])
    if job.get("workplaceType") == "remote" and not any("remote" in l.lower() for l in locs):
        locs = locs + ["Remote"]
    parts = [job.get("openingPlain") or "", job.get("descriptionPlain") or ""]
    for lst in job.get("lists") or []:
        parts.append(lst.get("text") or "")
        parts.append(html_to_text(lst.get("content")))
    parts.append(job.get("additionalPlain") or "")
    jd = "\n\n".join(p.strip() for p in parts if p and p.strip())
    if cats.get("commitment"):
        jd = f"Commitment: {cats['commitment']}\n\n{jd}"
    return {
        "title": (job.get("text") or "").strip(),
        "company": company_name,
        "location": "; ".join(locs),
        "application_url": job.get("hostedUrl"),
        "jd_text": jd,
        "source": "lever",
        "posting_date_text": ms_to_iso_date(job.get("createdAt")),
    }


class LeverScraper(BoardScraper):
    name = "lever"

    def board_url(self, token: str) -> str:
        return API.format(token=token)

    def parse_board(self, payload: Any, company: dict[str, Any]) -> Iterator[dict]:
        for job in payload or []:
            yield parse_job(job, company["name"])
