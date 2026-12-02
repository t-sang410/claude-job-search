"""The agent's read/write interface to hunt decisions in SQLite.

  python -m tools.decide batch decisions.json   # [{"id":12,"decision":"apply","variant":"SWE","reason":"..."}, ...]
  python -m tools.decide queue                  # JSON list of decision=apply (oldest-deadline first)
  python -m tools.decide claim 12               # apply -> building (exit 1 if another run has it)
  python -m tools.decide show 12                # full row incl. JD
  python -m tools.decide set-jd 12 jd.txt       # replace a stub JD (after tools.fetch_jd)
  python -m tools.decide built 12 --output-dir output/2026-11-28/Shopify_SWE --notion-page-id abc
  python -m tools.decide failed 12 --reason "resume spilled to 2 pages"
  python -m tools.decide summary --since 2026-11-28T00:00:00
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from tools import db, normalize

VARIANTS = {"SWE", "AIML", "Data", "QA"}


def batch(conn, decisions: list[dict]) -> dict:
    applied = skipped = 0
    errors: list[str] = []
    for d in decisions:
        jid, dec = d.get("id"), d.get("decision")
        if dec not in ("apply", "skip"):
            errors.append(f"#{jid}: decision must be apply|skip, got {dec!r}")
            continue
        variant = d.get("variant")
        if dec == "apply" and variant not in VARIANTS:
            errors.append(f"#{jid}: apply needs variant in {sorted(VARIANTS)}")
            continue
        cur = conn.execute(
            """UPDATE jobs SET decision=?, variant=?, decision_reason=?, decided_at=?
               WHERE id=? AND decision='pending'""",
            (dec, variant, d.get("reason"), db.now_iso(), jid),
        )
        if cur.rowcount != 1:
            errors.append(f"#{jid}: not found or not pending")
            continue
        applied += dec == "apply"
        skipped += dec == "skip"
    conn.commit()
    return {"apply": applied, "skip": skipped, "errors": errors}


STALE_BUILD_HOURS = 3


def queue(conn) -> list[dict]:
    # A run that died mid-build leaves rows in 'building'; give them back.
    conn.execute(
        "UPDATE jobs SET decision='apply' WHERE decision='building' AND built_at < datetime('now', ?)",
        (f"-{STALE_BUILD_HOURS} hours",),
    )
    conn.commit()
    rows = conn.execute(
        """SELECT id, company, title, location, region, variant, application_url, deadline,
                  posting_date, source, decision_reason
           FROM jobs WHERE decision='apply'
           ORDER BY (deadline IS NULL), deadline, posting_date DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def claim(conn, jid: int) -> bool:
    """Atomically take a queued job so two overlapping runs never build it twice."""
    cur = conn.execute(
        "UPDATE jobs SET decision='building', built_at=datetime('now') WHERE id=? AND decision='apply'", (jid,)
    )
    conn.commit()
    return cur.rowcount == 1


def show(conn, jid: int) -> dict:
    r = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not r:
        raise SystemExit(f"no job #{jid}")
    keep = ("id company title location region company_tier source application_url posting_date deadline "
            "decision decision_reason variant output_dir notion_page_id jd_text").split()
    out = {k: r[k] for k in keep}
    # Top-priority roles get the application-reviewer pass (workflows/application_review.md)
    out["needs_review"] = r["source"] == "scope" or r["region"] == "vancouver"
    return out


def set_jd(conn, jid: int, text: str) -> None:
    conn.execute(
        "UPDATE jobs SET jd_text=?, jd_hash=?, jd_full_fetched=1, jd_updated_at=? WHERE id=?",
        (text, normalize.jd_hash(text), db.now_iso(), jid),
    )
    conn.commit()


def mark(conn, jid: int, status: str, *, output_dir=None, notion_page_id=None, reason=None) -> None:
    cur = conn.execute(
        """UPDATE jobs SET decision=?, output_dir=COALESCE(?, output_dir),
                  notion_page_id=COALESCE(?, notion_page_id),
                  decision_reason=COALESCE(?, decision_reason), built_at=?
           WHERE id=? AND decision IN ('apply','building','built','build_failed')""",
        (status, output_dir, notion_page_id, reason, db.now_iso(), jid),
    )
    if cur.rowcount != 1:
        raise SystemExit(f"#{jid} is not in the apply queue")
    conn.commit()


def summary(conn, since: str) -> dict:
    def q(sql, *a):
        return conn.execute(sql, a).fetchall()
    new_rows = q("SELECT decision, COUNT(*) n FROM jobs WHERE first_seen_date >= ? AND decision IS NOT NULL "
                 "GROUP BY decision", since)
    built = q("SELECT id, company, title, region, deadline, output_dir FROM jobs "
              "WHERE decision='built' AND built_at >= ? ORDER BY built_at", since)
    failed = q("SELECT id, company, title, decision_reason FROM jobs WHERE decision='build_failed' AND built_at >= ?", since)
    skipped = q("SELECT id, company, title, decision_reason FROM jobs WHERE decision='skip' AND decided_at >= ? "
                "AND decision_reason NOT LIKE 'duplicate of%'", since)
    queued = q("SELECT COUNT(*) FROM jobs WHERE decision IN ('apply','building')")[0][0]
    pending = q("SELECT COUNT(*) FROM jobs WHERE decision='pending'")[0][0]
    return {
        "new_by_decision": {r["decision"]: r["n"] for r in new_rows},
        "built": [dict(r) for r in built],
        "build_failed": [dict(r) for r in failed],
        "skipped": [dict(r) for r in skipped],
        "still_queued": queued,
        "still_pending": pending,
    }


