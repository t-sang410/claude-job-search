"""Offline parser tests for the Greenhouse / Lever / Ashby scrapers and the GitHub internship lists.

Fixtures were captured 2026-11-28 from the live public endpoints and trimmed.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from tools import normalize
from tools.scrapers import ashby, github_md, greenhouse, lever, simplify
from tools.scrapers.ats_common import html_to_text, load_companies

FIX = Path(__file__).resolve().parent.parent / "tools" / "scrapers" / "fixtures"
REQUIRED = {"title", "company", "location", "application_url", "jd_text", "source", "posting_date_text"}


def _load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _check_rows(rows, source):
    assert rows
    for r in rows:
        assert REQUIRED <= set(r)
        assert r["source"] == source
        assert r["title"] and r["company"]
        assert r["application_url"].startswith("https://")
        # posting_date_text must be something normalize can parse
        d, estimated = normalize.parse_posting_date(r["posting_date_text"])
        assert d is not None and not estimated
        normalize.normalize_row(r)  # must not raise


def test_greenhouse_parse():
    payload = _load("greenhouse_sample.json")
    rows = list(greenhouse.GreenhouseScraper(companies=[]).parse_board(payload, {"name": "Faire"}))
    _check_rows(rows, "greenhouse")
    assert all("<" not in r["jd_text"][:200] for r in rows), "HTML should be stripped"
    assert len(rows[0]["jd_text"]) > 200


def test_lever_parse():
    payload = _load("lever_sample.json")
    rows = list(lever.LeverScraper(companies=[]).parse_board(payload, {"name": "Palantir"}))
    _check_rows(rows, "lever")
    assert rows[0]["jd_text"].startswith("Commitment:")


def test_ashby_parse_includes_secondary_locations():
    payload = _load("ashby_sample.json")
    rows = list(ashby.AshbyScraper(companies=[]).parse_board(payload, {"name": "Cohere"}))
    _check_rows(rows, "ashby")
    assert "Vancouver" in rows[0]["location"]


def test_simplify_filters_inactive_and_old():
    items = _load("simplify_sample.json")
    s = simplify.SimplifyScraper(http_client=httpx.Client())
    now = datetime(2026, 11, 28, tzinfo=timezone.utc)
    rows = list(s.iter_listings(items, now=now))
    s.close()
    _check_rows(rows, "simplify")
    assert all(r["title"] != "" for r in rows)
    # inactive one dropped; HRT (posted Jul 2026) is older than 45 days
    assert not any("Hudson River" in r["company"] for r in rows)
    assert all("Sponsorship (per Simplify)" in r["jd_text"] for r in rows)
    # "N/A" terms are dropped rather than echoed into the stub
    assert all("N/A" not in r["jd_text"] for r in rows)


def test_old_canadian_listing_kept_old_us_listing_dropped():
    s = simplify.SimplifyScraper(http_client=httpx.Client())
    now = datetime(2026, 11, 28, tzinfo=timezone.utc)
    old = int(datetime(2026, 8, 1, tzinfo=timezone.utc).timestamp())  # ~120 days before `now`
    items = [
        {"active": True, "company_name": "Amazon", "title": "SDE Intern", "locations": ["Vancouver, BC, Canada"],
         "url": "https://a/1", "date_posted": old},
        {"active": True, "company_name": "HP", "title": "AI Intern", "locations": ["Vancouver, WA"],
         "url": "https://a/2", "date_posted": old},  # Washington State, not BC
        {"active": True, "company_name": "Stripe", "title": "SWE Intern", "locations": ["Seattle, WA"],
         "url": "https://a/3", "date_posted": old},
        {"active": False, "company_name": "Clio", "title": "Dev Co-op", "locations": ["Burnaby, BC"],
         "url": "https://a/4", "date_posted": old},
    ]
    rows = list(s.iter_listings(items, now=now))
    s.close()
    assert [r["company"] for r in rows] == ["Amazon"]


def test_vansh_list_parses_with_season_and_label():
    s = simplify.SimplifyScraper(repos=(simplify.VANSH,), http_client=httpx.Client())
    now = datetime(2026, 11, 28, tzinfo=timezone.utc)
    rows = list(s.iter_listings(_load("vansh_sample.json"), now=now, source="vansh"))
    s.close()
    _check_rows(rows, "vansh")
    by = {r["company"]: r for r in rows}
    assert set(by) == {"Qualcomm", "Databricks"}  # inactive dropped; old Vancouver listing kept
    assert "Season: Summer 2027" in by["Qualcomm"]["jd_text"]
    assert "Sponsorship (per vanshb03 list)" in by["Databricks"]["jd_text"]
    assert simplify.VANSH.url.startswith("https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/")


def test_negarprh_table_parse():
    md = (FIX / "negarprh_sample.md").read_text(encoding="utf-8")
    rows = github_md.parse_table(md)
    _check_rows(rows, "negarprh")
    assert [(r["company"], r["title"]) for r in rows] == [
        ("Roblox", "Software Engineer Intern, Engine (Summer 2027)"),
        ("Roblox", "Data Science Intern (Summer 2027)"),          # ↳ = same company
        ("Global Relay", "Java Developer Co-op (Winter 2027)"),    # leading-space row
    ]  # Closed🔒 row skipped; archive section after the next heading ignored
    assert rows[0]["application_url"] == "https://careers.roblox.com/jobs/8386080"  # link behind the badge
    assert rows[0]["posting_date_text"] == "2026-11-18"


def test_negarprh_layout_change_is_a_failure_not_zero_rows():
    with pytest.raises(github_md.TableFormatError):
        github_md.parse_table("# Some other README\n\nNo table here.\n")

    def handler(request):
        return httpx.Response(200, text="# Renamed\n\n| A | B |\n|---|---|\n")
    s = github_md.GithubTableScraper(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert list(s.fetch_jobs()) == []
    assert s.failures and "negarprh" in s.failures[0]


def test_board_scraper_survives_dead_board():
    def handler(request):
        if "dead" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(200, json={"jobs": _load("greenhouse_sample.json")["jobs"][:1]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    s = greenhouse.GreenhouseScraper(
        companies=[{"name": "Dead", "board_token": "dead"}, {"name": "Faire", "board_token": "faire"}],
        http_client=client,
    )
    import tools.scrapers.ats_common as ac
    ac.POLITE_DELAY_S = 0
    rows = list(s.fetch_jobs())
    assert len(rows) == 1 and rows[0]["company"] == "Faire"
    assert s.failures and s.failures[0].startswith("Dead")


def test_html_to_text_unescapes():
    assert html_to_text("&lt;p&gt;Hello &amp;amp; bye&lt;/p&gt;") == "Hello & bye"


def test_load_companies_filters_by_ats(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        "companies:\n"
        "  - {name: A, ats_type: greenhouse, board_token: a}\n"
        "  - {name: B, ats_type: lever, board_token: b}\n"
        "  - {name: C, ats_type: greenhouse}\n"
    )
    assert [c["name"] for c in load_companies("greenhouse", p)] == ["A"]
    assert len(load_companies(None, p)) == 3


def test_europe_list_parses_active_rows_at_any_age():
    from tools.scrapers import europe
    payload = _load("europe_sample.json")
    rows = list(europe.iter_listings(payload))
    assert rows and all(r["source"] == "europe" for r in rows)
    for r in rows:
        assert REQUIRED <= set(r) and r["application_url"].startswith("https://")
        normalize.normalize_row(r)
    by = {(r["company"], r["title"]) for r in rows}
    assert ("Amazon", "2027 Software Dev Engineer Intern") in by           # posted May, still active: kept
    assert not any("Amazon Robotics" in t for _, t in by)                   # inactive: dropped
    ibm = next(r for r in rows if r["company"] == "IBM")
    assert ibm["posting_date_text"]                                         # no `posted` -> first_seen
    assert all("Category:" in r["jd_text"] for r in rows)
    # an explicit age cutoff still works
    from datetime import date
    assert len(list(europe.iter_listings(payload, today=date(2026, 12, 1), max_age_days=45))) < len(rows)


def test_europe_list_format_change_is_a_failure():
    from tools.scrapers import europe
    with pytest.raises(europe.EuropeFormatError):
        list(europe.iter_listings([{"title": "x"}]))

    def handler(request):
        return httpx.Response(200, json={"listings": []})
    s = europe.EuropeScraper(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert list(s.fetch_jobs()) == []
    assert s.failures and "Europe" in s.failures[0]
