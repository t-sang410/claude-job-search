"""tools/bullet_bank.py: ids, aliases, validation, repeated facts, generation.

Runs against the fictional profile in profile.example/ (tests/conftest.py)."""

from __future__ import annotations

import json
import shutil

import pytest

from tools import bullet_bank as bb


def test_every_variant_bullet_is_in_the_bank():
    entries, alias = bb.bank()
    c = bb.content()
    for v in bb.VARIANTS:
        for job, bullets in c["variants"][v]["jobs"].items():
            for n, _ in enumerate(bullets):
                assert alias[f"{job}.{v}.{n}"] in entries
        for key, bullets in c["variants"][v]["projects"].items():
            for n, _ in enumerate(bullets):
                assert alias[f"{key}.{v}.{n}"] in entries


def test_shared_text_has_one_canonical_id():
    entries, alias = bb.bank()
    # the matching-service bullet is identical in all four variants (second in QA)
    assert alias["acme.AIML.0"] == alias["acme.Data.0"] == alias["acme.QA.1"] == "acme.SWE.0"
    assert set(entries["acme.SWE.0"]["sources"]) >= {"SWE.0", "AIML.0", "Data.0", "QA.1"}


def test_bank_section_bullets_get_bank_ids():
    entries, alias = bb.bank()
    assert entries[alias["shelfscan.bank.0"]]["text"].startswith("Deployed the app on an **AWS** EC2")


def test_defaults_when_nothing_selected():
    r = bb.resolve({"variant": "QA"})
    c = bb.content()
    assert [k for k, _ in r["projects"]] == list(c["variants"]["QA"]["projects"])
    assert len(r["jobs"]["acme"]) == len(c["variants"]["QA"]["jobs"]["acme"])
    assert "library" not in r["jobs"]  # a job without variant bullets keeps its own


def test_job_selection_by_its_key():
    r = bb.resolve({"variant": "SWE", "acme": ["acme.QA.2", "acme.SWE.0"]})
    assert r["jobs"]["acme"][0].startswith("Made **GitHub Actions** run the test suite")


@pytest.mark.parametrize("sel,msg", [
    ({"variant": "PM"}, "variant"),
    ({"variant": "SWE", "projects": [{"key": "pathfinder", "bullets": ["shelfscan.SWE.0"]}]}, "belongs to shelfscan"),
    ({"variant": "SWE", "projects": [{"key": "shelfscan", "bullets": ["shelfscan.XYZ.9"]}]}, "unknown bullet"),
    ({"variant": "SWE", "projects": [{"key": "nope", "bullets": []}]}, "unknown project"),
    ({"variant": "SWE", "projects": [{"key": "shelfscan", "bullets": ["shelfscan.SWE.1", "shelfscan.SWE.1"]}]}, "twice"),
    ({"variant": "SWE", "projects": [{"key": "shelfscan", "bullets": ["shelfscan.SWE.0", "shelfscan.SWE.1", "shelfscan.QA.0"]}]}, "at most 2"),
    ({"variant": "SWE", "projects": []}, "at least one project"),
    ({"variant": "SWE", "acme": ["acme.SWE.0", "acme.SWE.1", "acme.SWE.2", "acme.AIML.1", "acme.QA.2"]}, "at most 4"),
    ({"variant": "SWE", "nosuchjob": ["acme.SWE.0"]}, "unknown key"),
])
def test_resolve_rejects(sel, msg):
    with pytest.raises(bb.BankError, match=msg):
        bb.resolve(sel)


def test_mixing_variants_and_repeated_fact_warning():
    r = bb.resolve({"variant": "SWE", "acme": ["acme.SWE.1", "acme.QA.0"], "projects": [
        {"key": "tidecast", "bullets": ["tidecast.AIML.0", "tidecast.AIML.1"]}]})
    assert r["projects"][0][1][0].startswith("Trained a **scikit-learn** gradient-boosting model")
    assert any(w.startswith("acme") and "40%" in w for w in r["warnings"])
    assert not any(w.startswith("tidecast") for w in r["warnings"])


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_build_writes_tailored_base(tmp_path):
    (tmp_path / "bullets.json").write_text(json.dumps({"variant": "SWE", "acme": ["acme.QA.2"], "projects": [
        {"key": "pathfinder", "bullets": ["pathfinder.SWE.0"]}]}))
    out = bb.build(tmp_path)
    assert out["projects"] == ["pathfinder"] and (tmp_path / bb.TAILORED_NAME).stat().st_size > 1000
    resolved = json.loads((tmp_path / "_bullets_resolved.json").read_text())
    assert resolved["jobs"]["acme"] == [bb.bank()[0]["acme.QA.2"]["text"]]
