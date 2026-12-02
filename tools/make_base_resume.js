#!/usr/bin/env node
/*
 * Generate the base resumes (SWE, AIML, Data, QA) from the profile's resume_content.yaml (tools/candidate_profile.js)
 * in the one-page LaTeX-style template: serif font, small-caps section rules,
 * Education → Employment → Projects → Leadership → Technical Skills.
 *
 * Usage:
 *   node tools/make_base_resume.js                  # all four -> the profile's bases_dir ($COOP_BASES_DIR wins)
 *   node tools/make_base_resume.js SWE AIML --preview
 *   node tools/make_base_resume.js --out-dir .tmp/bases --preview
 *
 * --preview renders each docx to PDF + PNG in .tmp/base_previews/ and fails unless
 * the PDF is exactly one page.
 *
 * Tailoring (tools/build_resume.py) edits these docx files by exact text match,
 * which only works inside a single Word run. Keep these single-run phrases intact:
 * the availability line, the coursework list and each skills list.
 */
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync, spawnSync } = require("child_process");
const yaml = require("js-yaml");
const {
  Document, Packer, Paragraph, TextRun, ExternalHyperlink, AlignmentType, TabStopType,
  BorderStyle, Footer, ImageRun, LevelFormat, Tab,
} = require("docx");

const profile = require("./candidate_profile");
const ROOT = profile.ROOT;
const CONTENT = profile.profilePath("resume_content.yaml");
const FONTS_DIR = path.join(ROOT, "config", "assets", "fonts");   // LM Roman 10 (GUST Font License)
const DEFAULT_OUT = profile.basesDir();
const PREVIEW_DIR = path.join(ROOT, ".tmp", "base_previews");
const VARIANTS = ["SWE", "AIML", "Data", "QA"];

const FONT = "LM Roman 10";
const SIZE = 20;            // half-points: 10pt body
const MARGIN = 720;         // 0.5in left/right
const PAGE_W = 12240;
const RIGHT_TAB = PAGE_W - 2 * MARGIN;
const TIGHT = { before: 0, after: 0, line: 240 };

class BuildError extends Error {}

// "**bold** plain" -> TextRuns. Plain stretches stay one run each.
function runs(text, base = {}) {
  return String(text).split(/(\*\*[^*]+\*\*)/).filter(Boolean).map((part) =>
    part.startsWith("**")
      ? new TextRun({ text: part.slice(2, -2), font: FONT, size: SIZE, ...base, bold: true })
      : new TextRun({ text: part, font: FONT, size: SIZE, ...base }));
}

function t(text, opts = {}) {
  return new TextRun({ text, font: FONT, size: SIZE, ...opts });
}

function link(text, url, opts = {}) {
  return new ExternalHyperlink({ link: url, children: [t(text, { underline: {}, ...opts })] });
}

function heading(text) {
  return new Paragraph({
    spacing: { before: 100, after: 50, line: 240 },
    border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: "000000", space: 1 } },
    children: [t(text, { size: 24, smallCaps: true })],
  });
}

// Left content, right-aligned content on the same line.
function twoSide(left, right, { before = 60 } = {}) {
  return new Paragraph({
    spacing: { ...TIGHT, before },
    tabStops: [{ type: TabStopType.RIGHT, position: RIGHT_TAB }],
    children: [...left, new TextRun({ children: [new Tab()] }), ...right],
  });
}

function bullet(text) {
  return new Paragraph({ numbering: { reference: "bullets", level: 0 }, spacing: { ...TIGHT, before: 10 }, children: runs(text) });
}

function plainLine(label, value, { before = 20 } = {}) {
  return new Paragraph({ spacing: { ...TIGHT, before }, children: [t(label, { bold: true }), t(": "), t(value)] });
}

