"""Daily hunt discovery: scrape every source, hard-filter, dedupe, queue for the agent.

CLI:
  python -m tools.hunt discover                 # default sources (all but jobsdb) -> SQLite -> candidates JSON
  python -m tools.hunt discover --sources greenhouse,simplify,vansh,negarprh,europe --dry-run
  python -m tools.hunt refilter                 # re-run the hard filter on stored rows (after editing config/hunt.yaml)

Decision lifecycle (jobs.decision):
  filtered  -> failed the hard filter (reason in decision_reason)
  pending   -> passed; waiting for the agent's apply/skip call
  apply     -> agent says build a package (queue)
  skip      -> agent said no
  built / build_failed
The agent reads/writes these through tools/decide.py.
"""

from __future__ import annotations

import argparse
import json
import importlib.util
import logging
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from tools import db, hunt_filter, level, normalize

OUT_DIR = Path(__file__).resolve().parent.parent / ".tmp" / "hunt"
JD_CHAR_LIMIT = 8000
# When the same role shows up from several sources, keep the one with a real JD.
SOURCE_PREFERENCE = {"scope": -1, "greenhouse": 0, "lever": 0, "ashby": 0, "jobsdb": 1, "simplify": 2, "vansh": 2, "negarprh": 2, "europe": 2}
# Curated GitHub lists: rows carry no JD, so the agent fetches it before deciding.
LIST_SOURCES = {"simplify", "vansh", "negarprh", "europe"}
# JobsDB (Hong Kong) is a private add-on, left out of the public repo (.publicignore):
# offered only when its scraper module is present.
_HAS_JOBSDB = importlib.util.find_spec("tools.scrapers.jobsdb") is not None  # add-on
ALL_SOURCES = ("greenhouse", "lever", "ashby", "simplify", "vansh", "negarprh", "europe") + (
    ("jobsdb",) if _HAS_JOBSDB else ())
# What `discover` runs when --sources isn't given. JobsDB is left out: hk.jobsdb.com has
# answered every request with 403 since 2026-11-28 (a site-level block; never work around it).
# Run it by hand with --sources jobsdb to check whether the block has lifted.
DEFAULT_SOURCES = tuple(s for s in ALL_SOURCES if s != "jobsdb")

log = logging.getLogger("hunt")


def _make_scraper(name: str):
    if name == "greenhouse":
        from tools.scrapers.greenhouse import GreenhouseScraper
        return GreenhouseScraper()
    if name == "lever":
        from tools.scrapers.lever import LeverScraper
        return LeverScraper()
    if name == "ashby":
        from tools.scrapers.ashby import AshbyScraper
        return AshbyScraper()
    if name in ("simplify", "vansh"):
        from tools.scrapers.simplify import SIMPLIFY, VANSH, SimplifyScraper
        return SimplifyScraper(repos=(SIMPLIFY if name == "simplify" else VANSH,))
    if name == "negarprh":
        from tools.scrapers.github_md import NEGARPRH, GithubTableScraper
        return GithubTableScraper(lists=(NEGARPRH,))
    if name == "europe":
        from tools.scrapers.europe import EuropeScraper
        return EuropeScraper()
    if name == "jobsdb" and _HAS_JOBSDB:
        from tools.scrapers.jobsdb import JobsDBScraper  # add-on
        return JobsDBScraper()
    raise SystemExit(f"unknown source {name!r}; available: {', '.join(ALL_SOURCES)}")


def _apply_verdict(conn, upsert_key: str, v: hunt_filter.Verdict) -> None:
    """Write the hard-filter verdict. Never touches rows the agent already decided on."""
    decision = "pending" if v.passed else "filtered"
    conn.execute(
        """UPDATE jobs SET decision=?, decision_reason=?, region=?, company_tier=?,
                          is_relevant=?, filter_reason=?
           WHERE upsert_key=? AND (decision IS NULL OR decision IN ('filtered','pending'))""",
        (decision, None if v.passed else v.reason, v.region, v.tier,
         1 if v.passed else 0, None if v.passed else v.reason, upsert_key),
    )


