"""tools/company_research.py: cache keys, TTL, validation, round trip."""

from __future__ import annotations

import re
from datetime import date

import pytest

from tools import company_research as cr

NOTES = {"website": "https://www.example.com",
         "summary": "Makes video-streaming software for broadcasters.",
         "facts": [{"fact": "Has an engineering office in Vancouver.", "source": "https://www.example.com/about"}]}


def test_round_trip_and_name_variants(tmp_path):
    cr.put("Arbutus Media Technologies Inc.", NOTES, today=date(2026, 12, 1), cache_dir=tmp_path)
    got = cr.get("arbutus media technologies", today=date(2026, 12, 2), cache_dir=tmp_path)  # suffix/case-insensitive
    assert got["summary"] == NOTES["summary"] and got["fetched_date"] == "2026-12-01"
    assert got["facts"][0]["source"] == "https://www.example.com/about"


def test_stale_entry_is_treated_as_missing(tmp_path):
    cr.put("Qualcomm", NOTES, today=date(2026, 1, 1), cache_dir=tmp_path)
    assert cr.get("Qualcomm", today=date(2026, 3, 1), cache_dir=tmp_path) is not None   # 59 days
    assert cr.get("Qualcomm", today=date(2026, 6, 1), cache_dir=tmp_path) is None       # 151 days
    assert cr.list_cached(today=date(2026, 6, 1), cache_dir=tmp_path)[0]["stale"]


def test_missing_entry(tmp_path):
    assert cr.get("Nobody Corp", cache_dir=tmp_path) is None


@pytest.mark.parametrize("bad,msg", [
    ({**NOTES, "facts": []}, "1-8"),
    ({**NOTES, "facts": [{"fact": "x", "source": "not a url"}]}, "http(s)"),
    ({**NOTES, "facts": [{"fact": "x", "source": "https://www.google.com/search?q=acme"}]}, "search-results"),
    ({**NOTES, "summary": ""}, "summary"),
    ({**NOTES, "facts": [{"fact": "y" * 301, "source": "https://a.com"}]}, "300"),
])
def test_validation_rejects(bad, msg, tmp_path):
    with pytest.raises(cr.ResearchError, match=re.escape(msg)):
        cr.put("Acme", bad, cache_dir=tmp_path)
    assert not list(tmp_path.glob("*.json"))
