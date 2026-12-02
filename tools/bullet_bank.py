"""Bullet bank: pick, per package, which pre-approved resume bullets to use.

Every bullet in the profile's resume_content.yaml is an approved, true statement. The four
variants (SWE, AIML, Data, QA) word the same work differently; the bank exposes all of
those wordings, plus any extra ones under the optional `bank:` section, so one package
can mix them: an SWE resume with the AIML wording of a project's bullets for an
ML-heavy SWE role, or the QA wording of a job's bullets for a test role.
Nothing outside the bank can be selected, so tailoring never writes new claims.

Bullet ids: <item>.<source>.<n>, e.g. shelfscan.AIML.0 (first ShelfScan bullet in the
AIML variant) or shelfscan.bank.0 (first extra ShelfScan wording). Identical text
shared by several variants gets one canonical id; the others are accepted as aliases.
Items: every job with per-variant bullets (variants.<V>.jobs.<key>) and every project key.

  python -m tools.bullet_bank list [--item shelfscan] [--job-id 3772]
      every bullet with its id, length and hard keywords; with --job-id, the keywords
      that also appear in that posting are marked with *
  python -m tools.bullet_bank build <folder>
      reads <folder>/bullets.json, writes <folder>/_tailored_base.docx; then run
      build_resume.py with --base <folder>/_tailored_base.docx

bullets.json (job keys sit at the top level, next to "variant"):
  {"variant": "SWE",
   "acme": ["acme.SWE.0", "acme.QA.1", "acme.SWE.2"],
   "projects": [{"key": "chatbot", "bullets": ["chatbot.AIML.0", "chatbot.AIML.1"]},
                {"key": "weather", "bullets": ["weather.SWE.0"]}]}
  Omit a job or "projects" to keep the variant's own. "projects" replaces the
  variant's project list: it sets which projects appear and in what order.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import yaml

from tools import candidate_profile

ROOT = Path(__file__).resolve().parent.parent
VARIANTS = ("SWE", "AIML", "Data", "QA")
TAILORED_NAME = "_tailored_base.docx"
MAX_JOB_BULLETS = 4
MAX_PROJECT_BULLETS = 2


class BankError(ValueError):
    pass


@lru_cache(maxsize=1)
def content() -> dict:
    return yaml.safe_load(candidate_profile.path("resume_content.yaml").read_text(encoding="utf-8"))


def bank(c: dict | None = None) -> tuple[dict[str, dict], dict[str, str]]:
    """({canonical id: {item, text, sources}}, {any id or alias: canonical id})."""
    c = c or content()
    entries: dict[str, dict] = {}
    alias: dict[str, str] = {}
    by_text: dict[tuple[str, str], str] = {}

    def add(item: str, source: str, n: int, text: str) -> None:
        bid = f"{item}.{source}.{n}"
        key = (item, " ".join(str(text).split()))
        if key in by_text:
            canon = by_text[key]
            entries[canon]["sources"].append(f"{source}.{n}")
        else:
            canon = by_text[key] = bid
            entries[bid] = {"item": item, "text": " ".join(str(text).split()), "sources": [f"{source}.{n}"]}
        alias[bid] = canon

    for v in VARIANTS:
        var = c["variants"][v]
        for job, bullets in (var.get("jobs") or {}).items():
            for n, b in enumerate(bullets or []):
                add(job, v, n, b)
        for key, bullets in (var.get("projects") or {}).items():
            for n, b in enumerate(bullets):
                add(key, v, n, b)
    for item, bullets in (c.get("bank") or {}).items():
        for n, b in enumerate(bullets or []):
            add(item, "bank", n, b)
    return entries, alias


def resolve(sel: dict, c: dict | None = None) -> dict:
    """Validate a selection and turn ids into text: {variant, jobs: {key: [...]}, projects: [[key, [...]]]}."""
    c = c or content()
    entries, alias = bank(c)
    variant = sel.get("variant")
    if variant not in VARIANTS:
        raise BankError(f"variant must be one of {', '.join(VARIANTS)}, got {variant!r}")
    var = c["variants"][variant]

    def texts(item: str, ids: list) -> list[str]:
        if not ids:
            raise BankError(f"{item}: choose at least one bullet")
        out = []
        for bid in ids:
            canon = alias.get(bid)
            if canon is None:
                raise BankError(f"unknown bullet id {bid!r} (see: python -m tools.bullet_bank list --item {item})")
            if entries[canon]["item"] != item:
                raise BankError(f"{bid} belongs to {entries[canon]['item']}, not {item}")
            if entries[canon]["text"] in out:
                raise BankError(f"{item}: {bid} is chosen twice")
            out.append(entries[canon]["text"])
        return out

    jobs = {}
    for job, own in (var.get("jobs") or {}).items():
        if job in sel:
            jobs[job] = texts(job, sel[job])
            if len(jobs[job]) > MAX_JOB_BULLETS:
                raise BankError(f"{job}: at most {MAX_JOB_BULLETS} bullets")
        else:
            jobs[job] = [" ".join(str(b).split()) for b in own]
    unknown = set(sel) - set(jobs) - {"variant", "projects"}
    if unknown:
        raise BankError(f"unknown key(s) {', '.join(sorted(unknown))}; jobs with bank bullets: {', '.join(jobs) or 'none'}")

    if "projects" in sel:
        projects, seen = [], set()
        for p in sel["projects"]:
            key = p.get("key")
            if key not in c["projects"]:
                raise BankError(f"unknown project {key!r}; known: {', '.join(c['projects'])}")
            if key in seen:
                raise BankError(f"project {key} listed twice")
            seen.add(key)
            bl = texts(key, p.get("bullets") or [])
            if len(bl) > MAX_PROJECT_BULLETS:
                raise BankError(f"{key}: at most {MAX_PROJECT_BULLETS} bullets per project")
            projects.append([key, bl])
        if not projects:
            raise BankError("projects: list at least one project")
    else:
        projects = [[k, [" ".join(str(b).split()) for b in v]] for k, v in var["projects"].items()]
    return {"variant": variant, "jobs": jobs, "projects": projects,
            "warnings": repeated_facts(list(jobs.items()) + [(k, b) for k, b in projects])}


_NUMBER = re.compile(r"(?<![\w.])(\d[\d,.]*\+?%?)")


def repeated_facts(items: list[tuple[str, list[str]]]) -> list[str]:
    """Bullets mixed from different variants can state the same fact twice
    (e.g. "186 pytest tests" in both job-tracker bullets): flag numbers that repeat within an item."""
    out = []
    for item, bullets in items:
        seen: dict[str, int] = {}
        for i, b in enumerate(bullets):
            for n in set(_NUMBER.findall(b)):
                if len(n.strip(",.")) < 2:
                    continue
                if n in seen:
                    out.append(f"{item}: '{n}' appears in bullets {seen[n] + 1} and {i + 1}; pick wordings that don't repeat it")
                else:
                    seen[n] = i
    return out


def build(folder: Path, *, preview: bool = False) -> dict:
    sel_path = folder / "bullets.json"
    if not sel_path.exists():
        raise BankError(f"no bullets.json in {folder}")
    resolved = resolve(json.loads(sel_path.read_text(encoding="utf-8")))
    res_path = folder / "_bullets_resolved.json"
    res_path.write_text(json.dumps(resolved, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    out = folder / TAILORED_NAME
    cmd = ["node", str(ROOT / "tools" / "make_base_resume.js"), "--resolved", str(res_path), "--out", str(out)]
    if preview:
        cmd.append("--preview")
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if r.returncode != 0:
        raise BankError(r.stderr.strip() or "make_base_resume.js failed")
    return {"tailored_base": str(out), "variant": resolved["variant"],
            "projects": [k for k, _ in resolved["projects"]], "warnings": resolved["warnings"]}


# ---------------------------------------------------------------- listing
def listing(item: str | None = None, jd: str = "") -> list[dict]:
    from tools.check_package import find_keywords
    entries, _ = bank()
    jd_kw = set(find_keywords(jd)) if jd else set()
    rows = []
    for bid, e in entries.items():
        if item and e["item"] != item:
            continue
        plain = re.sub(r"\*\*", "", e["text"])
        kws = find_keywords(plain)
        rows.append({"id": bid, "item": e["item"], "also": [s for s in e["sources"][1:]],
                     "words": len(plain.split()), "keywords": kws,
                     "matches_posting": [k for k in kws if k in jd_kw], "text": plain})
    if jd:
        rows.sort(key=lambda r: (r["item"], -len(r["matches_posting"])))
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    li = sub.add_parser("list")
    li.add_argument("--item")
    li.add_argument("--job-id", type=int)
    li.add_argument("--json", action="store_true")
    bu = sub.add_parser("build")
    bu.add_argument("folder", type=Path)
    bu.add_argument("--preview", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "list":
            jd = ""
            if args.job_id is not None:
                from tools import db, decide
                conn = db.connect()
                try:
                    jd = decide.show(conn, args.job_id)["jd_text"] or ""
                finally:
                    conn.close()
            rows = listing(args.item, jd)
            if args.json:
                print(json.dumps(rows, indent=1, ensure_ascii=False))
            else:
                item = None
                for r in rows:
                    if r["item"] != item:
                        item = r["item"]
                        print(f"\n== {item}")
                    kw = ", ".join(("*" + k) if k in r["matches_posting"] else k for k in r["keywords"])
                    also = f" (= {', '.join(r['also'])})" if r["also"] else ""
                    print(f"  {r['id']}{also} [{r['words']}w] {kw}\n      {r['text']}")
        else:
            print(json.dumps(build(args.folder, preview=args.preview), indent=1))
    except BankError as e:
        print(f"bullet_bank: error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
