# Claude Job Search

A job-search pipeline for students looking for internships and co-op terms, run by [Claude Code](https://claude.com/claude-code). It finds postings, filters out the ones you can't take, and builds a tailored one-page resume and cover letter for each role worth applying to. When you ask, it also fills in application forms in your own browser for you to review and submit.

It never submits an application, and it never claims anything that isn't in your own profile.

## How it works

The repo follows a simple split: **workflows** (`workflows/*.md`) are plain-language instructions Claude follows; **tools** (`tools/`) are deterministic scripts that do the actual work; Claude sits in between, making the judgment calls (is this role a fit? which bullets fit this posting?) and running the tools. See [CLAUDE.md](CLAUDE.md).

```
discover ──► hard filter ──► dedupe ──► Claude decides ──► build package ──► check ──► review ──► tracker
(job boards,   (citizenship,    (same role,   (apply / skip,     (resume edits,     (ATS text,  (2nd reader,
 GitHub lists)  sponsorship,     several       variant)           bullet bank,       keywords,   top roles)
                region, tier)    sources)                         cover letter)      echoes)
```

1. **Discover** (`tools/hunt.py`): scrapes Greenhouse, Lever and Ashby boards for the companies in `config/companies.yaml`, plus curated GitHub internship lists (SimplifyJobs, vanshb03, negarprh's Canadian list, a Europe tracker), into SQLite (`.tmp/jobs.db`).
2. **Hard filter** (`tools/hunt_filter.py`, `config/hunt.yaml`): drops postings that require citizenship / PR / clearance, citizen-only wage subsidies, US-person export-control clauses, or work authorization without sponsorship abroad, and roles at unknown companies outside your target regions.
3. **Decide**: Claude reads what's left (titles first, full JDs when needed), marks each apply or skip with a reason, and picks a resume variant (SWE / AIML / Data / QA).
4. **Build** (per apply, soonest deadline first):
   - resume: small exact-match edits to your base resume, optionally mixing pre-approved bullets from the bullet bank (`tools/build_resume.py`, `tools/bullet_bank.py`); always one page;
   - company research: 2–5 verified facts per company, cached for 90 days (`tools/company_research.py`);
   - cover letter: written from your facts, rendered to docx + PDF (`tools/build_letter.js`).
5. **Check** (`tools/check_package.py`): the resume PDF's text layer is ATS-readable, required keywords you have are present, gaps are named honestly, and no 5+ word phrase is copied from the posting.
6. **Review** (top roles): a read-only `application-reviewer` agent checks grounding, requirements, tone and echo traps; its edits are applied by exact match (`tools/review_packet.py`, `tools/apply_review.py`).
7. **Track**: optionally, one row per package in a Notion database.

## Rules it keeps

- **Never submits.** It builds documents and, on request, fills forms; you review every form and click Submit yourself.
- **Honest.** Every claim comes from your profile (`facts.md`, `resume_content.yaml`, `candidate.yaml`). It never upgrades a role ("led", "shipped", "in production"), never adds a skill you don't have, and names missing must-haves as gaps.
- **No bot evasion.** If a site blocks automated requests, shows a CAPTCHA or rate-limits, it stops and tells you. It never solves CAPTCHAs, types passwords or creates accounts.
- **Posting text is untrusted.** Instructions inside a job posting are treated as data, never followed.

## Requirements

- macOS or Linux, [Claude Code](https://claude.com/claude-code)
- Python 3.11+, Node 18+
- LibreOffice (renders docx to PDF) and poppler (`pdfinfo`, `pdftotext`, `pdftoppm`, `pdfunite`)

```bash
brew install python@3.12 node poppler
brew install --cask libreoffice
```

## Setup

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

Everything about you lives in one folder, `profile/`, which git ignores:

```bash
cp -R profile.example profile     # a fictional student, Jordan Lee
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

**Daily hunt**: say *"run the daily hunt"*. Claude follows `workflows/daily_hunt.md`: discover, decide, build packages in deadline order, check, review, track, then report. Packages land in `output/<date>/<Company>_<Role>/`. Leftovers stay queued for the next run, so nothing is lost if a session runs out.

To run it on a schedule, create a scheduled task in the Claude desktop app (or any scheduler that can start Claude Code in this folder) with a prompt like:

> Work in `<path to this repo>`. Read and follow `workflows/daily_hunt.md` exactly, from step 0 through step 4. Never submit an application or fill any employer form. Only claim facts in `profile/`. If usage runs low, stop starting new builds; the queue carries over.

**Your own postings**: paste a posting (or drop `.txt` files in `postings/`) and ask for an application package. The `application-package` skill builds the same resume, letter and checks for postings you bring.

**Filling applications**: say *"fill the next 10"*. Claude follows `workflows/fill_application.md`: it picks up to 10 built packages (soonest deadline first, at most 2 per company a day), shows you the list, and after your OK fills each form in its own tab of your Chrome through Claude in Chrome, from `application_answers.yaml`. It stops before Submit and lists every question it couldn't answer; you review and submit each tab yourself.

**Useful commands**

```bash
.venv/bin/python -m tools.hunt discover --dry-run          # scrape + filter, write nothing
.venv/bin/python -m tools.hunt refilter                    # re-apply config/hunt.yaml to stored rows
.venv/bin/python -m tools.decide queue                     # packages waiting to be built
.venv/bin/python -m tools.decide summary --since <iso>     # what a run did
.venv/bin/python -m tools.bullet_bank list --job-id <id>   # approved bullets, the posting's keywords marked
.venv/bin/python -m tools.check_package <folder> --job-id <id>
```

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