// `sel` (optional, from tools/bullet_bank.py): {jobs: {key: [text]}, projects: [[key, [text]]]}
// replaces the chosen jobs' bullets and the variant's project list for one package.
function buildChildren(c, variant, sel = null) {
  const v = c.variants[variant];
  if (!v) throw new BuildError(`no variant ${variant} in ${CONTENT}`);
  const out = [];

  // Header
  out.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 20 }, children: [t(c.name, { size: 48, bold: true })] }));
  const contact = [];
  c.contact.forEach((item, i) => {
    if (i) contact.push(t("  |  ", { size: 19 }));
    contact.push(item.link ? link(item.text, item.link, { size: 19 }) : t(item.text, { size: 19 }));
  });
  out.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 }, children: contact }));
  out.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 }, children: [t(c.availability, { size: 19, italics: true })] }));

  // Education
  const e = c.education;
  out.push(heading("Education"));
  out.push(twoSide([t(e.school, { bold: true })], [t(e.location)], { before: 20 }));
  out.push(twoSide([t(e.degree, { italics: true })], [t(e.dates, { italics: true })], { before: 0 }));
  const course = v.coursework;
  if (!course) throw new BuildError(`variant ${variant} has no coursework`);
  out.push(plainLine("Relevant Coursework", course));

  // Employment
  out.push(heading("Employment"));
  Object.entries(c.jobs).forEach(([key, j], i) => {
    out.push(twoSide([t(j.title, { bold: true })], [t(j.dates)], { before: i ? 50 : 20 }));
    out.push(twoSide([t(j.org, { italics: true })], [t(j.location, { italics: true })], { before: 0 }));
    const chosen = sel && sel.jobs && sel.jobs[key] ? sel.jobs[key] : null;
    for (const b of chosen || (v.jobs || {})[key] || j.bullets || []) out.push(bullet(b));
  });

  // Projects (variant decides which and in what order)
  out.push(heading("Projects"));
  const projectList = sel && sel.projects ? sel.projects : Object.entries(v.projects);
  projectList.forEach(([key, bullets], i) => {
    const p = c.projects[key];
    if (!p) throw new BuildError(`variant ${variant} lists unknown project '${key}'`);
    const name = p.link ? link(p.name, p.link, { bold: true }) : t(p.name, { bold: true });
    const left = [name];
    if (p.note) left.push(t(` (${p.note})`));
    left.push(t("  |  "), t(p.tech, { italics: true }));
    out.push(twoSide(left, [t(p.dates)], { before: i ? 50 : 20 }));
    for (const b of bullets) out.push(bullet(b));
  });

  // Leadership
  out.push(heading("Leadership & Activities"));
  for (const item of [].concat(c.leadership)) out.push(bullet(item));

  // Technical skills (each list one run, so tailoring can rewrite it)
  out.push(heading("Technical Skills"));
  v.skills.forEach(([label, value], i) => out.push(plainLine(label, value, { before: i ? 10 : 20 })));
  return out;
}

// Optional footer image (profile.yaml `footer`, sized by `footer_size: [w, h]` in pixels).
function footers() {
  const s = profile.settings();
  if (!s.footer) return undefined;
  const file = path.isAbsolute(s.footer) ? s.footer : profile.profilePath(s.footer);
  const [width, height] = s.footer_size || [307, 36];
  return {
    default: new Footer({
      children: [new Paragraph({
        alignment: AlignmentType.CENTER,
        children: [new ImageRun({ data: fs.readFileSync(file), transformation: { width, height } })],
      })],
    }),
  };
}

function makeDocument(c, variant, sel = null) {
  return new Document({
    creator: c.name,
    title: `${c.name} Resume`,
    styles: { default: { document: { run: { font: FONT, size: SIZE } } } },
    numbering: {
      config: [{
        reference: "bullets",
        levels: [{
          level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT,
          style: { paragraph: { indent: { left: 360, hanging: 200 } }, run: { font: FONT } },
        }],
      }],
    },
    sections: [{
      properties: {
        page: {
          size: { width: PAGE_W, height: 15840 },
          margin: { top: 540, bottom: 540, left: MARGIN, right: MARGIN, header: 708, footer: 288 },
        },
      },
      footers: footers(),
      children: buildChildren(c, variant, sel),
    }],
  });
}

function soffice() {
  for (const p of ["/opt/homebrew/bin/soffice", "/usr/local/bin/soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"]) {
    if (fs.existsSync(p)) return p;
  }
  throw new BuildError("LibreOffice `soffice` not found (brew install --cask libreoffice)");
}

