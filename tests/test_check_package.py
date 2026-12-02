"""tools/check_package.py: keyword vocabulary, posting sections, coverage, echoes, ATS."""

from __future__ import annotations

import json

import pytest

from tools import check_package as cp


@pytest.mark.parametrize("text,present,absent", [
    ("Strong C++ and Python skills", ["C++", "Python"], ["C"]),
    ("Experience in C, C++ or Rust", ["C", "C++", "Rust"], []),
    ("JavaScript and TypeScript", ["JavaScript", "TypeScript"], ["Java"]),
    ("Java (Spring Boot)", ["Java", "Spring Boot"], ["JavaScript"]),
    ("React Native apps", ["React Native"], ["React"]),
    ("Next.js dashboard", ["Next.js"], ["JavaScript"]),
    ("JS and HTML", ["JavaScript", "HTML"], []),
    ("Build RESTful APIs", ["REST API", "API"], []),
    ("the rest of the team", [], ["REST API"]),
    ("Spring 2027 term", [], ["Spring Boot"]),
    ("Go, Python or Java", ["Go"], []),
    ("Go beyond the basics", [], ["Go"]),
    ("CI/CD with GitHub Actions", ["CI/CD", "GitHub Actions", "GitHub"], ["Git"]),
])
def test_vocabulary_edges(text, present, absent):
    found = cp.find_keywords(text)
    for t in present:
        assert t in found, (text, t)
    for t in absent:
        assert t not in found, (text, t)


JD = """About the role
You will build internal tools.
What you bring: Python and SQL; experience with Docker is a plus.
Nice to have: Kubernetes, Go.
Location: Vancouver, BC. We use Jira.
"""


def test_sections_inline_labels_and_clauses():
    pri = cp.keyword_priorities(JD)
    assert pri["Python"] == "required" and pri["SQL"] == "required"
    assert pri["Docker"] == "preferred"          # "is a plus" demotes only its own clause
    assert pri["Kubernetes"] == "preferred" and pri["Go"] == "preferred"
    assert pri["Jira"] == "mentioned"            # "Location:" ended the nice-to-have block
    reqs = cp.requirement_lines(JD)
    assert reqs[0] == {"priority": "required", "text": "Python and SQL; experience with Docker is a plus."}


def test_keyword_status(monkeypatch):
    monkeypatch.setattr(cp, "fact_text", lambda: "Python, SQL, Docker, Jira (personal projects)")
    rows = {r["keyword"]: r["status"] for r in cp.keyword_report(
        JD, resume="Python and SQL", letter="I used Jira. I have not used Go.")}
    assert rows["Go"] == "gap_named_in_letter"
    assert rows["Python"] == "covered"
    assert rows["Docker"] == "missing_have_it"
    assert rows["Kubernetes"] == "missing_gap"
    assert rows["Jira"] == "covered_letter_only"


POSTING = ("You will help us ship a player with rewind, start-over and a choice of language tracks. "
           "Required: Python, SQL, Docker and Kubernetes experience. The team reviews code before it goes live.")


def test_echo_hits_and_exemptions():
    paras = [
        "I want to build a player with rewind, start-over and a choice of language tracks.",   # lift
        'Your list says "a player with rewind, start-over and a choice" and I have built one.',  # quoted
        "I have used Python, SQL, Docker and Kubernetes in projects.",                          # tool list
        "I am applying for the Junior Software Engineer Co-op Live Video role.",                 # job title
    ]
    hits = cp.echo_hits(paras, POSTING, title="Junior Software Engineer Co-op Live Video", company="Arbutus")
    assert [h["text"] for h in hits] == ["a player with rewind, start-over and a choice of language tracks"]
    assert hits[0]["words"] == 11


def test_short_overlap_is_not_an_echo():
    assert cp.echo_hits(["The team reviews my code."], POSTING) == []


def test_ats_check():
    good = ("Jordan Lee +1 604-555-0142 jordan.lee@example.com\n" + "Education UBC Expected May 2029\n" * 20)
    assert cp.ats_check(good) == []
    bad = good.replace("jordan.lee@example.com", "(cid:12)")
    problems = cp.ats_check(bad)
    assert any("email" in p for p in problems) and any("garbage" in p for p in problems)


def test_check_flags_stub_jd(tmp_path, monkeypatch):
    (tmp_path / "Lee_Jordan_Resume_X.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "letter.json").write_text(json.dumps({"paras": ["Hello there."]}))
    monkeypatch.setattr(cp, "pdf_text", lambda p: "jordan.lee@example.com 6045550142 2029 " * 20)
    r = cp.check(tmp_path, "Season: Summer 2027")
    assert r["jd_stub"] and r["must_fix"]
