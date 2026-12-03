"""Make the public copy of this repo in a new folder, and check it for personal data.

  python -m tools.export_public --out ~/job-search-public [--force]

Copies every file git tracks (plus new files git doesn't ignore), except:
  - profile/ (the candidate's own files), always;
  - every path in .publicignore (private add-ons such as the SCOPE puller).
The copy has no git history: run `git init` there to start the public repo. Re-exporting
into an existing public clone with --force replaces every file but keeps its .git, so
`git -C <out> status` then shows exactly what changed for the public repo.

Then it checks the copy:
  - leaks: any personal value from the real profile (name, email, phone, links, address,
    employers, project names, Notion id...) found in any text file or .docx. Exit 1.
  - dangling: lines that still mention a left-out file. Reported, exit 0: reword them
    (a line that says "add-on" is a deliberate pointer to a private add-on and is skipped).
Prints a JSON summary.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import yaml

from tools import candidate_profile

ROOT = Path(__file__).resolve().parent.parent
IGNORE_FILE = ROOT / ".publicignore"
ALWAYS_OUT = ("profile/",)
MIN_NEEDLE = 5


def patterns() -> list[str]:
    out = list(ALWAYS_OUT)
    if IGNORE_FILE.exists():
        for line in IGNORE_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(line)
    return out


def excluded(path: str, pats: list[str]) -> bool:
    for p in pats:
        if p.endswith("/") and (path.startswith(p) or path == p[:-1]):
            return True
        if fnmatch.fnmatch(path, p):
            return True
    return False


def repo_files() -> list[str]:
    r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT,
                       capture_output=True, text=True, check=True)
    return sorted({f for f in r.stdout.split("\0") if f and (ROOT / f).is_file()})


# ---------------------------------------------------------------- leak needles
def _slug(v: str) -> str:
    return re.sub(r"[\s_]+", "-", v.strip().lower())


def repo_name() -> str:
    """This project's own name (pyproject.toml), e.g. "claude-job-search"."""
    m = re.search(r'^name\s*=\s*"([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def is_repo_name(v: str) -> bool:
    """True for the project's own name in any spelling ("Claude Job Search", "claude-job-search"):
    a profile may list this very repo as a project, and its name is public, not personal."""
    return bool(repo_name()) and _slug(v) == _slug(repo_name())


def needles() -> list[str]:
    """Personal values from the real profile (not profile.example) that must never appear."""
    c = candidate_profile.resume_content()
    s = candidate_profile.settings()
    vals: set[str] = {c.get("name", ""), s.get("file_stem", ""), s.get("notion_data_source", "") or "",
                      candidate_profile.email(), candidate_profile.phone_digits()}
    for item in c.get("contact") or []:
        vals.add(item["text"])
        for part in re.split(r"[/@]", item["text"]):
            if "." not in part and len(part) >= MIN_NEEDLE:
                vals.add(part)  # profile handles, e.g. the LinkedIn / GitHub user name
    for job in (c.get("jobs") or {}).values():
        vals.add(re.split(r"\s+(?:Co\.|Ltd\.|Inc\.|Technology\b|Technologies\b)", job.get("org", ""))[0])
    for proj in (c.get("projects") or {}).values():
        vals.add(proj.get("name", ""))
        if proj.get("link"):
            vals.update(seg for seg in proj["link"].split("/")[3:] if len(seg) >= MIN_NEEDLE)
    ans_path = candidate_profile.path("application_answers.yaml")
    if ans_path.exists():
        a = yaml.safe_load(ans_path.read_text(encoding="utf-8")) or {}
        name = a.get("name") or {}
        addr = (a.get("contact") or {}).get("address") or {}
        vals.update(str(name.get(k, "")) for k in ("legal_first", "legal_full"))
        vals.update(str(addr.get(k, "")) for k in ("street", "postal_code"))
    phone = candidate_profile.phone_digits()
    if len(phone) == 10:  # the common printed forms of the number
        vals.update({f"{phone[:3]}-{phone[3:6]}-{phone[6:]}", f"{phone[:3]} {phone[3:6]} {phone[6:]}"})
    return sorted(v.strip() for v in vals if v and v.strip() and v.strip().lower() != "ask"
                  and len(v.strip()) >= MIN_NEEDLE and not is_repo_name(v))


KEEP_ON_REFRESH = {".git", "node_modules", ".venv"}


def file_text(p: Path) -> str | None:
    if p.suffix == ".docx":
        try:
            with zipfile.ZipFile(p) as z:
                return " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml"))
        except zipfile.BadZipFile:
            return None
    data = p.read_bytes()
    if b"\0" in data[:4096]:
        return None  # binary (fonts, images)
    return data.decode("utf-8", "ignore")


def dangling_terms(left_out: list[str]) -> dict[str, re.Pattern]:
    """One pattern per left-out file: its path, its file name, or (for .py) its module name,
    as whole words (so a longer name that merely ends with it doesn't count)."""
    terms = {}
    for f in left_out:
        if f.startswith("profile/"):
            continue
        t = {f, Path(f).name}
        if f.endswith(".py"):
            t.add(f[:-3].replace("/", "."))
        terms[f] = re.compile(r"(?<![\w/.-])(?:" + "|".join(re.escape(x) for x in sorted(t)) + r")(?![\w-])")
    return terms


def export(out: Path, force: bool = False) -> dict:
    out = out.expanduser().resolve()
    if out == ROOT or ROOT in out.parents:
        raise SystemExit("export_public: --out must be outside the repo")
    if out.exists() and any(out.iterdir()):
        if not force:
            raise SystemExit(f"export_public: {out} is not empty (use --force to replace it)")
        for child in out.iterdir():  # replace everything but the public repo's .git and installed deps
            if child.name in KEEP_ON_REFRESH:
                continue
            shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    pats = patterns()
    files = repo_files()
    kept = [f for f in files if not excluded(f, pats)]
    left_out = [f for f in files if excluded(f, pats)]
    for f in kept:
        dst = out / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, dst)

    leaks, dangling = [], []
    lowered = [(n, n.lower()) for n in needles()]
    terms = dangling_terms(left_out)
    for f in kept:
        text = file_text(out / f)
        if text is None:
            continue
        low = text.lower()
        for n, nl in lowered:
            if nl in low:
                leaks.append({"file": f, "value": n})
        if f == ".publicignore":
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if "add-on" in line:
                continue
            for src, pat in terms.items():
                if pat.search(line):
                    dangling.append({"file": f, "line": i, "mentions": src})
                    break
    return {"out": str(out), "copied": len(kept), "left_out": left_out,
            "leaks": leaks, "dangling": dangling}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--force", action="store_true", help="replace a non-empty --out folder")
    args = ap.parse_args(argv)
    res = export(args.out, args.force)
    print(json.dumps(res, indent=1, ensure_ascii=False))
    if res["leaks"]:
        print(f"export_public: {len(res['leaks'])} personal value(s) found in the copy: do not publish",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
