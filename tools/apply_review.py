"""Apply the application-reviewer's JSON edits to a package's source files.

  python -m tools.apply_review <folder> review.json [--skip L0,L2,R1]

review.json is the reviewer's reply (the whole message is fine: the first ```json block,
or the first {...} object, is used). Letter edits change letter.json by exact text match
inside the named paragraph (must match once). Resume edits are appended to edits.json;
tools/build_resume.py then checks each one matches exactly once in the base resume.
--skip drops edits by id (L<n> = letter edit n, R<n> = resume edit n), e.g. ones you judge
would overstate the candidate's experience.

After applying, rebuild what changed (build_resume.py if resume edits were added,
build_letter.js for the letter) and re-run tools.check_package. Prints a JSON summary;
exit 1 if any edit failed to apply (nothing is written in that case).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


class ReviewError(ValueError):
    pass


def parse_review(text: str) -> dict:
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    blob = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    try:
        data = json.loads(blob)
    except json.JSONDecodeError as e:
        raise ReviewError(f"no valid JSON in the review: {e}") from e
    if not isinstance(data, dict) or "verdict" not in data:
        raise ReviewError("review JSON has no 'verdict'")
    return data


def apply(folder: Path, review: dict, skip: set[str] = frozenset()) -> dict:
    letter_path, edits_path = folder / "letter.json", folder / "edits.json"
    letter = json.loads(letter_path.read_text(encoding="utf-8"))
    resume_edits = json.loads(edits_path.read_text(encoding="utf-8")) if edits_path.exists() else []
    paras = letter["paras"]
    applied, skipped, failed = [], [], []

    for i, e in enumerate(review.get("letter_edits") or []):
        eid = f"L{i}"
        if eid in skip:
            skipped.append(eid)
            continue
        p = e.get("para")
        if not isinstance(p, int) or not 0 <= p < len(paras):
            failed.append(f"{eid}: paragraph {p!r} doesn't exist")
            continue
        n = paras[p].count(e.get("old") or "\0")
        if n != 1:
            failed.append(f"{eid}: 'old' found {n} times in paragraph {p}: {str(e.get('old'))[:60]!r}")
            continue
        paras[p] = paras[p].replace(e["old"], e.get("new", ""))
        applied.append(f"{eid} ({e.get('reason', '?')})")

    for i, e in enumerate(review.get("resume_edits") or []):
        eid = f"R{i}"
        if eid in skip:
            skipped.append(eid)
            continue
        if not e.get("find") or "replace" not in e:
            failed.append(f"{eid}: needs 'find' and 'replace'")
            continue
        # The reviewer quotes the built resume. If that text is an earlier edit's replacement,
        # update that edit (its find still matches the base); otherwise add a new edit.
        prior = next((x for x in resume_edits if x.get("replace") == e["find"]), None)
        if prior is not None and e["replace"] == prior.get("find"):
            resume_edits.remove(prior)  # the reviewer restored the base line: drop the edit
        elif prior is not None:
            prior["replace"] = e["replace"]
        else:
            resume_edits.append({"find": e["find"], "replace": e["replace"]})
        applied.append(f"{eid} ({e.get('reason', '?')})")

    if failed:
        return {"applied": [], "skipped": skipped, "failed": failed, "written": False}
    letter_path.write_text(json.dumps(letter, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if any(a.startswith("R") for a in applied):
        edits_path.write_text(json.dumps(resume_edits, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"applied": applied, "skipped": skipped, "failed": [], "written": True,
            "rebuild": (["resume"] if any(a.startswith("R") for a in applied) else [])
                       + (["letter"] if any(a.startswith("L") for a in applied) else [])}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("review", type=Path)
    ap.add_argument("--skip", default="")
    args = ap.parse_args(argv)
    try:
        review = parse_review(args.review.read_text(encoding="utf-8"))
        out = apply(args.folder, review, {s.strip() for s in args.skip.split(",") if s.strip()})
    except (ReviewError, OSError, json.JSONDecodeError) as e:
        print(f"apply_review: error: {e}", file=sys.stderr)
        return 2
    out["verdict"] = review.get("verdict")
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 1 if out["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
