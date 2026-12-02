"""Pytest wrapper around tools/build_letter.js (node + docx@8).

Validation tests need only node and node_modules; render tests also need
LibreOffice and poppler, and skip otherwise.
"""
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
SCRIPT = ROOT / "tools" / "build_letter.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (ROOT / "node_modules" / "docx").is_dir(),
    reason="needs node and `npm install`",
)
needs_render = pytest.mark.skipif(
    shutil.which("pdfinfo") is None
    or not (shutil.which("soffice") or Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").exists()),
    reason="needs LibreOffice and poppler",
)


def spec(name: str, tmp_path: Path, **overrides) -> Path:
    s = json.loads((FIXTURES / name).read_text())
    s["out"] = str(tmp_path / s["out"])
    s.update(overrides)
    p = tmp_path / "spec.json"
    p.write_text(json.dumps(s))
    return p


def run(spec_path: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(SCRIPT), str(spec_path), *extra], cwd=ROOT,
                          capture_output=True, text=True, timeout=300)


def doc_text(docx: Path) -> str:
    with zipfile.ZipFile(docx) as z:
        return z.read("word/document.xml").decode()


# ---- validation (no rendering) -------------------------------------------

def test_ubc_requires_job_number(tmp_path):
    r = run(spec("letter_ubc.json", tmp_path, re="Re: Software Developer Co-op"))
    assert r.returncode == 1 and "Job #" in r.stderr


def test_ubc_requires_sciencecoop_email(tmp_path):
    s = json.loads((FIXTURES / "letter_ubc.json").read_text())
    paras = [p.replace(" or through interviews@sciencecoop.ubc.ca", "") for p in s["paras"]]
    r = run(spec("letter_ubc.json", tmp_path, paras=paras))
    assert r.returncode == 1 and "interviews@sciencecoop.ubc.ca" in r.stderr


def test_external_rejects_ubc_conventions(tmp_path):
    r = run(spec("letter_external.json", tmp_path, re="Re: Developer (Job # 1)"))
    assert r.returncode == 1 and "external mode" in r.stderr


def test_rejects_banned_phrase(tmp_path):
    s = json.loads((FIXTURES / "letter_external.json").read_text())
    r = run(spec("letter_external.json", tmp_path, paras=["I am passionate about code."] + s["paras"][1:]))
    assert r.returncode == 1 and "banned phrase" in r.stderr


def test_rejects_bad_mode(tmp_path):
    r = run(spec("letter_external.json", tmp_path, mode="linkedin"))
    assert r.returncode == 1 and "mode must be" in r.stderr


# ---- real render ----------------------------------------------------------

@needs_render
@pytest.mark.parametrize("fixture,mode", [("letter_ubc.json", "ubc"), ("letter_external.json", "external")])
def test_builds_one_page_letter(tmp_path, fixture, mode):
    r = run(spec(fixture, tmp_path), "--preview")
    assert r.returncode == 0, r.stderr
    res = json.loads(r.stdout)
    assert res["pages"] == 1
    pdf = Path(res["pdf"])
    assert pdf.is_file() and Path(res["preview"]).is_file()
    assert re.search(r"^Pages:\s+1$", subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout, re.M)

    xml = doc_text(Path(res["docx"]))
    assert 'w:w="12240"' in xml and 'w:h="15840"' in xml           # Letter
    assert 'w:top="900"' in xml and 'w:left="1260"' in xml          # margins
    assert 'w:line="252"' in xml and 'w:after="140"' in xml         # body spacing
    assert 'w:after="220"' in xml and '<w:sz w:val="19"/>' in xml   # contact line 9.5pt
    assert '<w:sz w:val="32"/>' in xml                              # name 16pt
    if mode == "ubc":
        assert "Job #" in xml and "interviews@sciencecoop.ubc.ca" in xml
    else:
        assert "Job #" not in xml and "sciencecoop" not in xml


@needs_render
def test_fails_when_letter_exceeds_one_page(tmp_path):
    s = json.loads((FIXTURES / "letter_external.json").read_text())
    r = run(spec("letter_external.json", tmp_path, paras=s["paras"] * 4))
    assert r.returncode == 1 and "exactly 1 page" in r.stderr
