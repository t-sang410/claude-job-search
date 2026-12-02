"""Per-company research cache for cover letters.

One JSON file per company in .tmp/company_research/<normalized name>.json, reused by
every package for that company until it goes stale (90 days). The agent researches a
company once (its own website, verified pages only), stores a few facts with their
source URLs, and later letters for the same company reuse them instead of searching
again. Qualcomm alone had 19 queued applies when this was added.

  python -m tools.company_research get "Qualcomm"          # exit 0 + JSON if fresh; 3 if missing/stale
  python -m tools.company_research put "Qualcomm" notes.json
  python -m tools.company_research list

notes.json (written by the agent):
  {"website": "https://www.qualcomm.com",
   "summary": "One or two sentences in the candidate's own words: what the company does.",
   "facts": [{"fact": "A specific, checkable fact (product, office, team, recent launch).",
              "source": "https://<the company's own page or a reputable news page>"}],
   "team_notes": "optional: what the hiring team / division works on",
   "unverified": ["optional: things seen but not confirmed on a fetched page; never use in a letter"]}

Rules enforced on put: 1-8 facts, every fact has an http(s) source, sources are not
search-result pages, no fact over 300 characters. `fetched_date` is set to today.
Company facts are public; never store posting text here (SCOPE postings are confidential).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from tools.hunt_filter import norm_company

CACHE_DIR = Path(__file__).resolve().parent.parent / ".tmp" / "company_research"
TTL_DAYS = 90
MAX_FACTS = 8
_SEARCH_PAGE = re.compile(r"(google\.[a-z.]+/search|bing\.com/search|duckduckgo\.com|search\.yahoo\.com)", re.I)


class ResearchError(ValueError):
    pass


def path_for(company: str, cache_dir: Path = CACHE_DIR) -> Path:
    key = norm_company(company)
    if not key:
        raise ResearchError(f"can't make a cache key from company name {company!r}")
    return cache_dir / f"{key}.json"


def get(company: str, *, today: date | None = None, cache_dir: Path = CACHE_DIR) -> dict | None:
    """The cached research if it exists and is younger than TTL_DAYS, else None."""
    p = path_for(company, cache_dir)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    fetched = date.fromisoformat(data.get("fetched_date", "1970-01-01"))
    if (today or date.today()) - fetched > timedelta(days=TTL_DAYS):
        return None
    return data


def validate(notes: dict) -> list[str]:
    errors = []
    facts = notes.get("facts")
    if not isinstance(facts, list) or not 1 <= len(facts) <= MAX_FACTS:
        errors.append(f"facts must be a list of 1-{MAX_FACTS} items")
        facts = facts if isinstance(facts, list) else []
    for i, f in enumerate(facts):
        if not isinstance(f, dict) or not str(f.get("fact") or "").strip():
            errors.append(f"facts[{i}] needs a non-empty 'fact'")
            continue
        src = str(f.get("source") or "")
        if not re.match(r"https?://\S+$", src):
            errors.append(f"facts[{i}] needs an http(s) 'source' URL")
        elif _SEARCH_PAGE.search(src):
            errors.append(f"facts[{i}] source is a search-results page; cite the page itself")
        if len(f["fact"]) > 300:
            errors.append(f"facts[{i}] is over 300 characters; keep facts short")
    if not str(notes.get("summary") or "").strip():
        errors.append("summary is required")
    return errors


def put(company: str, notes: dict, *, today: date | None = None, cache_dir: Path = CACHE_DIR) -> Path:
    errors = validate(notes)
    if errors:
        raise ResearchError("; ".join(errors))
    data = {"company": company, "fetched_date": (today or date.today()).isoformat(),
            "website": notes.get("website", ""), "summary": notes["summary"].strip(),
            "facts": [{"fact": f["fact"].strip(), "source": f["source"].strip()} for f in notes["facts"]],
            "team_notes": (notes.get("team_notes") or "").strip(),
            "unverified": list(notes.get("unverified") or [])}
    p = path_for(company, cache_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def list_cached(*, today: date | None = None, cache_dir: Path = CACHE_DIR) -> list[dict]:
    out = []
    for p in sorted(cache_dir.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        age = ((today or date.today()) - date.fromisoformat(d.get("fetched_date", "1970-01-01"))).days
        out.append({"company": d.get("company"), "fetched_date": d.get("fetched_date"),
                    "facts": len(d.get("facts", [])), "stale": age > TTL_DAYS})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("company")
    pu = sub.add_parser("put")
    pu.add_argument("company")
    pu.add_argument("file", type=Path)
    sub.add_parser("list")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "get":
            data = get(args.company)
            if data is None:
                print(json.dumps({"company": args.company, "cached": False,
                                  "hint": "research it, then: python -m tools.company_research put"}))
                return 3
            print(json.dumps(data, indent=1, ensure_ascii=False))
        elif args.cmd == "put":
            p = put(args.company, json.loads(args.file.read_text(encoding="utf-8")))
            print(json.dumps({"saved": str(p)}))
        else:
            print(json.dumps(list_cached(), indent=1, ensure_ascii=False))
    except (ResearchError, json.JSONDecodeError, OSError) as e:
        print(f"company_research: error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
