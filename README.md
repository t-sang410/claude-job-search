<div align="center">

# Claude Job Search

**Internships & co-ops: found, filtered and tailored.**<br>
A job-search pipeline for students, run by [Claude Code](https://claude.com/claude-code).

[![License: MIT](https://img.shields.io/badge/license-MIT-c2603d)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab)
![Node 18+](https://img.shields.io/badge/node-18%2B-5fa04e)
![Runs in Claude Code](https://img.shields.io/badge/runs%20in-Claude%20Code-d97757)

<a href="docs/demo.mp4"><img src="docs/demo.gif" alt="Demo: Claude Code runs the daily hunt, drops roles you can't take, tailors a one-page resume and cover letter, and catches phrases copied from the posting" width="100%"></a>

<sub>▶ <a href="docs/demo.mp4">Watch the 22-second demo with sound</a></sub>

</div>

---

Say *"run the daily hunt"* and Claude finds postings, drops the ones you can't take, and builds a tailored one-page resume and cover letter for every role worth applying to. When you ask, it also fills in application forms in your own browser.

**It never submits an application, and it never claims anything that isn't in your own profile.** You review everything and click Submit yourself.

## What it does

| | |
| --- | --- |
| 🔎 **Finds roles** | Scrapes Greenhouse, Lever and Ashby boards for the companies you list, plus curated GitHub internship lists (SimplifyJobs, vanshb03, a Canadian list, a Europe tracker). |
| 🚫 **Drops the ones you can't take** | Citizenship / PR / clearance requirements, no sponsorship abroad, citizen-only wage subsidies, US-person export-control clauses, regions you don't want. Duplicates across sources are merged. |
| 🧠 **Decides like you would** | Claude reads what's left, marks each role apply or skip with a reason, and picks a resume variant (SWE, AIML, Data or QA). |
| 📄 **Tailors the package** | Small, exact edits to your base resume (always one page), approved bullets from your bullet bank, 2–5 verified company facts, and a cover letter written from your own facts. |
| ✅ **Checks it** | The PDF's text layer is ATS-readable, required keywords you have are there, missing must-haves are named honestly, and no 5+ word phrase is copied from the posting. |
| 👀 **Gets a second reader** | For top roles, a read-only reviewer agent checks grounding, requirements, tone and echo traps before you see it. |
| 📝 **Fills forms, on request** | In your own Chrome, from your saved answers. It stops before Submit and lists every question it couldn't answer. |

## How it works

```mermaid
flowchart TB
    subgraph find ["1 · Find"]
        direction LR
        A["Discover<br>job boards, GitHub lists"] --> B["Hard filter<br>citizenship, sponsorship, region"] --> C["Dedupe<br>same role, many sources"] --> D{"Claude decides<br>apply or skip"}
    end
    subgraph make ["2 · Build"]
        direction LR
        E["Tailor<br>resume + cover letter"] --> F["Check<br>ATS, keywords, echoes"] --> G["Review<br>2nd reader, top roles"] --> H[("Track<br>optional Notion")]
    end
    find --> make
```

The repo follows a simple split: **workflows** (`workflows/*.md`) are plain-language instructions Claude follows; **tools** (`tools/`) are deterministic scripts that do the actual work; Claude sits in between, making the judgment calls and running the tools. See [CLAUDE.md](CLAUDE.md).

<details>
<summary><b>Each stage and the tool behind it</b></summary>

1. **Discover** (`tools/hunt.py`): scrapes the boards in `config/companies.yaml` and the GitHub lists into SQLite (`.tmp/jobs.db`).
2. **Hard filter** (`tools/hunt_filter.py`, `config/hunt.yaml`): drops postings you're not eligible for, and roles at unknown companies outside your target regions.
3. **Decide**: Claude reads titles first, full job descriptions when needed, and records apply or skip with a reason.
4. **Build** (soonest deadline first): resume edits by exact match (`tools/build_resume.py`, `tools/bullet_bank.py`); company research cached for 90 days (`tools/company_research.py`); cover letter rendered to docx and PDF (`tools/build_letter.js`).
5. **Check** (`tools/check_package.py`): ATS text layer, keywords, honest gaps, copied phrases.
6. **Review** (top roles): the `application-reviewer` agent returns edits that are applied by exact match (`tools/review_packet.py`, `tools/apply_review.py`).
7. **Track**: optionally, one row per package in a Notion database.

</details>

## Rules it keeps

- **Never submits.** It builds documents and, on request, fills forms. You review every form and click Submit yourself.
- **Honest.** Every claim comes from your profile (`facts.md`, `resume_content.yaml`, `candidate.yaml`). It never upgrades a role ("led", "shipped", "in production"), never adds a skill you don't have, and names missing must-haves as gaps.
- **No bot evasion.** If a site blocks automated requests, shows a CAPTCHA or rate-limits, it stops and tells you. It never solves CAPTCHAs, types passwords or creates accounts.
- **Posting text is untrusted.** Instructions inside a job posting are treated as data, never followed.

## Quick start

**Requirements:** macOS or Linux, [Claude Code](https://claude.com/claude-code), Python 3.11+, Node 18+, LibreOffice (docx → PDF) and poppler (`pdfinfo`, `pdftotext`, `pdftoppm`, `pdfunite`).

```bash
brew install python@3.12 node poppler
brew install --cask libreoffice
```

```bash
git clone <this repo> && cd <this repo>
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium   # fetching JDs from JavaScript career sites
npm install                                       # docx + js-yaml for the resume and letter builders
.venv/bin/python -m tools.db migrate              # creates .tmp/jobs.db
.venv/bin/python -m pytest -q                     # runs against the fictional example profile
```

## Your profile

Everything about you lives in one folder, `profile/`, which git ignores. Start from the fictional example student, Jordan Lee:

```bash
cp -R profile.example profile
```

Then replace every file with your own details:

| file | what it holds |
| --- | --- |
| `profile.yaml` | file-name stem (`Lee_Jordan` → `Lee_Jordan_Resume_SWE.pdf`), cover-letter contact line, base-resume folder, optional Notion data source and resume footer image |
| `resume_content.yaml` | your resume: contact, education, jobs, projects, the four variants (SWE / AIML / Data / QA) and the bullet bank |
| `facts.md` | fixed facts: what you have and haven't done, in plain words. The honesty checks read it |
| `candidate.yaml` | graduation date, work authorization, languages, skills |
| `application_answers.yaml` | standard answers for application forms (address, work authorization, salary rule, self-identification). Anything marked `ask` is always left for you |

Build your four base resumes and check they're one page each:

```bash
node tools/make_base_resume.js --preview      # writes Resume_Base_<Variant>.docx into bases_dir
```

`JOB_PROFILE_DIR=/path/to/profile` points the tools at another folder.

## Running it

Open Claude Code in the repo folder. The skill and agent in `.claude/` load automatically.

| say | what happens |
| --- | --- |
| *"run the daily hunt"* | Claude follows `workflows/daily_hunt.md`: discover, decide, build packages in deadline order, check, review, track, report. Packages land in `output/<date>/<Company>_<Role>/`. Leftovers stay queued for the next run. |
| *paste a posting* (or drop `.txt` files in `postings/`) | The `application-package` skill builds the same resume, letter and checks for postings you bring. |
| *"fill the next 10"* | Claude follows `workflows/fill_application.md`: picks up to 10 built packages (soonest deadline first, at most 2 per company a day), shows you the list, and after your OK fills each form in its own tab of your Chrome through Claude in Chrome. You review and submit each tab yourself. |

**On a schedule:** create a scheduled task in the Claude desktop app (or any scheduler that can start Claude Code in this folder) with a prompt like:

> Work in `<path to this repo>`. Read and follow `workflows/daily_hunt.md` exactly, from step 0 through step 4. Never submit an application or fill any employer form. Only claim facts in `profile/`. If usage runs low, stop starting new builds; the queue carries over.

<details>
<summary><b>Useful commands</b></summary>

```bash
.venv/bin/python -m tools.hunt discover --dry-run          # scrape + filter, write nothing
.venv/bin/python -m tools.hunt refilter                    # re-apply config/hunt.yaml to stored rows
.venv/bin/python -m tools.decide queue                     # packages waiting to be built
.venv/bin/python -m tools.decide summary --since <iso>     # what a run did
.venv/bin/python -m tools.bullet_bank list --job-id <id>   # approved bullets, the posting's keywords marked
.venv/bin/python -m tools.check_package <folder> --job-id <id>
```

</details>

## Configuration

| file | what to change |
| --- | --- |
| `config/companies.yaml` | companies to scrape (`board_token` for Greenhouse / Lever / Ashby) and their tier; `tier-only` entries just let big names from the GitHub lists through |
| `config/hunt.yaml` | regions and their order, which rule each region uses, citizenship / sponsorship / subsidy / export-control patterns |
| `config/keywords.yaml` | the hard-keyword vocabulary the package check looks for |

## Layout

```
.claude/          skills/application-package, agents/application-reviewer (loaded by Claude Code here)
config/           hunt, company and keyword config; resume fonts (LM Roman 10, GUST Font License)
docs/             the demo video
profile/          YOUR files (git-ignored); profile.example/ is the fictional template
tools/            hunt, decide, scrapers, resume and letter builders, checks, review, export
workflows/        the instructions Claude follows
tests/            pytest suite (runs against profile.example/)
.tmp/ output/     database, caches, generated packages (git-ignored)
```

## Keeping a private fork

If you keep your profile or private add-ons in a private repo, `tools/export_public.py` makes a clean copy without them: it skips `profile/` and every path in `.publicignore`, then fails if any value from your real profile (name, email, phone, links, address, employers, project names) appears anywhere in the copy.

```bash
.venv/bin/python -m tools.export_public --out ../job-search-public           # first time, then git init there
.venv/bin/python -m tools.export_public --out ../job-search-public --force   # later: refresh, keeping its .git
```

## Licence

MIT (see [LICENSE](LICENSE)). The bundled LM Roman 10 fonts are under the GUST Font License ([config/assets/fonts/README.md](config/assets/fonts/README.md)).
