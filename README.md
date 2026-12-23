<p align="center">
  <img src="assets/readme/hero.svg" alt="Job Collector. Job postings from several boards flow into one Excel workbook, where each one is graded fits, maybe or no." width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-3B6FB6?style=flat" alt="Python 3.11 or newer" height="20">
  &nbsp;
  <img src="https://img.shields.io/badge/output-Excel-2E7D5B?style=flat" alt="Output: an Excel workbook" height="20">
  &nbsp;
  <img src="https://img.shields.io/badge/API_keys-not_needed-3B6FB6?style=flat" alt="No API keys needed for the main steps" height="20">
</p>

<p align="center">
  A Python tool that collects job postings from several boards into one Excel workbook,<br>
  removes the ones you cannot take, shows what employers ask for,<br>
  and keeps track of where you applied.
</p>

<p align="center">
  <a href="#quick-start"><b>Quick start</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#customization"><b>Customization</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#commands"><b>Commands</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#how-a-posting-gets-through"><b>How it works</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#job-sources"><b>Job sources</b></a>
</p>

> [!NOTE]
> The workbook in this repository is an empty template. It fills up with your own postings after the first run.

## What does it do?

Five steps take you from an empty workbook to a list of jobs to apply to. The scripts do the routine part. The step in orange is yours:

<p align="center">
  <img src="assets/readme/route.svg" alt="The workflow in order: collect postings from 7 sources, analyze level, skills and salary, grade them yourself, apply from a list of open jobs, report what employers ask for." width="100%">
</p>

Nothing is sent for you. The tool finds, sorts and remembers; you choose the jobs and apply yourself.

## Results so far

I use it for my own job search. As of 21 December 2026:

<p align="center">
  <img src="assets/readme/results.svg" alt="One small letter per application: 81 applications sent, 35 of them got a reply, 5 led to an interview." width="100%">
</p>

All five interviews came from jobs that the tool had found.

<details>
<summary>How this was counted</summary>

- The numbers come from the `applications` tab of my workbook. The tool found 74 of the 81 jobs; I added the other 7 by hand.
- A rejection counts as a reply, and the five interviews are part of the 35 replies.
- Of the other 46 applications, 26 are still waiting for an answer and 20 were closed after a long silence.

</details>

## What does it find?

From August to December 2026, one search for analyst jobs collected 528 different postings. The workbook answers a question that a job board does not: which tools do employers name most often?

<p align="center">
  <img src="assets/readme/tools.svg" alt="Share of 528 analyst postings that mention each tool: SQL 54.7%, Python 36.4%, Power BI 26.1%, Excel 24.8%, Tableau 20.6%, Looker 11.2%, BigQuery 8.9%, dbt 5.7%, Snowflake 4.7%, GA4 or Google Analytics 3.6%." width="100%">
</p>

SQL is in more than half of the postings. Certificates are almost never asked for: the best known one for Power BI, PL-300, is in 2 postings of 528.

<details>
<summary>How this was counted</summary>

- The counts come from `scripts/certification_analysis.py`. A posting counts once per tool, and postings with the same company and title count once: 566 collected rows became 528.
- The sample follows one search: analyst roles, remote or in Europe, with a lean towards crypto and fintech. It describes that sample, not the job market as a whole.

</details>

## Quick start

### What you need

