"""Deterministic hard filter for the daily hunt (config/hunt.yaml).

Decides only what is clearly out: wrong kind of role, past term, wrong place
for the company's tier, or an eligibility line the candidate can't meet. The agent makes
the real apply/skip call on everything that passes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from tools.scrapers.ats_common import load_companies

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "hunt.yaml"
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# Abbreviations whose full stops must not end a sentence ("U.S. citizen", "e.g.", "Acme Inc. requires").
_ABBREV = re.compile(r"\b(?:[A-Za-z]\.){2,}|\b(?:Inc|Ltd|Co|Corp|Jr|Sr|Dr|Mr|Mrs|Ms|St|vs|etc|No)\.")
_DOT = "\u2024"  # one-dot leader, a stand-in for the masked full stops
_NAME_NOISE = re.compile(r"[^a-z0-9]+")
_NAME_SUFFIX = re.compile(r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|group|holdings|technologies|technology|labs)\b")


@dataclass
class Verdict:
    passed: bool
    reason: str
    region: str
    tier: str | None


def _c(p: str) -> re.Pattern:
    return re.compile(p, re.IGNORECASE)


@lru_cache(maxsize=4)
def load_config(path: str | None = None) -> dict[str, Any]:
    with Path(path or CONFIG_PATH).open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["_student"] = _c(cfg["student_title"])
    cfg["_tech"] = [_c(p) for p in cfg["tech_title"]]
    cfg["_reject"] = [_c(p) for p in cfg["reject_title"]]
    cfg["_past"] = _c(cfg["past_terms"])
    cfg["_current"] = _c(cfg["current_terms"])
    cfg["_cit"] = _c(cfg["citizenship_required"])
    cfg["_req"] = _c(cfg["requirement_words"])
    cfg["_cit_except"] = _c(cfg["citizenship_exceptions"])
    cfg["_export"] = _c(cfg["export_control"])
    cfg["_export_skill"] = _c(cfg["export_control_skill"])
    cfg["_cit_field"] = _c(cfg["citizenship_field"])
    cfg["_cit_field_blocks"] = _c(cfg["citizenship_field_blocks"])
    cfg["_subsidy"] = _c(cfg["subsidy_programs"])
    cfg["_subsidy_hedge"] = _c(cfg["subsidy_hedges"])
    cfg["_nosponsor"] = [_c(p) for p in cfg["no_sponsorship"]]
    cfg["_sponsor"] = [_c(p) for p in cfg["sponsorship_offered"]]
    cfg["_regions"] = {k: _c(v) for k, v in cfg["regions"].items()}
    return cfg


def norm_company(name: str) -> str:
    s = (name or "").lower().replace("&", " and ")
    s = _NAME_SUFFIX.sub(" ", s)
    return _NAME_NOISE.sub("", s)


@lru_cache(maxsize=1)
def _tier_index() -> dict[str, str]:
    idx: dict[str, str] = {}
    for c in load_companies():
        tier = c.get("tier")
        if not tier:
            continue
        for n in [c["name"], *(c.get("aliases") or [])]:
            idx[norm_company(n)] = tier
    return idx


def company_tier(name: str, index: dict[str, str] | None = None) -> str | None:
    return (index if index is not None else _tier_index()).get(norm_company(name))


# Sources where every posting is a co-op / student role, whatever the title says.
STUDENT_BOARDS = {"scope"}


def title_check(title: str, cfg: dict | None = None, *, student_board: bool = False) -> str | None:
    """Return a reject reason, or None if the title looks like a tech internship.

    student_board: the posting comes from a co-op board (SCOPE), where every role is a
    student role even when the title is just "Software Developer"."""
    cfg = cfg or load_config()
    if not student_board and not cfg["_student"].search(title):
        return "not_internship"
    for p in cfg["_reject"]:
        if p.search(title):
            return "title_rejected"
    if not any(p.search(title) for p in cfg["_tech"]):
        return "not_technical"
    return None


def classify_region(location: str, cfg: dict | None = None) -> str:
    cfg = cfg or load_config()
    order = cfg["region_order"]
    found: set[str] = set()
    parts = [p.strip() for p in re.split(r"[;|/]", location or "") if p.strip()] or [""]
    for part in parts:
        for region, pat in cfg["_regions"].items():
            if pat.search(part):
                found.add(region)
                break
        else:
            if part:
                found.add("other")
    if not found:
        return "remote_unspecified" if not location else "other"
    return min(found, key=order.index)


def _sentences(text: str) -> list[str]:
    masked = _ABBREV.sub(lambda m: m.group(0).replace(".", _DOT), text or "")
    return [s.replace(_DOT, ".") for s in _SENT_SPLIT.split(masked) if s.strip()]


def citizenship_block(text: str, cfg: dict | None = None) -> str | None:
    cfg = cfg or load_config()
    for m in cfg["_cit_field"].finditer(text or ""):
        value = m.group(1)
        if cfg["_cit_field_blocks"].search(value) and not cfg["_cit_except"].search(value):
            return m.group(0).strip()[:200]
    for s in _sentences(text):
        if cfg["_cit"].search(s) and cfg["_req"].search(s) and not cfg["_cit_except"].search(s):
            return s.strip()[:200]
        if cfg["_export"].search(s) and cfg["_req"].search(s) and not cfg["_export_skill"].search(s):
            return s.strip()[:200]
    return None


def subsidy_block(text: str, cfg: dict | None = None) -> str | None:
    """A wage-subsidy program that funds only citizens / PRs (SWPP, DigiBC, Canada Summer Jobs...)."""
    cfg = cfg or load_config()
    for s in _sentences(text):
        if cfg["_subsidy"].search(s) and not cfg["_subsidy_hedge"].search(s):
            return s.strip()[:200]
    return None


def no_sponsorship(text: str, cfg: dict | None = None) -> str | None:
    cfg = cfg or load_config()
    for p in cfg["_nosponsor"]:
        m = p.search(text or "")
        if m:
            return m.group(0)[:200]
    return None


def offers_sponsorship(text: str, cfg: dict | None = None) -> bool:
    cfg = cfg or load_config()
    return any(p.search(text or "") for p in cfg["_sponsor"])


def evaluate(row: dict[str, Any], *, cfg: dict | None = None, tiers: dict[str, str] | None = None) -> Verdict:
    cfg = cfg or load_config()
    title = row.get("title") or ""
    jd = row.get("jd_text") or ""
    text = f"{title}\n{jd}"
    region = classify_region(row.get("location") or "", cfg)
    tier = company_tier(row.get("company") or "", tiers)

    reason = title_check(title, cfg, student_board=row.get("source") in STUDENT_BOARDS)
    if reason:
        return Verdict(False, reason, region, tier)

    if cfg["_past"].search(text) and not cfg["_current"].search(text):
        return Verdict(False, "past_term", region, tier)

    cit = citizenship_block(text, cfg)
    if cit:
        return Verdict(False, f"citizenship_required: {cit}", region, tier)
    sub = subsidy_block(text, cfg)
    if sub:
        return Verdict(False, f"subsidy_program (citizens/PR only): {sub}", region, tier)

    rule = cfg["rules"].get(region, "top_or_sponsored_known")
    if region not in ("vancouver", "toronto", "canada_remote", "canada_other", "hk"):
        ns = no_sponsorship(text, cfg)
        if ns:
            return Verdict(False, f"no_sponsorship: {ns}", region, tier)

    if row.get("source") in STUDENT_BOARDS:
        rule = "any"  # SCOPE employers recruit UBC co-op students; see config/hunt.yaml rules
    if rule == "any":
        ok = True
    elif rule == "top_or_sponsored_known":
        ok = tier == "top" or (tier in ("known", "local") and offers_sponsorship(text, cfg))
    else:
        ok = tier in rule
    if not ok:
        return Verdict(False, f"tier_rule: region={region} tier={tier or 'unlisted'}", region, tier)
    return Verdict(True, "passed", region, tier)
