"""Build a tailored one-page resume (docx + PDF) from a base resume.

Applies exact-match phrase edits to ``word/document.xml`` of a base docx,
re-zips it, renders it to PDF with LibreOffice, and fails unless the PDF is
exactly one page. The base files are only ever read, never written.

Usage:
    python tools/build_resume.py --variant SWE --edits edits.json --out-dir out/ \
        [--name Doe_Jane_Resume_Acme] [--base-dir DIR | --base FILE.docx] [--preview]

``edits.json`` is a list of ``{"find": ..., "replace": ...}`` objects (3–6 per
the application-package skill). ``find``/``replace`` are plain document text
and are XML-escaped before matching (so write ``&``, not ``&amp;``). Add
``"raw": true`` to an edit to match raw XML instead. Every ``find`` must match
exactly once in the document as it stands when that edit is applied.

Prints a JSON summary ({docx, pdf, pages, preview}) on success; exits non-zero
with a message on any failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.dom.minidom
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script too
from tools import candidate_profile  # noqa: E402


def default_base_dir() -> Path:
    """The profile's base-resume folder (profile.yaml bases_dir; COOP_BASES_DIR wins)."""
    return candidate_profile.bases_dir()
VARIANTS = {"SWE": "SWE", "AIML": "AIML", "AI/ML": "AIML", "DATA": "Data", "QA": "QA"}
DOC_XML = "word/document.xml"
# LibreOffice ignores fonts installed on the Mac but loads <profile>/user/fonts,
# so the resume font (LM Roman 10) is copied into each throwaway profile.
FONTS_DIR = Path(__file__).resolve().parent.parent / "config" / "assets" / "fonts"
SPOKEN_LABEL = "Spoken"


class BuildError(Exception):
    """Raised for any condition that must stop the build."""


def base_path(variant: str, base_dir: Path | None = None) -> Path:
    base_dir = Path(base_dir) if base_dir else default_base_dir()
    key = VARIANTS.get(variant.strip().upper())
    if key is None:
        raise BuildError(f"unknown variant {variant!r}; expected one of SWE, AIML, Data, QA")
    path = base_dir / f"Resume_Base_{key}.docx"
    if not path.is_file():
        raise BuildError(f"base resume not found: {path}")
    return path


def load_edits(path: Path) -> list[dict]:
    try:
        edits = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BuildError(f"cannot read edits file {path}: {exc}") from exc
    if not isinstance(edits, list):
        raise BuildError("edits file must contain a JSON list of {find, replace}")
    for i, e in enumerate(edits):
        if not isinstance(e, dict) or not isinstance(e.get("find"), str) or not isinstance(e.get("replace"), str):
            raise BuildError(f"edit #{i} must be an object with string 'find' and 'replace'")
        if not e["find"]:
            raise BuildError(f"edit #{i} has an empty 'find'")
    return edits


def apply_edits(xml: str, edits: list[dict]) -> str:
    """Apply each edit in order; each ``find`` must occur exactly once."""
    for i, e in enumerate(edits):
        raw = bool(e.get("raw"))
        find = e["find"] if raw else escape(e["find"])
        replace = e["replace"] if raw else escape(e["replace"])
        count = xml.count(find)
        if count != 1:
            hint = " (text split across runs? check the run boundaries)" if count == 0 else ""
            raise BuildError(f"edit #{i}: find {e['find']!r} matched {count} times, expected exactly 1{hint}")
        xml = xml.replace(find, replace)
    return xml


def spoken_languages() -> str:
    import yaml  # only needed for --spoken
    return yaml.safe_load(candidate_profile.path("resume_content.yaml").read_text(encoding="utf-8"))["spoken"]


def add_spoken_line(xml_text: str, value: str) -> str:
    """Append a 'Spoken: …' line after the last paragraph (the last Technical Skills line),
    cloning that paragraph so the formatting matches. Used for Hong Kong roles."""
    body_end = xml_text.rfind("<w:sectPr")
    last_p = xml_text.rfind("<w:p>", 0, body_end)
    last_p = max(last_p, xml_text.rfind("<w:p ", 0, body_end))
    end = xml_text.find("</w:p>", last_p) + len("</w:p>")
    if last_p < 0 or end <= last_p:
        raise BuildError("--spoken: could not find the last skills line")
    para = xml_text[last_p:end]
    texts = list(re.finditer(r"(<w:t(?: [^>]*)?>)([^<]*)(</w:t>)", para))
    if len(texts) < 2:
        raise BuildError("--spoken: last paragraph is not a 'Label: list' skills line")
    first, last = texts[0], texts[-1]
    clone = (para[:first.start(2)] + SPOKEN_LABEL + para[first.end(2):last.start(2)]
             + escape(value) + para[last.end(2):])
    return xml_text[:end] + clone + xml_text[end:]


def check_well_formed(xml_text: str) -> None:
    try:
        xml.dom.minidom.parseString(xml_text.encode("utf-8"))
    except Exception as exc:
        raise BuildError(f"edited document.xml is not well-formed XML: {exc}") from exc


