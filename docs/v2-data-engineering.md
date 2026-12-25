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
| `loader` (next) | Write to one upload schema with its own role | Touch `core`, `agent`, `audit` or another upload |
| LLM (next) | See column names, types and masked samples | See full sensitive values, approve fixes |

### Threat model
| Threat | Defence |
|---|---|
| Huge file or zip bomb | Size checked before parsing, unzipped size checked for Excel, row and column caps |
| Formula injection in the output | Cells that start with `=`, `+`, `@` or a non-numeric `-` are found and neutralised in exports |
| Instructions hidden in cells | Cells are data; the pipeline has no step that follows text |
| Personal data in reports | Sensitive columns are detected and examples are masked |
| Silent data loss | Approval per fix, change log, original kept |
| One user reading another's upload (public demo) | One schema and role per upload, deleted after a time limit (built with the loader) |

## 5. Eval set
`engineer/evals/cases.yaml`: 24 small files with planted problems and clean control files, written before the code.
`dev` is for tuning, `holdout` is run once at the end. Score = (check, column) pairs found / planted, and false alarms / reported.

## Results
| Split | Problems found | False alarms | Clean output exact |
|---|---|---|---|
| dev (14 files) | 17 / 17 | 0 | 6 / 6 |
| holdout (10 files, first scored run) | 23 / 23 | 0 | not measured |

The files are small and synthetic, and the same author wrote the files and the checks, so real files will score lower.
Next step for the eval: add real messy files with their problems labelled by hand.

## Build order
1. **2a (done)** load + checks + approved fixes + CLI
2. **2b** loader into an isolated schema, then Ask on the uploaded table
3. **2c** catalog with LLM descriptions
4. **2d** interface: an Upload tab in the Streamlit demo