function preview(docx) {
  fs.mkdirSync(PREVIEW_DIR, { recursive: true });
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "lo_profile_"));
  try {
    // LibreOffice ignores fonts installed on the Mac; it does load fonts from the profile.
    const fontDir = path.join(profile, "user", "fonts");
    fs.mkdirSync(fontDir, { recursive: true });
    for (const f of fs.readdirSync(FONTS_DIR)) fs.copyFileSync(path.join(FONTS_DIR, f), path.join(fontDir, f));
    const r = spawnSync(soffice(), [`-env:UserInstallation=file://${profile}`, "--headless", "--norestore",
      "--convert-to", "pdf", "--outdir", PREVIEW_DIR, docx], { encoding: "utf8", timeout: 180000 });
    const pdf = path.join(PREVIEW_DIR, path.basename(docx, ".docx") + ".pdf");
    if (r.status !== 0 || !fs.existsSync(pdf)) throw new BuildError(`soffice failed: ${(r.stderr || r.stdout || "").trim()}`);
    const pages = Number((execFileSync("pdfinfo", [pdf], { encoding: "utf8" }).match(/^Pages:\s+(\d+)/m) || [])[1]);
    const prefix = pdf.replace(/\.pdf$/, "");
    execFileSync("pdftoppm", ["-png", "-r", "100", "-f", "1", "-l", "1", "-singlefile", pdf, prefix]);
    return { pdf, pages, png: prefix + ".png" };
  } finally {
    fs.rmSync(profile, { recursive: true, force: true });
  }
}

// One tailored base for a package: node make_base_resume.js --resolved sel.json --out X.docx [--preview]
async function tailored(argv, flags) {
  const ri = argv.indexOf("--resolved");
  const oi = argv.indexOf("--out");
  if (oi < 0) throw new BuildError("--resolved needs --out <file.docx>");
  const sel = JSON.parse(fs.readFileSync(argv[ri + 1], "utf8"));
  const c = yaml.load(fs.readFileSync(CONTENT, "utf8"));
  if (!VARIANTS.includes(sel.variant)) throw new BuildError(`unknown variant ${sel.variant}`);
  const docx = path.resolve(argv[oi + 1]);
  if (path.basename(docx).startsWith("Resume_Base_")) throw new BuildError("refusing to overwrite a base resume");
  fs.mkdirSync(path.dirname(docx), { recursive: true });
  fs.writeFileSync(docx, await Packer.toBuffer(makeDocument(c, sel.variant, sel)));
  const res = { variant: sel.variant, docx };
  if (flags.has("--preview")) {
    Object.assign(res, preview(docx));
    if (res.pages !== 1) throw new BuildError(`tailored base is ${res.pages} pages; choose fewer or shorter bullets`);
  }
  return res;
}

async function main(argv) {
  const flags = new Set(argv.filter((a) => a.startsWith("--")));
  if (flags.has("--resolved")) {
    try {
      process.stdout.write(JSON.stringify(await tailored(argv, flags), null, 1) + "\n");
      return 0;
    } catch (e) {
      process.stderr.write(`make_base_resume: error: ${e instanceof BuildError ? e.message : e.stack}\n`);
      return 1;
    }
  }
  const oi = argv.indexOf("--out-dir");
  const outDir = path.resolve(oi >= 0 ? argv[oi + 1] : DEFAULT_OUT);
  const wanted = argv.filter((a, i) => !a.startsWith("--") && argv[i - 1] !== "--out-dir");
  const variants = wanted.length ? wanted : VARIANTS;
  try {
    const c = yaml.load(fs.readFileSync(CONTENT, "utf8"));
    const results = [];
    for (const v of variants) {
      if (!VARIANTS.includes(v)) throw new BuildError(`unknown variant ${v}; expected ${VARIANTS.join(", ")}`);
      fs.mkdirSync(outDir, { recursive: true });
      const docx = path.join(outDir, `Resume_Base_${v}.docx`);
      fs.writeFileSync(docx, await Packer.toBuffer(makeDocument(c, v)));
      const res = { variant: v, docx };
      if (flags.has("--preview")) {
        Object.assign(res, preview(docx));
        if (res.pages !== 1) throw new BuildError(`${v}: ${res.pages} pages; must be exactly 1 (trim content in ${CONTENT})`);
      }
      results.push(res);
    }
    process.stdout.write(JSON.stringify(results, null, 1) + "\n");
    return 0;
  } catch (e) {
    process.stderr.write(`make_base_resume: error: ${e instanceof BuildError ? e.message : e.stack}\n`);
    return 1;
  }
}

module.exports = { makeDocument, runs, BuildError };

if (require.main === module) main(process.argv.slice(2)).then((code) => process.exit(code));