def rezip(src_dir: Path, out_docx: Path) -> None:
    """Re-zip like ``cd src_dir && zip -X -r out.docx .``."""
    if out_docx.exists():
        out_docx.unlink()
    zip_bin = shutil.which("zip")
    if zip_bin is None:
        raise BuildError("`zip` not found on PATH")
    res = subprocess.run([zip_bin, "-X", "-r", "-q", str(out_docx), "."], cwd=src_dir, capture_output=True, text=True)
    if res.returncode != 0:
        raise BuildError(f"zip failed: {res.stderr.strip()}")


def soffice_bin() -> str:
    for cand in (shutil.which("soffice"), "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if cand and Path(cand).exists():
            return cand
    raise BuildError("LibreOffice `soffice` not found (brew install --cask libreoffice)")


def render_pdf(docx: Path, out_dir: Path) -> Path:
    """Convert docx -> PDF headless, using a throwaway profile so it never clashes with a running LibreOffice."""
    with tempfile.TemporaryDirectory(prefix="lo_profile_") as profile:
        if FONTS_DIR.is_dir():
            shutil.copytree(FONTS_DIR, Path(profile) / "user" / "fonts")
        cmd = [
            soffice_bin(), f"-env:UserInstallation=file://{profile}", "--headless", "--norestore",
            "--convert-to", "pdf", "--outdir", str(out_dir), str(docx),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    pdf = out_dir / (docx.stem + ".pdf")
    if res.returncode != 0 or not pdf.is_file():
        raise BuildError(f"soffice conversion failed ({res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
    return pdf


def pdf_pages(pdf: Path) -> int:
    if shutil.which("pdfinfo") is None:
        raise BuildError("`pdfinfo` not found (brew install poppler)")
    res = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True)
    m = re.search(r"^Pages:\s+(\d+)", res.stdout, re.M)
    if res.returncode != 0 or not m:
        raise BuildError(f"pdfinfo failed on {pdf}: {res.stderr.strip()}")
    return int(m.group(1))


def render_preview(pdf: Path) -> Path:
    prefix = pdf.with_suffix("")
    res = subprocess.run(["pdftoppm", "-png", "-r", "80", "-f", "1", "-l", "1", "-singlefile", str(pdf), str(prefix)],
                         capture_output=True, text=True)
    png = prefix.with_suffix(".png")
    if res.returncode != 0 or not png.is_file():
        raise BuildError(f"pdftoppm failed: {res.stderr.strip()}")
    return png


def build(variant: str, edits: list[dict], out_dir: Path, name: str | None = None,
          base_dir: Path | None = None, preview: bool = False, spoken: bool = False,
          base_file: Path | None = None) -> dict:
    # base_file: a tailored base from tools/bullet_bank.py build (chosen bank bullets)
    base = Path(base_file).resolve() if base_file else base_path(variant, base_dir).resolve()
    if not base.is_file():
        raise BuildError(f"base resume not found: {base}")
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    name = name or f"{candidate_profile.file_stem()}_Resume_{VARIANTS[variant.strip().upper()]}"
    out_docx = out_dir / f"{name}.docx"
    if out_docx == base or out_docx.parent == base.parent and out_docx.name.startswith("Resume_Base_"):
        raise BuildError("refusing to write over a base resume; pick another --out-dir or --name")

    with tempfile.TemporaryDirectory(prefix="resume_build_") as tmp:
        work = Path(tmp) / "docx"
        subprocess.run(["unzip", "-q", str(base), "-d", str(work)], check=True)
        doc = work / DOC_XML
        new_xml = apply_edits(doc.read_text(encoding="utf-8"), edits)
        if spoken:
            new_xml = add_spoken_line(new_xml, spoken_languages())
        check_well_formed(new_xml)
        doc.write_text(new_xml, encoding="utf-8")
        tmp_docx = Path(tmp) / out_docx.name
        rezip(work, tmp_docx)
        shutil.copyfile(tmp_docx, out_docx)

    pdf = render_pdf(out_docx, out_dir)
    pages = pdf_pages(pdf)
    if pages != 1:
        raise BuildError(f"{pdf} has {pages} pages; resume must be exactly 1 page (shorten the line you lengthened)")
    result = {"docx": str(out_docx), "pdf": str(pdf), "pages": pages, "preview": None}
    if preview:
        result["preview"] = str(render_preview(pdf))
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--variant", required=True, help="SWE | AIML | Data | QA")
    p.add_argument("--edits", required=True, type=Path, help="JSON list of {find, replace}")
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--name", help="output file stem (default <file_stem>_Resume_<Variant>, file_stem from profile.yaml)")
    p.add_argument("--base-dir", type=Path, help="default: the profile's bases_dir")
    p.add_argument("--base", type=Path, help="use this docx instead of the variant base "
                   "(the _tailored_base.docx from tools/bullet_bank.py build)")
    p.add_argument("--preview", action="store_true", help="also write a PNG of page 1 with pdftoppm")
    p.add_argument("--spoken", action="store_true",
                   help="add the spoken-languages line under Technical Skills (Hong Kong roles only)")
    args = p.parse_args(argv)
    try:
        result = build(args.variant, load_edits(args.edits), args.out_dir, args.name, args.base_dir, args.preview,
                       spoken=args.spoken, base_file=args.base)
    except BuildError as exc:
        print(f"build_resume: error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