def process_raw(conn, raw: dict, counts: Counter, *, dry_run: bool = False) -> None:
    """One scraped row: cheap title gate, normalize, filter, upsert, verdict."""
    title = raw.get("title") or ""
    if hunt_filter.title_check(title, student_board=raw.get("source") in hunt_filter.STUDENT_BOARDS) is not None:
        counts["title_gate"] += 1
        return  # not stored at all: keeps the DB to internship-shaped rows
    row = normalize.normalize_row(raw)
    level.apply_level(row)
    v = hunt_filter.evaluate(row)
    row["is_relevant"] = 1 if v.passed else 0
    row["filter_reason"] = None if v.passed else v.reason
    counts["passed" if v.passed else "filtered:" + v.reason.split(":")[0]] += 1
    if dry_run:
        if v.passed:
            log.info("[pass] %s | %s | %s (%s/%s)", row["company"], row["title"], row["location"], v.region, v.tier)
        return
    result = db.upsert_job(conn, row)
    counts["db_" + result] += 1
    if result == "kept":
        # The stored row kept its real JD; judge that, not the stub (citizenship lines live there).
        stored = conn.execute("SELECT * FROM jobs WHERE upsert_key=?", (row["upsert_key"],)).fetchone()
        v = hunt_filter.evaluate(dict(stored))
    _apply_verdict(conn, row["upsert_key"], v)


_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)")
# Student-role words lists add and co-op boards leave out ("Software Developer" on SCOPE
# vs "Software Developer Co-op (Winter 2027)" on a GitHub list). Applied after normalize_title.
_STUDENT_NOISE = re.compile(r"\b(co op|coop|student|work term|placement|winter|fall|spring|autumn|term|\d+ months?)\b")
_GEO = re.compile(r"\b(canada|usa|us|uk|remote|vancouver|toronto|new york|nyc)\b", re.I)
# Bilingual titles ("Stagiaire en développement de logiciels / Software Developer Intern"):
# keep the English half so they match the English-only copy from another source.
_FRENCH = re.compile(r"\b(stagiaire|stage|d[ée]veloppe\w*|ing[ée]nieur\w*|analyste|apprenti\w*|[ée]t[ée]|hiver|automne)\b", re.I)


def _english_part(title: str) -> str:
    parts = [p.strip() for p in re.split(r"\s+/\s+", title or "") if p.strip()]
    if len(parts) > 1 and any(_FRENCH.search(p) for p in parts):
        english = [p for p in parts if not _FRENCH.search(p)]
        if english:
            return english[-1]
    return title or ""


def dedupe_key(company: str, title: str) -> tuple[str, str]:
    """Company + title with bracketed tags, term/level/student noise and place names removed,
    so '[Summer 2027 Canada] SWE Intern, Engine' == 'SWE Intern - Engine' and
    'Software Developer Co-op' == 'Software Developer'."""
    t = normalize.normalize_title(_GEO.sub(" ", _TAGS.sub(" ", _english_part(title))))
    t = " ".join(_STUDENT_NOISE.sub(" ", t).split())
    return hunt_filter.norm_company(company), t


