"""Print a base resume's text so the agent can write exact-match edits.

  python -m tools.resume_text SWE

One line per paragraph; ' ¦ ' marks a boundary between Word runs. A `find`
string for tools/build_resume.py must sit inside a single run (between ¦
marks), because the builder matches against the XML where runs are separate
elements.
"""

from __future__ import annotations

import re
import sys
import zipfile
from html import unescape
from pathlib import Path

from tools import candidate_profile

VARIANTS = {"SWE": "SWE", "AIML": "AIML", "AI/ML": "AIML", "DATA": "Data", "QA": "QA"}
_P = re.compile(r"<w:p[ >].*?</w:p>", re.S)
_R = re.compile(r"<w:r[ >].*?</w:r>", re.S)
_T = re.compile(r"<w:t(?: [^>]*)?>(.*?)</w:t>", re.S)


def paragraphs(xml: str) -> list[str]:
    out = []
    for p in _P.findall(xml):
        runs = []
        for r in _R.findall(p):
            t = "".join(unescape(x) for x in _T.findall(r))
            if "<w:tab/>" in r:
                t = t + "⇥" if t else "⇥"
            if t:
                runs.append(t)
        if runs:
            out.append(" ¦ ".join(runs))
    return out


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv or argv[0].upper() not in VARIANTS:
        print(f"usage: python -m tools.resume_text {{{'|'.join(sorted(set(VARIANTS.values())))}}}", file=sys.stderr)
        return 2
    path = candidate_profile.bases_dir() / f"Resume_Base_{VARIANTS[argv[0].upper()]}.docx"
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    for line in paragraphs(xml):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
