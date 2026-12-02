#!/usr/bin/env node
/*
 * Build a one-page cover letter (docx + PDF) with docx@8.
 *
 * Usage: node tools/build_letter.js spec.json [--preview]
 *
 * spec.json:
 *   {
 *     "addr":  ["Hiring Team", "Acme Corp", "Vancouver, BC"]   // or one string with \n
 *     "re":    "Re: Software Developer Co-op (Job # 123456)",
 *     "dear":  "Dear Hiring Team,",
 *     "paras": ["...", "...", "...", "..."],
 *     "out":   "out/Doe_Jane_CoverLetter_Acme.docx",           // PDF is written next to it
 *     "mode":  "ubc" | "external",
 *     "date":  "November 28, 2026"                            // optional, default today
 *   }
 *
 * mode "ubc": the Re: line must carry the Job # and the letter must mention
 *   interviews@sciencecoop.ubc.ca (UBC Science Co-op conventions).
 * mode "external": neither may appear (employer-site applications).
 *
 * Layout: Calibri 11, Letter, margins top/bottom
 * 900 and left/right 1260 twips; name 16pt bold centred; contact line 9.5pt
 * centred, spacing after 220; body line 252 / after 140.
 *
 * Prints a JSON summary {docx, pdf, pages, preview} and exits 0; on any
 * failure prints "build_letter: error: ..." to stderr and exits 1.
 */
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync, spawnSync } = require("child_process");
const { Document, Packer, Paragraph, TextRun, AlignmentType } = require("docx");

const profile = require("./candidate_profile");
const yaml = require("js-yaml");

// Name from the profile's resume_content.yaml; contact line from profile.yaml letter_contact.
function sender() {
  const content = yaml.load(fs.readFileSync(profile.profilePath("resume_content.yaml"), "utf8"));
  const contact = profile.settings().letter_contact;
  if (!content.name || !contact) throw new BuildError("profile needs resume_content.yaml name and profile.yaml letter_contact");
  return { NAME: content.name, CONTACT: contact };
}
const UBC_EMAIL = "interviews@sciencecoop.ubc.ca";
const JOB_NO = /Job\s*#/i;
const BANNED = [
  "i am writing to apply",
  "i believe i would be a great fit",
  "passionate",
  "as you can see",
  "references available",
];
const FONT = "Calibri";
const BODY = { line: 252, after: 140 };

class BuildError extends Error {}

function validate(spec) {
  for (const k of ["addr", "re", "dear", "paras", "out", "mode"]) {
    if (spec[k] === undefined || spec[k] === null || spec[k] === "") throw new BuildError(`missing field '${k}'`);
  }
  if (!["ubc", "external"].includes(spec.mode)) throw new BuildError(`mode must be 'ubc' or 'external', got '${spec.mode}'`);
  if (!Array.isArray(spec.paras) || spec.paras.length === 0 || !spec.paras.every((p) => typeof p === "string" && p.trim()))
    throw new BuildError("'paras' must be a non-empty list of non-empty strings");
  if (!spec.out.endsWith(".docx")) throw new BuildError("'out' must end in .docx");

  const addr = Array.isArray(spec.addr) ? spec.addr : String(spec.addr).split("\n");
  const allText = [spec.re, spec.dear, ...addr, ...spec.paras].join("\n");
  if (spec.mode === "ubc") {
    if (!JOB_NO.test(spec.re)) throw new BuildError("ubc mode: the Re: line must include the Job # (e.g. 'Job # 123456')");
    if (!allText.includes(UBC_EMAIL)) throw new BuildError(`ubc mode: the letter must mention ${UBC_EMAIL}`);
  } else {
    if (JOB_NO.test(allText)) throw new BuildError("external mode: remove the UBC 'Job #' reference");
    if (allText.toLowerCase().includes("sciencecoop")) throw new BuildError(`external mode: remove ${UBC_EMAIL}`);
  }
  const lower = allText.toLowerCase();
  const hit = BANNED.filter((b) => lower.includes(b));
  if (hit.length) throw new BuildError(`banned phrase(s): ${hit.join(", ")}`);
  return addr.map((l) => l.trim()).filter(Boolean);
}

function today() {
  return new Date().toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric", timeZone: "America/Vancouver" });
}

function run(text, opts = {}) {
  return new TextRun({ text, font: FONT, size: 22, ...opts });
}

function bodyPara(text, opts = {}) {
  return new Paragraph({ spacing: BODY, children: [run(text, opts)] });
}