# ---------------------------------------------------------------- application filling
APP_STATUSES = ("filled", "needs_you", "submitted", "not_submitting")
PER_COMPANY_PER_DAY = 2
_REGION_RANK = {"vancouver": 0, "toronto": 1, "canada_remote": 2, "canada_other": 3, "hk": 4}


def apply_route(row: dict) -> str:
    """scope (apply inside SCOPE) | employer (employer's own form) | linkedin (never automated)."""
    url = (row.get("application_url") or "").lower()
    if "linkedin.com" in url:
        return "linkedin"
    if row.get("source") == "scope":
        jd = (row.get("jd_text") or "").lower()
        m = re.search(r"application procedure:([^\n]*)", jd)
        proc = m.group(1) if m else ""
        if re.search(r"through (ubc|scope|science co-?op)", proc):
            return "scope"
        return "employer" if re.search(r"employer website|company website|careers|their site|external", proc) else "scope"
    return "employer"


def fill_batch(conn, limit: int = 10, today: str | None = None) -> list[dict]:
    """Next built packages to fill: soonest deadline first, then Vancouver -> Toronto -> rest of
    Canada -> HK -> abroad, at most PER_COMPANY_PER_DAY per company (counting today's fills)."""
    from tools.hunt_filter import norm_company
    today = today or datetime.now().strftime("%Y-%m-%d")
    used: dict[str, int] = {}
    for (co,) in conn.execute(
            "SELECT company FROM jobs WHERE substr(filled_at,1,10)=? OR substr(submitted_at,1,10)=?", (today, today)):
        used[norm_company(co)] = used.get(norm_company(co), 0) + 1
    rows = conn.execute(
        """SELECT id, company, title, region, source, deadline, application_url, output_dir, variant,
                  notion_page_id, jd_text, built_at
           FROM jobs WHERE decision='built' AND application_status IS NULL
             AND (deadline IS NULL OR deadline >= ?)""", (today,)).fetchall()
    rows = sorted((dict(r) for r in rows), key=lambda r: (
        r["deadline"] is None, r["deadline"] or "", _REGION_RANK.get(r["region"], 5), r["built_at"] or ""))
    out = []
    for r in rows:
        route = apply_route(r)
        if route == "linkedin":
            continue
        key = norm_company(r["company"])
        if used.get(key, 0) >= PER_COMPANY_PER_DAY:
            continue
        used[key] = used.get(key, 0) + 1
        r.pop("jd_text"); r.pop("built_at")
        r["route"] = route
        out.append(r)
        if len(out) >= limit:
            break
    return out


def set_application(conn, jid: int, status: str, note: str | None = None) -> None:
    if status not in APP_STATUSES:
        raise SystemExit(f"status must be one of {', '.join(APP_STATUSES)}")
    stamp = {"filled": "filled_at", "submitted": "submitted_at"}.get(status)
    sets = "application_status=?, application_note=COALESCE(?, application_note)" + (f", {stamp}=?" if stamp else "")
    args = [status, note] + ([db.now_iso()] if stamp else []) + [jid]
    cur = conn.execute(f"UPDATE jobs SET {sets} WHERE id=? AND decision='built'", args)
    conn.commit()
    if cur.rowcount != 1:
        raise SystemExit(f"job #{jid} isn't a built package")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("batch"); b.add_argument("file")
    sub.add_parser("queue")
    cl = sub.add_parser("claim"); cl.add_argument("id", type=int)
    s = sub.add_parser("show"); s.add_argument("id", type=int)
    j = sub.add_parser("set-jd"); j.add_argument("id", type=int); j.add_argument("file")
    bu = sub.add_parser("built"); bu.add_argument("id", type=int)
    bu.add_argument("--output-dir", required=True); bu.add_argument("--notion-page-id")
    f = sub.add_parser("failed"); f.add_argument("id", type=int); f.add_argument("--reason", required=True)
    sm = sub.add_parser("summary"); sm.add_argument("--since", required=True)
    fb = sub.add_parser("fill-batch"); fb.add_argument("--limit", type=int, default=10)
    ap = sub.add_parser("application"); ap.add_argument("id", type=int)
    ap.add_argument("status", choices=APP_STATUSES); ap.add_argument("--note")
    args = p.parse_args(argv)

    db.migrate()
    conn = db.connect()
    try:
        if args.cmd == "batch":
            out = batch(conn, json.loads(Path(args.file).read_text(encoding="utf-8")))
        elif args.cmd == "queue":
            out = queue(conn)
        elif args.cmd == "claim":
            ok = claim(conn, args.id)
            print(json.dumps({"claimed": ok}))
            return 0 if ok else 1
        elif args.cmd == "show":
            out = show(conn, args.id)
        elif args.cmd == "set-jd":
            set_jd(conn, args.id, Path(args.file).read_text(encoding="utf-8"))
            out = {"ok": True}
        elif args.cmd == "built":
            mark(conn, args.id, "built", output_dir=args.output_dir, notion_page_id=args.notion_page_id)
            out = {"ok": True}
        elif args.cmd == "failed":
            mark(conn, args.id, "build_failed", reason=args.reason)
            out = {"ok": True}
        elif args.cmd == "fill-batch":
            out = fill_batch(conn, args.limit)
        elif args.cmd == "application":
            set_application(conn, args.id, args.status, args.note)
            out = {"ok": True}
        else:
            out = summary(conn, args.since)
    finally:
        conn.close()
    print(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
