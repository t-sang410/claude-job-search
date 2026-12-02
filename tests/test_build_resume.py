"""Tests for tools/build_resume.py.

Pure edit-logic tests always run. Render tests build a real package from the
SWE base and need LibreOffice + poppler + the base resumes; they skip otherwise.
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tools import build_resume as br

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
SWE_BASE = br.default_base_dir() / "Resume_Base_SWE.docx"

needs_render = pytest.mark.skipif(
    not SWE_BASE.is_file() or shutil.which("pdfinfo") is None
    or not (shutil.which("soffice") or Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").exists()),
    reason="needs base resumes, LibreOffice and poppler",
)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---- edit logic -----------------------------------------------------------

def test_apply_edits_escapes_plain_text():
    xml = "<w:t>Data Structures &amp; Algorithms, Systems</w:t>"
    out = br.apply_edits(xml, [{"find": "Data Structures & Algorithms, Systems", "replace": "Systems, A & B"}])
    assert out == "<w:t>Systems, A &amp; B</w:t>"


def test_apply_edits_rejects_missing_match():
    with pytest.raises(br.BuildError, match="matched 0 times"):
        br.apply_edits("<w:t>Python</w:t>", [{"find": "Rust", "replace": "Go"}])


def test_apply_edits_rejects_multiple_matches():
    with pytest.raises(br.BuildError, match="matched 2 times"):
        br.apply_edits("<w:t>SQL</w:t><w:t>SQL</w:t>", [{"find": "SQL", "replace": "Postgres"}])


def test_apply_edits_raw_mode():
    out = br.apply_edits("<w:t>a</w:t>", [{"find": "<w:t>a</w:t>", "replace": "<w:t>b</w:t>", "raw": True}])
    assert out == "<w:t>b</w:t>"


def test_check_well_formed_rejects_broken_xml():
    with pytest.raises(br.BuildError, match="well-formed"):
        br.check_well_formed("<a><b></a>")


def test_load_edits_validates_shape(tmp_path):
    f = tmp_path / "e.json"
    f.write_text(json.dumps({"find": "x"}))
    with pytest.raises(br.BuildError, match="JSON list"):
        br.load_edits(f)
    f.write_text(json.dumps([{"find": "", "replace": "y"}]))
    with pytest.raises(br.BuildError, match="empty"):
        br.load_edits(f)


def test_unknown_variant():
    with pytest.raises(br.BuildError, match="unknown variant"):
        br.base_path("Frontend")


# ---- real render ----------------------------------------------------------

@needs_render
def test_build_sample_swe_package(tmp_path):
    before = {p.name: sha(p) for p in br.default_base_dir().glob("Resume_Base_*.docx")}
    edits = br.load_edits(FIXTURES / "resume_edits_swe.json")

    res = br.build("SWE", edits, tmp_path, name="Lee_Jordan_Resume_Sample", preview=True)

    assert res["pages"] == 1
    docx, pdf = Path(res["docx"]), Path(res["pdf"])
    assert docx.is_file() and pdf.is_file() and Path(res["preview"]).is_file()
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    assert re.search(r"^Pages:\s+1$", out, re.M)

    with zipfile.ZipFile(docx) as z:
        xml = z.read("word/document.xml").decode()
    for e in edits:
        assert br.escape(e["replace"]) in xml
    assert 'w:pos="10800"' in xml and "<w:tab/>" in xml  # right tab stops kept

    after = {p.name: sha(p) for p in br.default_base_dir().glob("Resume_Base_*.docx")}
    assert after == before, "base resumes must never be modified"


@needs_render
def test_cli_fails_on_bad_edit_and_writes_nothing(tmp_path):
    edits = tmp_path / "e.json"
    edits.write_text(json.dumps([{"find": "COBOL", "replace": "Rust"}]))
    r = subprocess.run([sys.executable, "tools/build_resume.py", "--variant", "SWE", "--edits", str(edits),
                        "--out-dir", str(tmp_path / "out")], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 1 and "matched 0 times" in r.stderr
    assert not list((tmp_path / "out").glob("*.docx"))


@needs_render
def test_cli_fails_when_resume_spills_to_two_pages(tmp_path):
    filler = "Python, " * 400
    edits = tmp_path / "e.json"
    edits.write_text(json.dumps([{"find": "Python, Java, TypeScript / JavaScript, SQL, C", "replace": filler}]))
    r = subprocess.run([sys.executable, "tools/build_resume.py", "--variant", "SWE", "--edits", str(edits),
                        "--out-dir", str(tmp_path)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 1 and "exactly 1 page" in r.stderr