function makeDocument(spec, addr) {
  const { NAME, CONTACT } = sender();
  const children = [
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 40 }, children: [run(NAME, { bold: true, size: 32 })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 220 }, children: [run(CONTACT, { size: 19 })] }),
    bodyPara(spec.date || today()),
    new Paragraph({
      spacing: { line: BODY.line, after: BODY.after },
      children: addr.flatMap((l, i) => (i === 0 ? [run(l)] : [run(l, { break: 1 })])),
    }),
    bodyPara(spec.re, { bold: true }),
    bodyPara(spec.dear),
    ...spec.paras.map((p) => bodyPara(p)),
    new Paragraph({ spacing: { line: BODY.line, after: 0 }, children: [run("Sincerely,")] }),
    new Paragraph({ spacing: { line: BODY.line, before: 120 }, children: [run(NAME)] }),
  ];
  return new Document({
    creator: NAME,
    styles: { default: { document: { run: { font: FONT, size: 22 } } } },
    sections: [{
      properties: { page: { size: { width: 12240, height: 15840 }, margin: { top: 900, bottom: 900, left: 1260, right: 1260 } } },
      children,
    }],
  });
}

function soffice() {
  for (const c of ["/opt/homebrew/bin/soffice", "/usr/local/bin/soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"]) {
    if (fs.existsSync(c)) return c;
  }
  const w = spawnSync("which", ["soffice"], { encoding: "utf8" });
  if (w.status === 0 && w.stdout.trim()) return w.stdout.trim();
  throw new BuildError("LibreOffice `soffice` not found (brew install --cask libreoffice)");
}

function renderPdf(docx) {
  const outDir = path.dirname(docx);
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "lo_profile_"));
  try {
    const r = spawnSync(soffice(), [`-env:UserInstallation=file://${profile}`, "--headless", "--norestore",
      "--convert-to", "pdf", "--outdir", outDir, docx], { encoding: "utf8", timeout: 180000 });
    const pdf = path.join(outDir, path.basename(docx, ".docx") + ".pdf");
    if (r.status !== 0 || !fs.existsSync(pdf)) throw new BuildError(`soffice conversion failed: ${(r.stderr || r.stdout || "").trim()}`);
    return pdf;
  } finally {
    fs.rmSync(profile, { recursive: true, force: true });
  }
}

function pdfPages(pdf) {
  let out;
  try {
    out = execFileSync("pdfinfo", [pdf], { encoding: "utf8" });
  } catch (e) {
    throw new BuildError(`pdfinfo failed (brew install poppler): ${e.message}`);
  }
  const m = out.match(/^Pages:\s+(\d+)/m);
  if (!m) throw new BuildError(`pdfinfo gave no page count for ${pdf}`);
  return Number(m[1]);
}

async function build(spec, { preview = false } = {}) {
  const addr = validate(spec);
  const docx = path.resolve(spec.out);
  fs.mkdirSync(path.dirname(docx), { recursive: true });
  fs.writeFileSync(docx, await Packer.toBuffer(makeDocument(spec, addr)));
  const pdf = renderPdf(docx);
  const pages = pdfPages(pdf);
  if (pages !== 1) throw new BuildError(`${pdf} has ${pages} pages; cover letter must be exactly 1 page (trim a paragraph)`);
  let png = null;
  if (preview) {
    const prefix = pdf.replace(/\.pdf$/, "");
    execFileSync("pdftoppm", ["-png", "-r", "80", "-f", "1", "-l", "1", "-singlefile", pdf, prefix]);
    png = prefix + ".png";
  }
  return { docx, pdf, pages, preview: png };
}

async function main(argv) {
  const args = argv.filter((a) => !a.startsWith("--"));
  if (args.length !== 1) {
    process.stderr.write("usage: node tools/build_letter.js spec.json [--preview]\n");
    return 2;
  }
  try {
    const spec = JSON.parse(fs.readFileSync(args[0], "utf8"));
    const res = await build(spec, { preview: argv.includes("--preview") });
    process.stdout.write(JSON.stringify(res) + "\n");
    return 0;
  } catch (e) {
    process.stderr.write(`build_letter: error: ${e instanceof BuildError || e instanceof SyntaxError ? e.message : e.stack}\n`);
    return 1;
  }
}

module.exports = { build, validate, BuildError };

if (require.main === module) {
  main(process.argv.slice(2)).then((code) => process.exit(code));
}