def dedupe_pending(conn) -> int:
    """Collapse cross-source duplicates (same company + normalized title + region).

    Region is part of the key so the same title in two places stays two roles
    (Amazon's Vancouver SDE intern is not a duplicate of its Cupertino one).

    A pending row that duplicates any non-filtered row is marked skip, keeping
    the copy that has the best source (a real JD beats a list stub) or was
    decided on first. SCOPE (UBC co-op) copies win over every other source:
    - list copy already built or being built -> the SCOPE row is skipped (no second package);
    - list copy skipped by the agent         -> the SCOPE row is skipped too (same judgment);
    - list copy pending or queued (apply)    -> the list copy is skipped and the SCOPE row
      takes over, inheriting an apply decision and variant if there was one.
    Returns the number of rows this call marked skip.
    """
    rows = conn.execute(
        """SELECT id, company, title, region, source, decision, decision_reason, variant, first_seen_date
           FROM jobs WHERE decision IN ('pending','apply','building','skip','built','build_failed')"""
    ).fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        key = (*dedupe_key(r["company"], r["title"]), r["region"])
        groups.setdefault(key, []).append(r)

    def skip(jid: int, reason: str) -> None:
        conn.execute("UPDATE jobs SET decision='skip', decision_reason=?, decided_at=? WHERE id=?",
                     (reason, db.now_iso(), jid))

    n = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        scope = [m for m in members if m["source"] == "scope" and m["decision"] == "pending"]
        if scope:
            keeper = scope[0]
            done = [m for m in members if m["decision"] in ("built", "building", "build_failed")]
            judged = [m for m in members if m["decision"] == "skip"
                      and not (m["decision_reason"] or "").startswith("duplicate of #")]
            if done:
                skip(keeper["id"], f"duplicate of #{done[0]['id']} (already built from {done[0]['source']})")
                n += 1
                for m in scope[1:]:
                    skip(m["id"], f"duplicate of #{done[0]['id']}")
                    n += 1
                continue
            if judged:
                for m in scope:
                    skip(m["id"], f"duplicate of #{judged[0]['id']} (skipped there: {judged[0]['decision_reason']})")
                    n += 1
                continue
            queued = [m for m in members if m["decision"] == "apply"]
            for m in members:
                if m["id"] != keeper["id"] and m["decision"] in ("pending", "apply"):
                    skip(m["id"], f"duplicate of #{keeper['id']} (SCOPE copy kept)")
                    n += 1
            if queued:
                q = queued[0]
                conn.execute(
                    "UPDATE jobs SET decision='apply', variant=?, decision_reason=?, decided_at=? WHERE id=?",
                    (q["variant"], f"from #{q['id']}: {q['decision_reason'] or ''}".strip(), db.now_iso(), keeper["id"]),
                )
            continue
        # A row this function skipped as a duplicate is not a decision; letting it win would
        # skip its own keeper on the next run and lose the role entirely.
        decided = [m for m in members if m["decision"] != "pending"
                   and not (m["decision"] == "skip" and (m["decision_reason"] or "").startswith("duplicate of #"))]
        if decided:
            keeper = decided[0]
        else:
            keeper = min(members, key=lambda m: (SOURCE_PREFERENCE.get(m["source"], 9), m["first_seen_date"], m["id"]))
        for m in members:
            if m["id"] != keeper["id"] and m["decision"] == "pending":
                skip(m["id"], f"duplicate of #{keeper['id']}")
                n += 1
    return n


def export_candidates(conn, out_dir: Path = OUT_DIR) -> tuple[Path, int]:
    rows = conn.execute(
        """SELECT id, company, title, location, region, company_tier, source, application_url,
                  posting_date, deadline, first_seen_date, jd_text
           FROM jobs WHERE decision='pending'
           ORDER BY CASE region WHEN 'vancouver' THEN 0 WHEN 'toronto' THEN 1 WHEN 'canada_remote' THEN 2
                                WHEN 'canada_other' THEN 3 WHEN 'hk' THEN 4 ELSE 5 END,
                    posting_date DESC"""
    ).fetchall()
    # Same company + title already decided in another region: may be a separate role
    # (Amazon SDE in Vancouver vs Cupertino) or the same multi-city posting described
    # differently by another list. The agent checks before building a second package.
    decided: dict[tuple, list] = {}
    for x in conn.execute("""SELECT id, company, title, region, decision FROM jobs
                             WHERE decision IN ('apply','built','build_failed','skip')
                               AND (decision_reason IS NULL OR decision_reason NOT LIKE 'duplicate of #%')"""):
        decided.setdefault(dedupe_key(x["company"], x["title"]), []).append(
            {"id": x["id"], "region": x["region"], "decision": x["decision"]})
    # Copies merged into a row by dedupe (same company + title + region, e.g. Stripe's Dublin
    # and London intern roles) keep their own location; show them so the agent sees every city.
    merged: dict[int, set] = {}
    for x in conn.execute("""SELECT decision_reason, location FROM jobs
                             WHERE decision='skip' AND decision_reason LIKE 'duplicate of #%'"""):
        m = re.match(r"duplicate of #(\d+)", x["decision_reason"])
        if m and x["location"]:
            merged.setdefault(int(m.group(1)), set()).add(x["location"])
    out = []
    for r in rows:
        d = dict(r)
        d["same_role_elsewhere"] = [x for x in decided.get(dedupe_key(d["company"], d["title"]), [])
                                    if x["region"] != d["region"]]
        d["also_listed_in"] = sorted(merged.get(d["id"], set()) - {d["location"]})
        jd = d.pop("jd_text") or ""
        d["jd_is_stub"] = d["source"] in LIST_SOURCES and len(jd) < 400
        d["jd_text"] = jd[:JD_CHAR_LIMIT] + ("\n…[truncated]" if len(jd) > JD_CHAR_LIMIT else "")
        out.append(d)
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"candidates_{ts}.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return path, len(out)


