"""Generated base resumes: one page each, tailorable phrases in single runs, --spoken works."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tools import build_resume, candidate_profile
from tools.resume_text import paragraphs

ROOT = Path(__file__).resolve().parent.parent
CONTENT = candidate_profile.resume_content()  # profile.example (tests/conftest.py)
VARIANTS = ["SWE", "AIML", "Data", "QA"]

needs_tools = pytest.mark.skipif(
    not (shutil.which("node") and Path("/opt/homebrew/bin/soffice").exists() and shutil.which("pdfinfo")),
    reason="needs node, LibreOffice and poppler",
)


@pytest.fixture(scope="module")
def bases(tmp_path_factory):
    out = tmp_path_factory.mktemp("bases")
    res = subprocess.run(["node", str(ROOT / "tools" / "make_base_resume.js"), "--out-dir", str(out)],
                         capture_output=True, text=True, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    return out


def doc_paragraphs(docx: Path) -> list[str]:
    xml = subprocess.run(["unzip", "-p", str(docx), "word/document.xml"], capture_output=True, text=True).stdout
    return paragraphs(xml)


@needs_tools
@pytest.mark.parametrize("variant", VARIANTS)
def test_single_run_phrases(bases, variant):
    paras = doc_paragraphs(bases / f"Resume_Base_{variant}.docx")
    assert CONTENT["availability"] in paras  # whole line, one run
    for label, value in CONTENT["variants"][variant]["skills"]:
        assert f"{label} ¦ :  ¦ {value}" in paras, label
    assert f"Relevant Coursework ¦ :  ¦ {CONTENT['variants'][variant]['coursework']}" in paras


@needs_tools
@pytest.mark.parametrize("variant", VARIANTS)
def test_one_page_with_and_without_spoken(bases, variant, tmp_path):
    edits = tmp_path / "edits.json"
    edits.write_text(json.dumps([{"find": CONTENT["availability"], "replace": "Available for a Summer 2027 internship"}]))
    for spoken in (False, True):
        r = build_resume.build(variant, build_resume.load_edits(edits), tmp_path, name=f"t_{spoken}",
                               base_dir=bases, spoken=spoken)
        assert r["pages"] == 1
    text = subprocess.run(["pdftotext", str(tmp_path / "t_True.pdf"), "-"], capture_output=True, text=True).stdout
    assert "Spoken: " + CONTENT["spoken"] in text
    assert "Spoken" not in subprocess.run(["pdftotext", str(tmp_path / "t_False.pdf"), "-"],
                                          capture_output=True, text=True).stdout
    fonts = subprocess.run(["pdffonts", str(tmp_path / "t_True.pdf")], capture_output=True, text=True).stdout
    assert "LMRoman10" in fonts  # bundled font actually loaded, not a substitute


def test_add_spoken_line_clones_last_paragraph():
    xml = ('<w:body><w:p><w:r><w:t>Platforms</w:t></w:r><w:r><w:t xml:space="preserve">: </w:t></w:r>'
           '<w:r><w:t>AWS</w:t></w:r></w:p><w:sectPr/></w:body>')
    out = build_resume.add_spoken_line(xml, "Cantonese & English")
    assert out.count("<w:p>") == 2
    assert "<w:t>Spoken</w:t>" in out and "<w:t>Cantonese &amp; English</w:t>" in out
    assert out.index("Spoken") < out.index("<w:sectPr")