| | |
|---|---|
| **Windows** | The commands below are for PowerShell. macOS and Linux are not tested yet. |
| **[Python 3.11+](https://www.python.org/downloads/)** | Runs everything. |
| **[Git](https://git-scm.com/downloads)** | Downloads this repository. |
| **Excel** | Opens the workbook where you grade postings. |

These steps need no accounts and no API keys.

### 1. Install

```powershell
git clone https://github.com/artem-melnychuk/job_collector.git
cd job_collector
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m playwright install chromium
```

### 2. Set it up for yourself

Out of the box it looks for analyst jobs open to someone living in France. Change at least the job titles and the country: [Customization](#customization) shows where. Then check that the settings are valid:

```powershell
.venv\Scripts\python.exe scripts\collector.py --dry-run
```

### 3. Collect

```powershell
.venv\Scripts\python.exe scripts\collector.py --source http --headless
.venv\Scripts\python.exe scripts\analyzer.py
```

The first command takes 3 to 4 minutes. Run both again whenever you want new postings: nothing is saved twice.

### 4. Grade

Open `data/processed/jobs_clean_v1.xlsx`. On the `manual_review` tab, choose a `decision` for each posting:

| Value | What happens next |
|---|---|
| `Fits` | The job goes to your list of jobs to apply to |
| `Maybe` | It goes there too |
| `Does not fit` | It stays in the table, but is no longer offered or rechecked |

> [!IMPORTANT]
> Save and close the workbook before the next command. The scripts cannot write to it while Excel has it open.

### 5. Apply

```powershell
.venv\Scripts\python.exe scripts\applications_tracker.py
```

The `active_near_fit` tab now lists the open jobs you graded as fits or maybe, with links. After you apply to one, type the date in its `applied` column, close the workbook and run the same command again: the job moves to the `applications` tab.

## Customization

| What to change | Where |
|---|---|
| Job titles to look for | `categories` in `config/job_queries.yaml` |
| Postings to drop: words in the title (senior, lead), years of experience, postings in French or German, countries where you cannot work on-site | `exclusion` in `config/job_queries.yaml` |
| The country you live in | `himalayas.country` and `jobicy.geo` (lowercase, like `france`) under `sources` in `config/settings.yaml` |
| Search words on Jobicy and Himalayas; set them together with the job titles | `jobicy.tags` and `himalayas.terms` in the same place |
| Companies whose career pages are checked | `career_boards` in `config/companies.yaml` |
| Skills you already have, for the skill gap report | `KNOWN_SKILLS` in `core/skills_gap.py` |

Two sources need more than that for other professions: Djinni has its own list (`djinni_categories` in `config/job_queries.yaml`), and DOU.ua keeps only analyst titles.

## Commands

Run each one as `.venv\Scripts\python.exe scripts\<name>`.

| Command | What it does |
|---|---|
| **`collector.py --source http --headless`** | Collects new postings from every default source except LinkedIn |
| **`analyzer.py`** | Fills in level, years of experience, skills and salary, and labels copies of the same job |
| **`applications_tracker.py`** | Rebuilds the list of jobs to apply to and the log of applications |
| `collector.py --check-availability --check-limit 500 --headless` | Checks whether saved postings are still open |
| `collector.py --source all --limit 50` | Collects from LinkedIn too; opens a browser window |
| `skills_gap_report.py` | Shows which skills you are missing and what to study first |
| `certification_analysis.py` | Counts how often tools and certificates are named |
| `collector.py --dry-run` | Checks the settings without collecting |

<details>
<summary><b>Optional steps that use an LLM (paid)</b></summary>

The LLM steps read a master CV from `CV/` (not in the repository) and need `ANTHROPIC_API_KEY`. Every call is billed, so these are separate scripts with per-run limits:

```powershell
.venv\Scripts\python.exe -B scripts\fit_score.py --limit 20     # score ungraded postings
.venv\Scripts\python.exe -B scripts\cv_draft.py --limit 10      # draft pitch + CV bullets
.venv\Scripts\python.exe -B scripts\cv_review.py --limit 10     # separate reviewer call
.venv\Scripts\python.exe -B scripts\cv_pdf.py --limit 20        # PDF + ATS text-layer check (free)
```

</details>

## How a posting gets through

<p align="center">
  <img src="assets/readme/filter.svg" alt="A new posting is checked in turn: does the title match the search, is the experience within range, can you work in that language and place. A failed check drops it. What is left is saved as one row, copies share a label, and your grades are kept." width="100%">
</p>

1. **Collect.** Every source returns the same set of fields, so all postings fit one table.
2. **Filter.** Dropped at once: titles outside your search, postings that ask for too much experience, postings in French or German, on-site jobs in countries you excluded, and listings that look like a scam.
3. **Save.** A posting is recognized by its link. When it turns up again, its row is updated and your grade stays.
4. **Analyze.** Plain rules, no AI: role, level, years of experience, required and preferred skills, salary in US dollars a month.
5. **Group copies.** The same job on two boards gets one label, and the list of jobs to apply to shows it once.
6. **Check.** Saved postings are rechecked, and closed ones leave the list.

<details>
<summary><b>Design notes</b></summary>

- **One schema.** Every collector returns the same `JobRecord`; normalization happens after parsing, because sources give incomplete and inconsistent data.
- **Reruns are safe.** Identity is derived from the URL, merge preserves manual columns, and analysis results carry forward when a posting is re-collected.
- **Copies are grouped conservatively.** Same normalized company, nearly the same title and compatible locations. A plain company-and-title key would merge the same role posted for different cities, so named locations must overlap and a blank location never matches a specific one: a wrong merge hides a real job, while a missed one only leaves a duplicate row.
- **A closed posting stays closed.** An inconclusive recheck (authwall, rate limit) never overwrites a confirmed `closed` status.
- **Structured data over guesses.** Where an API gives a salary field, the salary is taken only from it; guessing from description text turned meal allowances into fake salaries.
- **Honesty gate in the LLM steps.** The drafting prompt may only rephrase what is in the CV, and a separate review call checks each draft for unsupported claims, wrong location claims, relevance and tone.
- **Human approval.** Nothing is sent by the pipeline; a person applies and marks the posting.
- **Fragile sources are labeled as such.** Browser-scraped sources can break at any time and some sites block automation outright; both facts are recorded rather than hidden.
- **Privacy by construction.** Personal contact details are read from the local CV at run time instead of living in the code, and the public copy is produced by a script that scans every file for personal identifiers and refuses to publish on a match.

</details>

## Job sources

| Source | How | Notes |
|---|---|---|
| Company career boards | Greenhouse, Lever and BambooHR public JSON endpoints | Boards are listed in `config/companies.yaml` |
| Djinni | RSS | Ukrainian IT board; items outside the requested category are dropped, so a silently ignored filter shows up as an error instead of noise |
| DOU.ua | RSS | Ukrainian IT community board; company, salary and remote/office are parsed from the structured feed title |
| Jobicy | JSON API | Server-side eligibility filter (`geo`), titles matched locally |
| Himalayas | JSON API | Server-side country filter, titles matched locally; availability checked through the API because job pages sit behind a bot challenge |
| RemoteOK | JSON API | Remote-only; filtered locally by title |
| We Work Remotely | RSS | Remote-only; small rolling window |
| LinkedIn | Playwright, JSON-LD first, CSS fallback | Authwalls and markup drift are expected failure modes |
| Welcome to the Jungle | Playwright | Opt-in only (`--source wttj`) |
| Work.ua, Robota.ua | Playwright | Implemented, but blocked by anti-bot protection; opt-in only |
| Indeed | — | Checked, not addable: the RSS feed was removed (HTTP 404) and search sits behind a Cloudflare captcha (HTTP 403) |
| Dover startup jobs | — | Checked, not added: job data comes only from its `/api/`, which the site's `robots.txt` disallows; job pages are client-rendered shells. A manual search found 2 "data analyst" postings |

## Tabs in the workbook

| Tab | What it is for |
|---|---|
| `active_near_fit` | Open jobs you graded as fits or maybe and have not applied to yet, one row per job |
| `applications` | Every application with its date |
| `manual_review` | All collected postings with your grades |

## File structure

```text
config/          job titles, filters, companies, run settings
collectors/      one file per job source
core/            data model, storage, rules, grouping of copies, reports
scripts/         the commands above
data/processed/  the workbook (an empty template here)
data/raw/        one file per collection run (not tracked)
tests/           about 400 tests
```

Run the tests:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Limitations

- LinkedIn and Welcome to the Jungle have no stable public API; markup changes will break selectors.
- Skill extraction is rule-based. Short tokens (`R`) and generic words (`ML`) produce false positives; the recommendation report flags those skills instead of trusting them.
- Cross-source grouping relies on company and title text; a company renamed between boards or a heavily reworded title will not be matched.
- Market counts describe the collected sample (built around one search profile), not the whole job market.
- Portions of this project were developed with Claude Code assistance.
