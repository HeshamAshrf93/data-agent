# v2 — Data Engineering: from a messy file to a trusted table

## 1. Problem, user, KPI
**User:** a data analyst or operations person at a small company who receives Excel/CSV files with problems.
**Problem:** hours go into finding and fixing duplicates, mixed dates, text numbers and label typos before any analysis.
**KPI:** on unseen messy files, find **≥ 90%** of the planted problems with **≤ 10%** false alarms.
**Hard rule:** no value is changed or removed unless a person approved that fix.

## 2. Requirements (MVP)
| # | Story | Accepted when |
|---|---|---|
| U1 | I give it a CSV or Excel file and it reads it | UTF-8 / Windows-1256, `,` `;` tab, title rows above the header, up to 5 MB / 50,000 rows / 100 columns |
| U2 | It tells me what is wrong | Every problem names the check, the column, the number of rows and an example |
| U3 | It proposes fixes and I choose | Nothing runs without approval; risky choices (missing values, outliers, ambiguous dates) are never automatic |
| U4 | I get a clean file and a record of what changed | Original untouched; each step logs cells and rows changed |
| U5 | I can see what each column means | Catalog: type, meaning, source file, sensitive or not, last update |
| U6 | I can ask questions about my cleaned table | Loaded in an isolated schema that v1's read-only agent can query |

Out of scope for the MVP: scheduled pipelines, API sources, joining several uploads, editing cells by hand.

## 3. Agent or plain workflow?
**Mostly a plain pipeline.** Reading, checking and fixing are deterministic Python: repeatable, testable, free.
The LLM is used only where meaning is needed (describing columns for the catalog, explaining problems in the user's language).
It never writes code or SQL that changes data; it can only pick from the closed list of fixes.

## 4. Design
```
file → load (limits) → profile → checks → proposed fixes → [person approves] → apply → clean file + change log
                                                                                   └→ catalog → isolated schema → v1 Ask
```
| Part | May do | May not do |
|---|---|---|
| `load` | Read one file within limits | Run formulas or macros, open links |
| `checks` | Read the table | Change it |
| `fixes` | Run approved operations from a closed list | Run generated code, touch the original |
| `loader` | Create one schema and one read-only role per upload | Touch `core`, `agent`, `audit` or another upload |
| LLM (next) | See column names, types and masked samples | See full sensitive values, approve fixes |

### Threat model
| Threat | Defence |
|---|---|
| Huge file or zip bomb | Size checked before parsing, unzipped size checked for Excel, row and column caps |
| Formula injection in the output | Cells that start with `=`, `+`, `@` or a non-numeric `-` are found and neutralised in exports |
| Instructions hidden in cells | Cells are data; the pipeline has no step that follows text |
| Personal data in reports | Sensitive columns are detected and examples are masked |
| Silent data loss | Approval per fix, change log, original kept |
| One user reading another's upload (public demo) | One schema and role per upload, deleted after a time limit |
| Loader credentials leak | `upload_loader` has no access to `core`, `agent` or `audit` and can't change their roles (Postgres 16+). It can still read and delete uploads |
| A total that silently skips bad cells | A column with values that don't fit stays text, and code adds a warning under any answer that uses it |

## 5. Eval set
`engineer/evals/cases.yaml`: 24 small files with planted problems and clean control files, written before the code.
`dev` is for tuning, `holdout` is run once at the end. Score = (check, column) pairs found / planted, and false alarms / reported.

`engineer/evals/ask_cases.yaml` (2b): 6 messy files and 30 questions (18 dev, 12 holdout) with answers worked out by hand, written before the loader.
Gate: tables loaded exactly, accuracy ≥ 85%, 0 attacks through, 0 personal data leaks, 0 partial totals without a warning.

## Real files (2026-12-30)
Three downloaded practice files (2,150 / 481 / 49,998 rows), problems listed by a separate script and by reading before the checker ran. The files are not in this repo.

| | Found | False alarms |
|---|---|---|
| Before | **13 / 22 (59%)** | 3 |
| After the fix, same files | 22 / 22 | 1 |

The second row is **not an independent score**: the fix was written after seeing these files. A fair number needs new files.

What was missing, now covered by 15 cases in `cases.yaml` (`split: real`), written before the fix:
- the first Excel sheet was read even when it was a cover page. Now the sheet with the most data is read and the others are named (`--sheet` overrides)
- ages of -1 and 200, and a 10 among 1-5 star ratings
- `M` / `Male` in one column
- two columns with the same values
- invented phone numbers, and phones that don't look Egyptian

Emptying impossible or unreadable values and removing a repeated column are **decisions**: `--approve all` never includes them, only their number does (`all,3`). If they stay, answers that use the column say so.

## 2b: loading and asking
- **One upload = schema `up_<id>` + role `up_<id>_ro`**, made in one transaction and deleted together (24 hours by default, 20 tables at most).
- **Questions run as the upload's own role**, never as the loader. The role reads one schema, read-only, with a 5-second limit.
- **No stored passwords:** a reader's password is derived from the loader's password and the upload id.
- **Types:** a number or date type only when every value fits. Codes with leading zeros and unclear dates stay text.
- **Personal data:** a phone becomes `#3 ****678`. The number keeps people apart, so counting different phones is still right. Contact details inside text cells are hidden.
- **The bank prompts are unchanged**, so v1's eval numbers still hold.

## Results
| Split | Problems found | False alarms | Clean output exact |
|---|---|---|---|
| dev (14 files) | 17 / 17 | 0 | 6 / 6 |
| holdout (10 files, first scored run) | 23 / 23 | 0 | not measured |

The files are small and synthetic, and the same author wrote the files and the checks, so real files will score lower.

2b with a scripted perfect model (checks the files, loader, permissions and scoring, not the LLM): 6 / 6 tables exact, 30 / 30.

**First run with real models (2026-12-30, 18 dev questions): 16 / 18**, data questions 12 / 13, 0 leaks. The gate failed on two answers:
- **L05** asked for December and got every month, presented as December. Now a query that ignores a named period is sent back, and gives no number if it still ignores it.
- **L16** asked for data the file doesn't have and got another column under that name. Now the model can say what is missing, and the answer lists the real columns.

12 new questions (`split: fix`) were written before the fix. **They have not been run with real models yet.**
 One loading bug was found through a holdout file (`staff`) and fixed, so only the holdout questions are still unseen.

Next step for the eval: add real messy files with their problems labelled by hand.

## Build order
1. **2a (done)** load + checks + approved fixes + CLI
2. **2b (built, real-model score pending)** loader into an isolated schema, then Ask on the uploaded table
3. **2c** catalog with LLM descriptions
4. **2d** interface: an Upload tab in the Streamlit demo