def discover(sources: list[str], *, dry_run: bool = False) -> dict:
    db.migrate()
    conn = db.connect()
    counts: Counter = Counter()
    failures: dict[str, list[str]] = {}
    try:
        for name in sources:
            scraper = _make_scraper(name)
            run_id = None if dry_run else db.start_run(conn, f"hunt:{name}")
            found = errors = 0
            last_error = None
            status = "success"
            try:
                for raw in scraper.fetch_jobs():
                    found += 1
                    try:
                        process_raw(conn, raw, counts, dry_run=dry_run)
                    except Exception as e:  # one bad row shouldn't stop the source
                        errors += 1
                        last_error = f"{type(e).__name__}: {e}"
                        log.warning("%s row error: %s | %s", name, e, raw.get("title"))
                    if not dry_run and found % 200 == 0:
                        conn.commit()
            except Exception as e:
                status = "failed"
                last_error = f"{type(e).__name__}: {e}"
                log.exception("%s failed", name)
            finally:
                if hasattr(scraper, "close"):
                    scraper.close()
            fails = list(getattr(scraper, "failures", []))
            if status == "failed":
                fails.append(last_error or "failed")
            elif found == 0:
                # Scrapers like JobsDB log-and-continue per query, so a fully
                # blocked source looks like "success" with nothing in it.
                fails.append("returned 0 rows (blocked or broken? check .tmp/logs)")
            if fails:
                failures[name] = fails
            counts[f"src:{name}"] = found
            if run_id is not None:
                db.finish_run(conn, run_id, jobs_found=found, jobs_new=0, jobs_updated=0, jobs_unchanged=0,
                              errors=errors + len(fails), last_error=last_error or (fails[0] if fails else None),
                              status=status)
            conn.commit()
        if dry_run:
            return {"counts": dict(counts), "failures": failures}
        dupes = dedupe_pending(conn)
        conn.commit()
        path, n = export_candidates(conn)
        queued = conn.execute("SELECT COUNT(*) FROM jobs WHERE decision='apply'").fetchone()[0]
        return {"counts": dict(counts), "duplicates_skipped": dupes, "pending": n,
                "candidates_file": str(path), "apply_queue": queued, "failures": failures}
    finally:
        conn.close()


def refilter() -> dict:
    """Re-run the hard filter on stored filtered/pending rows after a config edit."""
    hunt_filter.load_config.cache_clear()
    hunt_filter._tier_index.cache_clear()
    conn = db.connect()
    counts: Counter = Counter()
    try:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE decision IN ('filtered','pending')"
        ).fetchall()
        for r in rows:
            v = hunt_filter.evaluate(dict(r))
            counts["passed" if v.passed else "filtered"] += 1
            _apply_verdict(conn, r["upsert_key"], v)
        counts["duplicates_skipped"] = dedupe_pending(conn)
        conn.commit()
    finally:
        conn.close()
    return dict(counts)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stderr)
    p = argparse.ArgumentParser(description="Daily hunt discovery")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover")
    d.add_argument("--sources", default=",".join(DEFAULT_SOURCES))
    d.add_argument("--dry-run", action="store_true")
    sub.add_parser("refilter")
    args = p.parse_args(argv)
    if args.cmd == "discover":
        result = discover([s.strip() for s in args.sources.split(",") if s.strip()], dry_run=args.dry_run)
    else:
        result = refilter()
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
