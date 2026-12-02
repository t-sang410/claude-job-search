"""discover -> dedupe -> candidates -> decide lifecycle, against a temp DB."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from tools import db, decide, hunt, hunt_filter


@pytest.fixture
def conn(tmp_path, monkeypatch):
    p = tmp_path / "jobs.db"
    db.migrate(p)
    c = db.connect(p)
    monkeypatch.setattr(hunt_filter, "_tier_index", lambda: {"google": "top"})
    yield c
    c.close()


def raw(title, company, location, source="greenhouse", jd="A real job description. " * 30):
    return {"title": title, "company": company, "location": location, "source": source,
            "application_url": f"https://x/{company}/{title}".replace(" ", "-"), "jd_text": jd,
            "posting_date_text": "2026-11-27"}


def ingest(conn, rows):
    counts = Counter()
    for r in rows:
        hunt.process_raw(conn, r, counts)
    conn.commit()
    return counts


def decisions(conn):
    return {r["title"] + "@" + r["source"]: r["decision"]
            for r in conn.execute("SELECT title, source, decision FROM jobs")}


def test_filter_and_title_gate(conn):
    c = ingest(conn, [
        raw("Software Developer Co-op", "Clio", "Vancouver, BC"),
        raw("Software Engineering Intern", "NoName", "Austin, TX"),
        raw("Senior Software Engineer", "Clio", "Vancouver, BC"),  # title gate: never stored
    ])
    assert c["title_gate"] == 1 and c["passed"] == 1
    d = decisions(conn)
    assert d == {"Software Developer Co-op@greenhouse": "pending",
                 "Software Engineering Intern@greenhouse": "filtered"}


def test_cross_source_dedupe_prefers_real_jd(conn):
    ingest(conn, [
        raw("Software Engineering Intern", "Google", "Toronto, ON", source="simplify", jd="Terms: Summer 2027"),
        raw("Software Engineering Intern", "Google LLC", "Toronto, Ontario, Canada", source="greenhouse"),
    ])
    assert hunt.dedupe_pending(conn) == 1
    d = decisions(conn)
    assert d["Software Engineering Intern@greenhouse"] == "pending"
    assert d["Software Engineering Intern@simplify"] == "skip"


def test_github_list_rows_dedupe_and_are_stubs(conn, tmp_path):
    ingest(conn, [
        raw("Software Engineer Intern", "Roblox", "Vancouver, BC", source="negarprh",
            jd="Listed on negarprh/Canadian-Tech-Internships-2027"),
        raw("Software Engineer Intern", "Roblox", "Vancouver, BC, Canada", source="vansh", jd="Season: Summer 2027"),
        raw("Java Developer Co-op", "Global Relay", "Vancouver, BC", source="negarprh",
            jd="Listed on negarprh/Canadian-Tech-Internships-2027"),
    ])
    assert hunt.dedupe_pending(conn) == 1  # same Roblox role from two lists -> one pending row
    path, n = hunt.export_candidates(conn, tmp_path)
    cands = json.loads(path.read_text())
    assert n == 2 and all(c["jd_is_stub"] for c in cands)
    assert {c["source"] for c in cands} <= {"negarprh", "vansh"}


def test_dedupe_is_stable_across_runs(conn):
    ingest(conn, [
        raw("Cloud Engineer Intern", "Aptiv", "Toronto, ON", source="simplify", jd="Terms: Winter 2027"),
        raw("Cloud Engineer Intern", "Aptiv", "Toronto, Canada", source="vansh", jd="Season: Winter 2027"),
    ])
    assert hunt.dedupe_pending(conn) == 1
    first = decisions(conn)
    assert sorted(first.values()) == ["pending", "skip"]
    assert hunt.dedupe_pending(conn) == 0   # second run must not skip the keeper
    assert decisions(conn) == first
    ingest(conn, [raw("Cloud Engineer Intern", "Aptiv", "Toronto, Ontario", source="negarprh", jd="Listed")])
    hunt.dedupe_pending(conn)                # a third copy arriving later is skipped, keeper stays
    assert list(decisions(conn).values()).count("pending") == 1


def test_same_title_in_another_region_is_not_a_duplicate(conn):
    ingest(conn, [
        raw("Software Development Engineer Intern", "Google", "Mountain View, CA", source="simplify", jd="Terms: Summer"),
        raw("Software Development Engineer Intern", "Google", "Vancouver, BC, Canada", source="vansh", jd="Season: Summer"),
    ])
    assert hunt.dedupe_pending(conn) == 0


def test_rescrape_does_not_reset_agent_decision(conn):
    r = raw("Data Science Co-op", "Wealthsimple", "Toronto, ON")
    ingest(conn, [r])
    jid = conn.execute("SELECT id FROM jobs").fetchone()[0]
    decide.batch(conn, [{"id": jid, "decision": "skip", "reason": "weak fit"}])
    ingest(conn, [r])
    assert conn.execute("SELECT decision FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "skip"


def test_candidates_export_and_full_lifecycle(conn, tmp_path):
    ingest(conn, [raw("ML Intern", "Cohere", "Toronto, ON"),
                  raw("Software Developer Co-op", "Clio", "Vancouver, BC")])
    path, n = hunt.export_candidates(conn, tmp_path)
    cands = json.loads(path.read_text())
    assert n == 2 and cands[0]["region"] == "vancouver"  # Vancouver sorts first
    ids = {c["company"]: c["id"] for c in cands}

    out = decide.batch(conn, [
        {"id": ids["Clio"], "decision": "apply", "variant": "SWE", "reason": "strong fit"},
        {"id": ids["Cohere"], "decision": "apply"},  # missing variant -> error
    ])
    assert out["apply"] == 1 and len(out["errors"]) == 1
    assert [q["company"] for q in decide.queue(conn)] == ["Clio"]

    decide.mark(conn, ids["Clio"], "built", output_dir="output/x", notion_page_id="p1")
    assert decide.queue(conn) == []
    s = decide.summary(conn, "2000-01-01")
    assert [b["company"] for b in s["built"]] == ["Clio"] and s["still_pending"] == 1


def test_mark_requires_queue(conn):
    ingest(conn, [raw("ML Intern", "Cohere", "Toronto, ON")])
    jid = conn.execute("SELECT id FROM jobs").fetchone()[0]
    with pytest.raises(SystemExit):
        decide.mark(conn, jid, "built", output_dir="x")


def test_claim_is_exclusive_and_stale_claims_return(conn):
    ingest(conn, [raw("ML Intern", "Cohere", "Toronto, ON")])
    jid = conn.execute("SELECT id FROM jobs").fetchone()[0]
    decide.batch(conn, [{"id": jid, "decision": "apply", "variant": "AIML"}])
    assert decide.claim(conn, jid) is True
    assert decide.claim(conn, jid) is False          # second run can't take it
    assert decide.queue(conn) == []                   # fresh claim stays out of the queue
    conn.execute("UPDATE jobs SET built_at=datetime('now','-5 hours') WHERE id=?", (jid,))
    assert [q["id"] for q in decide.queue(conn)] == [jid]  # stale claim released
    decide.claim(conn, jid)
    decide.mark(conn, jid, "built", output_dir="out")
    assert conn.execute("SELECT decision FROM jobs WHERE id=?", (jid,)).fetchone()[0] == "built"


def test_resume_text_marks_runs():
    from tools.resume_text import paragraphs
    xml = ('<w:p><w:r><w:t>Languages: </w:t></w:r><w:r><w:t xml:space="preserve">Python, Java</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>Acme &amp; Co</w:t></w:r><w:r><w:tab/></w:r></w:p>')
    assert paragraphs(xml) == ["Languages:  ¦ Python, Java", "Acme & Co ¦ ⇥"]


def test_dedupe_key_ignores_bracket_tags_and_places():
    a = hunt.dedupe_key("Roblox", "[Summer 2027 Canada] Software Engineer Intern, Engine")
    b = hunt.dedupe_key("Roblox", "Software Engineer Intern - Engine")
    assert a == b
    assert hunt.dedupe_key("Roblox", "Software Engineer Intern - Engine") != hunt.dedupe_key("Roblox", "Data Science Intern")


def test_candidates_flag_same_role_decided_in_another_region(conn, tmp_path):
    ingest(conn, [raw("Software Engineering Intern", "Google", "Mountain View, CA")])
    us_id = conn.execute("SELECT id FROM jobs").fetchone()[0]
    decide.batch(conn, [{"id": us_id, "decision": "apply", "variant": "SWE", "reason": "fit"}])
    ingest(conn, [raw("Software Engineering Intern", "Google", "Vancouver, BC", source="vansh", jd="Season: Summer")])
    path, n = hunt.export_candidates(conn, tmp_path)
    (cand,) = json.loads(path.read_text())
    assert cand["region"] == "vancouver"
    assert cand["same_role_elsewhere"] == [{"id": us_id, "region": "us", "decision": "apply"}]


def test_list_stub_never_overwrites_a_real_jd(conn):
    real = raw("Software Engineer, Intern", "Stripe", "Dublin, Ireland")
    ingest(conn, [real])
    stub = dict(real, source="europe", jd_text="Listed on Emjumaev/FAANG-2027-Internships-Tracker-Europe")
    counts = ingest(conn, [stub])
    assert counts["db_kept"] == 1
    row = conn.execute("SELECT source, jd_text FROM jobs").fetchone()
    assert row["source"] == "greenhouse" and len(row["jd_text"]) > 400


def test_kept_row_is_judged_on_its_real_jd(conn):
    real = raw("Software Engineer Intern", "Google", "Seattle, WA",
               jd="Build things. " * 40 + "Applicants must be U.S. citizens.")
    ingest(conn, [real])
    ingest(conn, [dict(real, source="vansh", jd_text="Season: Summer 2027")])
    assert conn.execute("SELECT decision FROM jobs").fetchone()[0] == "filtered"


def test_bilingual_title_matches_english_copy():
    a = hunt.dedupe_key("Tower Research Capital",
                        "Stagiaire en développement de logiciels (été 2027) / Software Developer Intern (Summer 2027)")
    b = hunt.dedupe_key("Tower Research Capital", "Software Developer Intern")
    assert a == b
    # a plain "A / B" title isn't split
    assert hunt.dedupe_key("X", "Software / Hardware Engineer Intern") != hunt.dedupe_key("X", "Hardware Engineer Intern")


def test_candidates_list_cities_of_merged_copies(conn, tmp_path):
    ingest(conn, [
        raw("Software Engineer, Intern", "Google", "Dublin, Ireland"),
        raw("Software Engineer, Intern", "Google", "London, United Kingdom"),
    ])
    assert hunt.dedupe_pending(conn) == 1
    path, n = hunt.export_candidates(conn, tmp_path)
    (cand,) = json.loads(path.read_text())
    assert n == 1 and len(cand["also_listed_in"]) == 1
    assert {cand["location"], *cand["also_listed_in"]} == {"Dublin, Ireland", "London, United Kingdom"}
