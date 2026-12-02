"""Check a built application package before it goes to Notion.

Three deterministic checks, no model calls:

1. ATS: extract the resume PDF's text layer (what an applicant-tracking system reads) and
   check that the email, phone and dates survive as plain text, with no garbage glyphs.
2. Keywords: find the posting's hard keywords (config/keywords.yaml), mark each one
   required / preferred / mentioned, and report whether the resume or letter covers it:
     covered            - in the resume text
     covered_letter_only - only in the letter, and the candidate has it
     gap_named_in_letter - the candidate doesn't have it and the letter says so (good)
     missing_have_it    - not in the package, but the candidate has it (the profile's
                          resume_content.yaml or candidate.yaml): add it with a resume edit if it fits
     missing_gap        - the candidate doesn't have it: never add it; name it as a gap in the letter
3. Echoes: any run of 5+ words in the cover letter copied from the posting (outside quotation
   marks). The posting's tool names and its job title don't count. Each hit gets rewritten in
   the candidate's own words, keeping the hard keywords.

It also lists the posting's stated requirements, so the letter can answer each one
(matched with evidence, or named as a gap).

Usage:
  python -m tools.check_package <folder> --job-id 3762            # JD from the hunt DB
  python -m tools.check_package <folder> --jd-file posting.txt     # JD from a file
  add --json for machine-readable output

<folder> holds the built package: <file_stem>_Resume_*.pdf and letter.json.
Exit codes: 0 clean; 1 must fix (stub JD, ATS failure or echo hits); 2 bad input.
Keyword gaps are reported, not failures: some can't be fixed on one page.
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
KEYWORDS_PATH = ROOT / "config" / "keywords.yaml"


def fact_paths() -> tuple[Path, ...]:
    return tuple(candidate_profile.path(n) for n in ("resume_content.yaml", "candidate.yaml", "facts.md"))
MIN_ECHO_WORDS = 5

_PREFERRED = re.compile(r"\b(nice[- ]to[- ]haves?|preferred|bonus|(?:an|considered an?|are|is an) assets?|a plus|desired|"
                        r"good to have|ideally|would be great|extra credit|not required)\b", re.I)
_REQUIRED = re.compile(r"\b(requirements?|required|qualifications|must[- ]haves?|must|what you (bring|have|need)|"
                       r"you (have|bring|are)|minimum|essential|skills and experience|about you|who you are|"
                       r"(we(?:'re| are) )?looking for)\b", re.I)
_HEADING = re.compile(r"^\s*(#+\s*)?[A-Z][^.!?]{0,70}:?\s*$")
_BULLET = re.compile(r"^\s*([-*•·▪◦‣–]|\d+[.)])\s+")
# Stock phrases that carry none of the posting's content.
_STOCK = re.compile(r"\b(work closely with|as part of the team|in a fast[- ]paced environment|"
                    r"the ability to work)\b", re.I)
_STOP = set("""a an and are as at be been but by for from has have i in into is it its of on or our
that the their them they this to was we were will with you your can who what which how all any not
""".split())


# ---------------------------------------------------------------- keyword vocabulary
@lru_cache(maxsize=1)
def vocabulary() -> list[tuple[str, re.Pattern]]:
    out = []
    for k in yaml.safe_load(KEYWORDS_PATH.read_text(encoding="utf-8"))["keywords"]:
        flags = 0 if k.get("case") else re.I
        if k.get("pattern"):
            pat = k["pattern"]
        else:
            names = [k["term"], *(k.get("aliases") or [])]
            pat = r"(?<![\w])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?![\w])"
        out.append((k["term"], re.compile(pat, flags)))
    return out


def find_keywords(text: str) -> list[str]:
    return [term for term, pat in vocabulary() if pat.search(text or "")]


@lru_cache(maxsize=1)
def fact_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in fact_paths() if p.exists())


# ---------------------------------------------------------------- posting structure
# Section labels that postings often run inline ("What you bring: ... Nice to have: ...").
_INLINE_LABEL = re.compile(
    r"(?i)(?<!^)(?=\b(what you(?:'ll)? bring|what you need|what we(?:'re| are) looking for|"
    r"(?:required|minimum|basic|preferred) qualifications|requirements|qualifications|nice[- ]to[- ]haves?|"
    r"bonus points|assets|must[- ]haves?|about you|who you are|looking for)\s*:)")
_LABELLED = re.compile(r"^([^:]{2,60}):\s*(\S.*)$")


def _section_of(label: str) -> str | None:
    if _PREFERRED.search(label):
        return "preferred"
    if _REQUIRED.search(label):
        return "required"
    return None


def classify_lines(jd: str) -> list[tuple[str, str]]:
    """(line, section) for each non-empty JD line; section is required / preferred / other.

    A heading sets the section for the lines after it ("Requirements" alone, or
    "What you bring: <text>" with its text on the same line); a line that itself says
    "preferred / nice to have / bonus" is preferred whatever section it sits in."""
    section = "other"
    out = []
    lines = []
    for raw in (jd or "").splitlines():
        lines += re.sub(_INLINE_LABEL, "\n", raw).split("\n")
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        m = _LABELLED.match(line)
        if m and len(m.group(1).split()) <= 8:
            sec = _section_of(m.group(1))
            if sec:
                section, line = sec, m.group(2)
            elif len(m.group(1).split()) <= 3:
                section = "other"  # "Disciplines: ...", "Location: ...": a new, unrelated block
        is_heading = (_HEADING.match(line) and not _BULLET.match(line) and len(line.split()) <= 10) or line.endswith(":")
        if is_heading:
            if _PREFERRED.search(line):
                section = "preferred"
            elif _REQUIRED.search(line):
                section = "required"
            elif len(line.split()) <= 6:
                section = "other"
            continue
        tag = section if section != "other" else ("preferred" if _PREFERRED.search(line) else "other")
        out.append((line, tag))
    return out


def requirement_lines(jd: str, limit: int = 20) -> list[dict]:
    """The posting's stated requirements, for the letter's requirement-coverage rule."""
    out = []
    for line, tag in classify_lines(jd):
        if tag in ("required", "preferred") and len(line.split()) >= 3:
            out.append({"priority": tag, "text": _BULLET.sub("", line)[:220]})
    return out[:limit]


def keyword_priorities(jd: str) -> dict[str, str]:
    pri: dict[str, str] = {}
    rank = {"required": 0, "preferred": 1, "other": 2}
    for line, tag in classify_lines(jd):
        # "Python required; Go is a plus": judge each clause, so one inline "a plus"
        # doesn't demote the whole line
        for clause in re.split(r"[;.]\s+|\)\s*;?", line):
            ctag = "preferred" if _PREFERRED.search(clause) else tag
            for term in find_keywords(clause):
                if term not in pri or rank[ctag] < rank[pri[term]]:
                    pri[term] = ctag
    names = {"other": "mentioned"}
    return {t: names.get(p, p) for t, p in pri.items()}


# ---------------------------------------------------------------- checks
def pdf_text(pdf: Path) -> str:
    res = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(pdf), "-"],
                         capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        raise RuntimeError(f"pdftotext failed on {pdf.name}: {res.stderr.strip()[:200]}")
    return res.stdout


def ats_check(text: str) -> list[str]:
    problems = []
    if len(text.strip()) < 300:
        problems.append("almost no text extracted: the PDF may be an image or use unmapped fonts")
    if "(cid:" in text or "�" in text:
        problems.append("garbage glyphs in the text layer ((cid:NN) or U+FFFD): a font isn't mapped to Unicode")
    email = candidate_profile.email()
    if email not in text:
        problems.append(f"email {email} not found as plain text")
    if candidate_profile.phone_digits() not in re.sub(r"\D", "", text):
        problems.append("phone number not found as plain text")
    if not re.search(r"\b20\d\d\b", text):
        problems.append("no years found: dates may not have survived extraction")
    return problems


def keyword_report(jd: str, resume: str, letter: str) -> list[dict]:
    facts = fact_text()
    rows = []
    for term, pri in keyword_priorities(jd).items():
        pat = dict(vocabulary())[term]
        has_it = bool(pat.search(facts))
        if pat.search(resume):
            status = "covered"
        elif pat.search(letter):
            # a skill the candidate lacks that the letter mentions is a gap named honestly, not coverage
            status = "covered_letter_only" if has_it else "gap_named_in_letter"
        elif has_it:
            status = "missing_have_it"
        else:
            status = "missing_gap"
        rows.append({"keyword": term, "priority": pri, "status": status})
    order = {"required": 0, "preferred": 1, "mentioned": 2}
    return sorted(rows, key=lambda r: (order[r["priority"]], r["status"], r["keyword"]))


_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#./'-]*")


def _tokens(text: str) -> list[tuple[str, int, int]]:
    return [(m.group(0).lower().strip(".'"), m.start(), m.end()) for m in _TOKEN.finditer(text or "")]


def _quoted_spans(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in re.finditer(r"[\"“][^\"”]{3,300}[\"”]", text)]


def echo_hits(letter_paras: list[str], jd: str, *, title: str = "", company: str = "",
              min_words: int = MIN_ECHO_WORDS) -> list[dict]:
    """Runs of >= min_words words shared by the letter and the posting."""
    jd_toks = [t for t, _, _ in _tokens(jd)]
    grams: set[tuple] = {tuple(jd_toks[i:i + min_words]) for i in range(len(jd_toks) - min_words + 1)}
    exempt = {t for t, _, _ in _tokens(f"{title} {company}")}
    hits = []
    for para in letter_paras:
        toks = _tokens(para)
        words = [t for t, _, _ in toks]
        quoted = _quoted_spans(para)
        i = 0
        while i <= len(words) - min_words:
            if tuple(words[i:i + min_words]) not in grams:
                i += 1
                continue
            j = i + min_words
            while j < len(words) and tuple(words[j - min_words + 1:j + 1]) in grams:
                j += 1
            start, end = toks[i][1], toks[j - 1][2]
            run = para[start:end].rstrip(".,;:'")
            content = [w for w in words[i:j] if w not in _STOP]
            skip = (
                any(a <= start and end <= b for a, b in quoted)            # quoting the posting openly
                or all(w in exempt for w in content)                         # the job title / company name
                or (content and all(find_keywords(w) or w in exempt for w in content))  # a tool list
                or (_STOCK.search(run) and len(content) <= 3)
            )
            if not skip:
                hits.append({"text": run, "words": j - i})
            i = j
    return hits


# ---------------------------------------------------------------- package
def load_package(folder: Path) -> tuple[Path, list[str]]:
    pattern = f"{candidate_profile.file_stem()}_Resume_*.pdf"
    pdfs = sorted(folder.glob(pattern))
    if not pdfs:
        raise FileNotFoundError(f"no {pattern} in {folder}")
    lj = folder / "letter.json"
    if not lj.exists():
        raise FileNotFoundError(f"no letter.json in {folder}")
    letter = json.loads(lj.read_text(encoding="utf-8"))
    return pdfs[0], [p for p in letter.get("paras", []) if p.strip()]


def check(folder: Path, jd: str, *, title: str = "", company: str = "") -> dict:
    resume_pdf, paras = load_package(folder)
    resume = pdf_text(resume_pdf)
    letter = "\n".join(paras)
    report = {
        "resume_pdf": str(resume_pdf),
        "ats_problems": ats_check(resume),
        "keywords": keyword_report(jd, resume, letter),
        "echoes": echo_hits(paras, jd, title=title, company=company),
        "requirements": requirement_lines(jd),
    }
    # A GitHub-list stub (a few header lines) can't be checked against; the agent must
    # fetch and store the full JD first (tools.fetch_jd + tools.decide set-jd).
    report["jd_stub"] = len((jd or "").strip()) < 400
    report["must_fix"] = bool(report["ats_problems"] or report["echoes"] or report["jd_stub"])
    return report


def _jd_from_db(job_id: int) -> tuple[str, str, str]:
    from tools import db, decide
    conn = db.connect()
    try:
        r = decide.show(conn, job_id)
    finally:
        conn.close()
    return r["jd_text"] or "", r["title"] or "", r["company"] or ""


def render(report: dict) -> str:
    lines = []
    if report.get("jd_stub"):
        lines.append("JD: STUB ONLY - fetch and store the full posting (tools.fetch_jd, tools.decide set-jd), then re-run\n")
    lines.append("ATS: " + ("ok" if not report["ats_problems"] else "PROBLEMS"))
    lines += [f"  - {p}" for p in report["ats_problems"]]
    lines.append("\nKeywords (posting priority / status):")
    for k in report["keywords"]:
        lines.append(f"  {k['priority']:<9} {k['status']:<20} {k['keyword']}")
    if not report["keywords"]:
        lines.append("  (no hard keywords found in the posting)")
    lines.append("\nEchoes (5+ words copied from the posting): " + (str(len(report["echoes"])) or "0"))
    lines += [f"  - [{e['words']} words] {e['text']}" for e in report["echoes"]]
    lines.append("\nStated requirements (answer each in the letter: matched with evidence, or named as a gap):")
    lines += [f"  {r['priority']:<9} {r['text']}" for r in report["requirements"]] or ["  (none detected)"]
    lines.append("\nRESULT: " + ("MUST FIX (stub JD, ATS problems or echoes)" if report["must_fix"] else "clean"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--job-id", type=int)
    src.add_argument("--jd-file", type=Path)
    ap.add_argument("--title", default="")
    ap.add_argument("--company", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.job_id is not None:
            jd, title, company = _jd_from_db(args.job_id)
        else:
            jd, title, company = args.jd_file.read_text(encoding="utf-8"), "", ""
        report = check(args.folder, jd, title=args.title or title, company=args.company or company)
    except (FileNotFoundError, RuntimeError, SystemExit) as e:
        print(f"check_package: {e}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1, ensure_ascii=False) if args.json else render(report))
    return 1 if report["must_fix"] else 0


if __name__ == "__main__":
    sys.exit(main())
