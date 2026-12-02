"""decide fill-batch / application: which built packages get filled next, and status tracking."""

from __future__ import annotations

import pytest

from tools import db, decide


@pytest.fixture
def conn(tmp_path):
    p = tmp_path / "jobs.db"
    db.migrate(p)
    c = db.connect(p)
    yield c
    c.close()


def add(conn, company, title="Software Developer Co-op", region="vancouver", deadline=None, source="greenhouse",
        url="https://boards.greenhouse.io/x/1", jd="", decision="built"):
    n = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    conn.execute(
        """INSERT INTO jobs (company, title, title_normalized, upsert_key, source, scraped_date, region, deadline,
                             application_url, jd_text, decision, output_dir, built_at,
                             first_seen_date, last_seen_date)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'),'2026-12-01','2026-12-01')""",
        (company, title, title.lower(), f"k{n}", source, "2026-12-01", region, deadline, url, jd, decision, f"out/{n}"))
    conn.commit()
    return conn.execute("SELECT max(id) FROM jobs").fetchone()[0]


def test_order_cap_and_exclusions(conn):
    a = add(conn, "Ideon", deadline="2026-12-02")
    b = add(conn, "Qualcomm", region="toronto")
    c = add(conn, "Qualcomm", title="ML Intern", region="toronto")
    add(conn, "Qualcomm", title="Firmware Intern", region="toronto")          # 3rd Qualcomm: over the cap
    d = add(conn, "Clio", region="vancouver")
    add(conn, "Old Co", deadline="2026-11-20")                                 # closed
    add(conn, "LinkedIn Co", url="https://www.linkedin.com/jobs/view/1")      # never automated
    add(conn, "Queued Co", decision="apply")                                   # not built yet
    ids = [r["id"] for r in decide.fill_batch(conn, 10, today="2026-12-02")]
    assert ids == [a, d, b, c]


def test_today_fills_count_toward_the_company_cap(conn):
    x = add(conn, "Qualcomm")
    decide.set_application(conn, x, "filled")
    y = add(conn, "Qualcomm", title="ML Intern")
    add(conn, "Qualcomm", title="Firmware Intern")
    today = conn.execute("SELECT substr(filled_at,1,10) FROM jobs WHERE id=?", (x,)).fetchone()[0]
    assert [r["id"] for r in decide.fill_batch(conn, 10, today=today)] == [y]


def test_routes():
    scope = {"source": "scope", "jd_text": "Application procedure: Through UBC Science Co-op. Employer asks for a note."}
    emp = {"source": "scope", "jd_text": "Application procedure: Through employer website (careers page); click 'I intend to apply'."}
    assert decide.apply_route(scope) == "scope"
    assert decide.apply_route(emp) == "employer"
    assert decide.apply_route({"source": "lever", "application_url": "https://jobs.lever.co/x"}) == "employer"
    assert decide.apply_route({"source": "vansh", "application_url": "https://www.linkedin.com/jobs/1"}) == "linkedin"


def test_status_tracking(conn):
    x = add(conn, "Clio")
    decide.set_application(conn, x, "needs_you", note="Workday account")
    decide.set_application(conn, x, "submitted")
    r = conn.execute("SELECT application_status, application_note, submitted_at FROM jobs WHERE id=?", (x,)).fetchone()
    assert r[0] == "submitted" and r[1] == "Workday account" and r[2]
    q = add(conn, "Queued", decision="apply")
    with pytest.raises(SystemExit):
        decide.set_application(conn, q, "filled")
