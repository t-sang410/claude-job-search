"""Where the candidate's own files live, and the few facts the tools need from them.

Everything personal sits in one folder, outside git:

    profile/                    (git-ignored; override with JOB_PROFILE_DIR=/some/dir)
      profile.yaml              file stem, letter contact line, base-resume folder, Notion data source
      candidate.yaml            graduation, work authorization, skills (deciding and the package check)
      resume_content.yaml       source of truth for the base resumes and the bullet bank
      facts.md                  fixed facts: what the candidate has and hasn't done (honesty checks)
      application_answers.yaml  standard answers for application forms
      assets/footer.png         optional footer image on the base resumes

`profile.example/` holds the same files for a fictional student: copy it to `profile/`
and replace everything. The tests run against `profile.example/`.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = ROOT / "profile.example"


class ProfileError(RuntimeError):
    pass


def profile_dir() -> Path:
    d = Path(os.environ.get("JOB_PROFILE_DIR") or ROOT / "profile")
    if not d.is_absolute():
        d = ROOT / d
    if not (d / "profile.yaml").is_file():
        raise ProfileError(f"no profile at {d}: copy profile.example/ to profile/ and fill it in "
                           "(or set JOB_PROFILE_DIR)")
    return d


def path(name: str) -> Path:
    """A file inside the profile folder, e.g. path("candidate.yaml")."""
    return profile_dir() / name


@lru_cache(maxsize=None)
def _load(p: str) -> dict:
    return yaml.safe_load(Path(p).read_text(encoding="utf-8")) or {}


def settings() -> dict:
    return _load(str(path("profile.yaml")))


def resume_content() -> dict:
    return _load(str(path("resume_content.yaml")))


def name() -> str:
    return resume_content()["name"]


def file_stem() -> str:
    """Prefix of every generated file: <stem>_Resume_*.pdf, <stem>_CoverLetter_*.pdf."""
    return settings()["file_stem"]


def email() -> str:
    for item in resume_content().get("contact") or []:
        if "@" in item["text"]:
            return item["text"]
    raise ProfileError("resume_content.yaml contact has no email")


def phone_digits() -> str:
    for item in resume_content().get("contact") or []:
        digits = re.sub(r"\D", "", item["text"])
        if item["text"].lstrip().startswith(("+", "(")) and len(digits) >= 7:
            return digits[-10:] if len(digits) > 10 else digits
    raise ProfileError("resume_content.yaml contact has no phone number")


def bases_dir() -> Path:
    """Folder of the four Resume_Base_<Variant>.docx files (COOP_BASES_DIR wins)."""
    env = os.environ.get("COOP_BASES_DIR")
    d = Path(env) if env else Path(settings().get("bases_dir") or "bases")
    return d if d.is_absolute() else profile_dir() / d
