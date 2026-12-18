# Quiz Results to Teacher Report

This Ironhack project helps teachers identify which algebra skills need more practice. Python validates synthetic quiz responses, calculates weighted scores and prepares a teacher-reviewed report for Notion.

**Start with the offline demo.** It uses one student, three questions and a saved LLM response. No API keys are needed. You can also grade all 20 students locally, run an opt-in single-student live LLM check for S001, or generate the full-class report with live OpenAI calls and optionally publish it to Notion.

## Setup

Open a terminal at the repository root. The project was tested with Python 3.14.6. Skip the second command if the project already has a working virtual environment.

PowerShell (Windows):

```powershell
Set-Location project-1
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Bash (macOS/Linux):

```bash
cd project-1
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Run the remaining commands from `project-1`. Reactivate the environment in each new terminal. If PowerShell blocks activation, replace `python` in the install and run commands with `.\.venv\Scripts\python.exe`; in bash use `.venv/bin/python` instead. In VS Code, select that executable using **Python: Select Interpreter**.

## Run offline

The `python ...` commands in this section work the same in PowerShell and bash.

### Verify the sample

```text
python src/integration.py --sample
```

Expected output

```text
Sample validated: S001, 1/4 points, 2 exercises, 26 blocks. Offline only.
```

The demo converts [valid input](examples/input_valid.json) to temporary CSVs, grades them, validates the [saved LLM response](examples/llm_response.json) and compares the generated report with the [expected output](examples/output_record.json). The [invalid input](examples/input_invalid.json) illustrates five rejected rows for comparison.

S001 earns one point for Q01, skips Q02 and answers Q04 incorrectly. Each skipped or incorrect question receives a worked explanation and two distinct practice questions of the same skill and difficulty. The first eligible question for each skill also gets a simple topic refresher with an analogy, a plausible textbook/chapter/page reference, a real-life example and an open reflection question; later questions for the same skill omit the refresher. If the LLM repeats refresher text on a later exercise for the same skill, validation normalizes it to `""` and the report still shows only the first refresher per skill. The four worked solutions appear in a separate teacher section.

### Run the tests

```text
python -m pytest
```

[pytest.ini](pytest.ini) selects the tests in `tests/`. They mock Notion and LLM requests and make no live API calls. Keep personal files outside `.pytest_tmp/` because pytest clears that directory when creating temporary fixtures.

### Grade the full class locally

Run this snippet to print the class summary without publishing anything.

PowerShell:

```powershell
@'
from pprint import pprint
from src.input_validation import validate_inputs
from src.grading import grade_quiz

inputs = validate_inputs("data/quiz_questions.csv", "data/student_responses.csv")
if not inputs["can_grade"]:
    pprint(inputs["errors"])
    raise SystemExit(inputs["stop_reason"])
results = grade_quiz(inputs)
print("Rejected rows:", results["rejected_rows_count"])
pprint(results["class_summary"])
'@ | python -
```

Bash:

```bash
python - <<'PY'
from pprint import pprint
from src.input_validation import validate_inputs
from src.grading import grade_quiz

inputs = validate_inputs("data/quiz_questions.csv", "data/student_responses.csv")
if not inputs["can_grade"]:
    pprint(inputs["errors"])
    raise SystemExit(inputs["stop_reason"])
results = grade_quiz(inputs)
print("Rejected rows:", results["rejected_rows_count"])
pprint(results["class_summary"])
PY
```

The full quiz has 15 questions worth 30 points. Skips earn zero. Rejected-only questions are excluded from the student's maximum score and skill averages. Valid answers take precedence over rejected rows. Skill percentages count eligible questions equally, while student scores use question points. See [contracts.md](contracts.md) for details.

## Optional live LLM run

The single-student command runs only the synthetic S001 example. It validates and grades the example, builds the learning-support payload and prompt, makes one logical LLM request, validates the reply and builds a local report. It never publishes to Notion. The full-class commands run one live LLM request for each eligible student and are described below.

Create `.env` from `.env.example` if needed, then set the OpenAI values in `project-1/.env`. Notion settings are not used by this command.

| Variable | Purpose |
|---|---|
| `OPENAI_API_KEY` | Required API key. Never commit or print it. |
| `OPENAI_MODEL` | Required model name; the example uses `gpt-5.4-mini`. |
| `OPENAI_MAX_OUTPUT_TOKENS` | Optional output limit; the example uses `5000`. |
| `OPENAI_USE_TEMPERATURE` | Set to `true` to send the fixed temperature `0.1`; otherwise it is omitted. |
| `OPENAI_REASONING_EFFORT` | Optional `reasoning.effort` value. Allowed values are `none`, `minimal`, `low`, `medium`, `high` and `xhigh`; the example uses `low`. Leave unset to omit the field. |

Run from `project-1`:

```text
python src/integration.py --live-student S001
```

The command prints the model, retry count and token usage to stdout when available. Transient timeouts, rate-limit HTTP 429 and HTTP 5xx responses use bounded retries with a `Warning: ... Retrying in <N>s (attempt <X> of 3).` line on stderr; `insufficient_quota` and invalid model output stop immediately. On 429, numeric `Retry-After` is respected up to 60 seconds.

Errors go to stderr as one short `Error [CODE]: <what happened>. <next step>.` line, without a traceback, raw JSON or request headers.

| Error code | Meaning | Exit code |
|---|---|---:|
| `LLM_REQUEST_REJECTED` | HTTP 400 rejected request or parameter | 3 |
| `LLM_QUOTA_EXHAUSTED` | HTTP 429 reports no remaining quota | 3 |
| `LLM_RATE_LIMITED` | HTTP 429 retries exhausted or wait above limit | 3 |
| `LLM_SERVER_ERROR` | HTTP 5xx retries exhausted | 3 |
| `LLM_AUTH_FAILED` | HTTP 401 rejected the API key | 3 |
| `LLM_MODEL_NOT_FOUND` | HTTP 404 model not found | 3 |
| `LLM_REQUEST_FAILED` | Any other non-2xx response | 3 |
| `LLM_UNREACHABLE` | Timeout or connection failure | 3 |
| `LLM_OUTPUT_INVALID` | Model reply failed validation | 3 |
| `LLM_CONFIGURATION` | Missing or invalid OpenAI setting | 3 |

Process exit codes are `0` for success, `2` for invalid input or arguments, `3` for LLM failures and `4` for Notion delivery or connectivity failures.

Notion delivery errors use the same `Error [CODE]: ...` stderr format and exit code `4`:

| Notion code | Meaning |
|---|---|
| `NOTION_AUTH_FAILED` | HTTP 401/403 authentication or permission failure |
| `NOTION_PARENT_NOT_FOUND` | HTTP 404 on the configured parent or its children |
| `NOTION_RATE_LIMITED` | HTTP 429 retries exhausted |
| `NOTION_DELIVERY_UNCERTAIN` | Timeout, connection failure or uncertain read-back after a write |
| `NOTION_PUBLISH_PARTIAL` | A create succeeded but an append batch failed or the existing page is incomplete |
| `NOTION_DUPLICATE_AMBIGUOUS` | Multiple matching report pages found |
| `NOTION_VERIFY_FAILED` | Published page could not be verified |
| `NOTION_DELIVERY_IN_PROGRESS` | Another publisher holds the active delivery claim |
| `NOTION_REQUEST_FAILED` | Other confirmed Notion request failure |
| `NOTION_CONFIGURATION` | Missing or invalid Notion setting |

Evidence for dry runs and `--live-student` is saved under `evidence_local/`, which is ignored by git. Each run stores the payload, prompt, raw reply, report and run metadata. If validation or the API call fails, the raw reply when available and sanitized error details are saved before the command stops. Published full-class runs store their evidence under `evidence_published/` instead (see below); that folder is kept in the project (not gitignored) as the end-to-end evidence deliverable and contains real Notion page IDs, so keep it teacher-restricted. The prompt template is in [src/prompts/llm_prompt.md](src/prompts/llm_prompt.md), and the worked example is in [examples/prompt_example.json](examples/prompt_example.json).

### Generate and optionally publish the full class

Run from `project-1`:

```text
python src/integration.py --full-class
python src/integration.py --full-class --publish
```

Both commands read `data/quiz_questions.csv` and `data/student_responses.csv`. They stop before any LLM call if input validation blocks grading. Perfect-score students receive zero LLM calls; every other student receives one logical LLM request, for up to 20 calls on the current data. The run stops before Notion delivery if any reply fails validation. Every invocation generates a fresh timestamped evidence directory with per-student payloads, prompts, replies, reports and a `run.json` summary: dry runs use `evidence_local/full_<timestamp>/`, while `--publish` runs use `evidence_published/full_<timestamp>/` together with `evidence_published/delivery_state.sqlite3`.

`--full-class` is a dry run: it generates and validates the whole report (or loads and revalidates the folder given with `--evidence`) and prints the student count, exercise count, token usage, block count and evidence path, without requiring Notion settings or writing to Notion. It ends with `No Notion page created.`.

`--full-class --publish` always makes fresh LLM calls for every eligible student, validates the replies, saves a new evidence folder under `evidence_published/` and publishes one new teacher-only report page. It never reuses previous evidence and never skips a run because the same inputs were published before. Repeated commands with identical inputs therefore create separate report pages with separate LLM output. `--evidence PATH` is available only for dry-run revalidation with `--full-class`; combining it with `--publish` is rejected. `--publish-full-class` remains a deprecated alias for `--full-class --publish`.

Each published run folder records the request (`payload.json`, `prompt.txt`, `blocks.json`), the response (`raw_reply.txt`), and the final destination record (`destination.json` alongside `report.json` and `run.json`). `destination.json` stores the title, parent page ID, page ID, run ID, delivery status, verification flag, block count, timestamp and, for partial deliveries, the failed batch. It is also written with `verified: false` when publishing is partial, uncertain, failed or fails verification. Published evidence contains real Notion page IDs and must stay teacher-restricted.

In an interactive terminal, both full-class commands show LLM progress on stderr while each student is processed: `[ 3/20] S003 | LLM generating feedback... 12.4s`, replaced by `[ 3/20] S003 | validated (12.4s)` on success, followed by `LLM generation complete: 20/20 validated. Preparing report...`. The spinner pauses for retry warnings and is disabled when stderr is redirected or `TERM=dumb`, so stdout and captured logs stay clean.

The published teacher page is laid out as a dashboard: a three-column KPI row, native skill and score tables, per-student skill progress bars, colored support and review callouts, and a separate teacher-only worked-solutions section. During publishing, three PNG charts are generated with `matplotlib` into `evidence_published/full_<timestamp>/charts/` and uploaded through the Notion File Upload API: class skill mastery, score distribution, and a student-by-skill mastery heatmap. Chart generation and upload are best-effort; if either fails, the page still publishes using the native layout and tables.

The page title stays `Quiz Report – QUIZ001`. Each invocation gets a unique run ID: `QUIZ001-<sha256 of quiz_questions.csv>-<sha256 of student_responses.csv>-<UTC timestamp>-<random token>`. The full run ID is the first body block. Content order is: class summary with students, questions, max points, rejected rows, skill percentages, students needing support and perfect-score students; one section per student with score, skills, traceability and student material; one clearly separated teacher-only worked-solutions section grouped per student; and a final review note. Every exercise includes student ID, question ID and submission ID (or `null` for a skip). Within an exercise, the specific correction is followed by a blue `Topic refresher` callout when present and then by the two numbered practice questions. Topic refreshers and their textbook/page references are LLM-generated illustrations and must be checked by the teacher.

Notion delivery:
- Blocks are sent in order in batches of at most 100 total blocks, including nested layout children: one `POST pages` for the first batch and `PATCH blocks/<id>/children` for the rest, with a 0.4s pause between writes and bounded request payload size.
- Text longer than 2000 characters is split at word boundaries into separate text blocks or rich-text parts. Dashboard layout uses Notion tables, columns, callouts, and uploaded image blocks.
- The page is verified after publishing: parent, block count, and block content including nested table and column children as well as the first and last blocks.
- Progress is written to stderr: `Publishing batch 3/10 (100 blocks)...`. Success is written to stdout: `Published: <page id> | blocks: <n> | run: <short id>`.
- If an append fails midway, the partial page is retained, delivery is marked partial with the failed batch, and no second page is created by that invocation. If creation times out or is uncertain, the invocation reconciles by searching Notion for its unique run ID before any retry; it never blindly re-creates the page. Verification failures are also stopped for manual review.

Delivery state is stored in `evidence_published/delivery_state.sqlite3`, with a unique key on parent page ID and run ID. Each successful invocation records its own delivered attempt. See [Full-report delivery tracking](#full-report-delivery-tracking) for claim, reconciliation and failure behavior.

## Optional Notion setup and delivery

1. Create or select an internal Notion integration in the workspace containing **Teacher Reports**. Enable read access and, for page creation, insert access.
2. Connect the integration to the parent page. Confirm that only teachers can access it because the report includes solutions.
3. Create the local configuration if needed. In PowerShell run `if (-not (Test-Path .env)) { Copy-Item .env.example .env }`; in bash run `[ -f .env ] || cp .env.example .env`.
4. Set `NOTION_API_KEY` to the integration token and `NOTION_PARENT_PAGE_ID` to the parent page ID in `.env`. Use the ID alone without the rest of the URL. For `--full-class --publish`, set `OPENAI_API_KEY` as well because every publish run generates fresh LLM output. Offline sample and Notion demo commands do not need an OpenAI key. Never commit or share `.env`.

| Command | Effect |
|---|---|
| `python src/integration.py` | Check authentication and parent access, then look for the connectivity test page. Read-only. |
| `python src/integration.py --create-test-page` | Create **Ironhack - Notion connectivity test** if absent and verify its parent. |
| `python src/integration.py --publish-sample` | Validate the sample, create **Quiz Report – QUIZ001** if absent and verify the page contents. |
| `python src/integration.py --full-class` | Generate and validate the full-class report with live LLM calls; save dry-run evidence in `evidence_local/` only. |
| `python src/integration.py --full-class --publish` | Generate fresh LLM output for every eligible student, validate it, create a new Notion report page every time, and save the request, response and destination record in `evidence_published/`. |
| `python src/integration.py --full-class --evidence PATH` | Revalidate raw replies from `PATH` for an offline dry run; cannot be combined with `--publish`. |
| `python src/integration.py --publish-full-class` | Deprecated alias for `--full-class --publish`. |

The sample publish command searches child pages by exact title and reuses a verified match. Full-class publishing intentionally creates a new page on every run, even with unchanged inputs. If a create or append request times out or returns a server error, check Notion before retrying. Full-class delivery uses the local SQLite state and reconciliation process below for the current invocation.

For HTTP 401, check the token. For 403 or 404, check the parent ID, workspace, page connection and permissions. Teachers must verify the mathematics and remove solutions and review metadata before sharing material.

## Sample workflow

```mermaid
flowchart TD
    A["Synthetic JSON input"] --> B["Convert to CSV and validate"]
    B --> C{"Can grading proceed?"}
    C -->|No| X["Stop and review errors"]
    C -->|Yes| D["Grade in Python"]
    D --> E["Validate exercises and build report"]
    F["Saved LLM response"] --> E
    E --> G{"Matches expected report?"}
    G -->|No| X
    G -->|Yes| H{"Publish requested?"}
    H -->|No| I["Offline verification complete"]
    H -->|Yes| J{"Matching page title?"}
    J -->|None| K["Create teacher-only page"]
    J -->|One| L["Verify parent and report blocks"]
    J -->|Multiple| X
    K --> L
    L -->|Mismatch| X
    L -->|Verified| M["Ready for teacher review"]
```

### Trust boundaries

| Crossing | Control |
|---|---|
| CSV to Python | Validate fields, references and duplicates before grading. |
| Python to LLM (live commands) | Send only eligible questions for one student at a time. Omit scores and rejected rows. Retry only transient failures. |
| Saved or generated response to Python | Check JSON structure, eligibility, metadata, practice pairs and solutions. |
| Python to Notion | Require explicit publication, verify the created page for full-class runs, and verify sample-page reuse where applicable. |

## Success criteria for the finished project

| # | Criterion | How it is measured | Target |
|---|---|---|---|
| 1 | Grading accuracy | Grade all 20 students and manually check three against the answer key | 100% match |
| 2 | Valid data in | Rows that break an input rule are rejected and logged with a reason | 100% of the invalid example rows rejected |
| 3 | No false "wrong" answers | Rejected rows are excluded from grading | 0 rejected rows counted as wrong |
| 4 | Exercise coverage | Compare support items with incorrect and skipped questions | One explanation, one first-per-skill topic refresher (`""` on repeats), two practice questions and two teacher solutions per eligible question |
| 5 | LLM stays in its role | Validation of every LLM response: valid JSON, required fields, known `question_id` and `skill` | 0 invalid LLM responses reach Notion |
| 6 | Perfect-score students | All valid questions answered correctly | 0 LLM calls for them |
| 7 | Delivery | Run on the full dataset creates a Notion report page | 1 new page created per invocation with class summary and all students |
| 8 | Fresh repeated runs | Run the same input twice | 2 pages created, 2 runs of fresh LLM output |
| 9 | Failure handling | Tests for the six required failure cases, each with a clear error message and saved evidence | 6 of 6 cases pass |
| 10 | Traceability | Trace by student and question ID. Include submission ID for incorrect answers and null for skips | 100% of exercises |
| 11 | Secrets | Search the repository for API keys | 0 secrets committed; `.env` ignored |
| 12 | Reproducibility | Run the project from a clean environment using only the README | Works without manual fixes |
| 13 | Demo | Day 5 presentation | 5–7 minutes, happy path + 1 failure case + 1 `agents.md` decision |

## Full-report delivery tracking

The full-class publish command keeps delivery state in `evidence_published/delivery_state.sqlite3`. The SQLite table has a composite unique key on the configured parent page ID and the run ID, and stores status, page ID, block count, failed batch and timestamp. The publish path checks this state before any LLM call.

### Identifying a run

Read each input file once and use the same snapshot for validation and hashing. Compute the full SHA-256 hex digest of each file's original bytes. Build the run ID with both input fingerprints plus a unique invocation token.

```text
QUIZ001-<quiz_questions.csv digest>-<student_responses.csv digest>-<UTC timestamp>-<random token>
```

Use the pair of destination parent page ID and run ID as the delivery key. Every invocation gets a fresh key, so repeating the same inputs under the same parent creates a new page rather than being skipped. Changing either file changes the input fingerprints in the run ID. Timestamps, generated exercises and retry counts in one invocation do not change that invocation's key.

### Checking delivery

1. Stop if input validation blocks grading. Every publish invocation gets a new unique run ID before work starts.
2. Claim the `(parent page ID, run ID)` key in a SQLite transaction before starting work. A second worker that finds an active claim stops without creating a page.
3. Generate fresh LLM output for every eligible student and validate every reply. Never reuse older evidence for a publish run. Persist `pending_delivery` before sending the create request.
4. Create one new report page, record its page ID and verified status in `destination.json` and mark `delivered` only after verifying the parent, block count and content.
5. Release the claim after a confirmed pre-delivery failure. After a timeout, crash or uncertain response in the current invocation, set `uncertain` and reconcile against Notion using the unique run ID before any retry. If creation succeeded but an append fails, mark `partial` with the failed batch and keep the existing page; that invocation never creates a second page. If delivery cannot be established, stop for manual verification. Every publish outcome writes `destination.json`, with `verified: false` for non-delivered outcomes.

Keep the evidence and delivery database teacher-restricted. `evidence_local/` stays outside version control; `evidence_published/` is the end-to-end evidence deliverable and contains real Notion page IDs, so never share it publicly. Separate installations must share a delivery coordinator before running concurrently.

### Acceptance checks

| Scenario | Expected result |
|---|---|
| First successful run | One report and one delivered record |
| Identical inputs on a later invocation | New run ID, fresh LLM calls, and one new page |
| Either CSV changes | New input fingerprints in the run ID, subject to validation |
| Two workers claim the same key | Only one proceeds |
| Creation times out and delivery remains uncertain | Reconcile the current invocation; no second create without a complete unique match |
| Append fails midway | Partial page retained, failed batch recorded, no second page from that invocation |
| Any publish outcome | `destination.json` records status, page ID when created, block count and `verified` flag |

## Scope limits

**In scope**
- One real problem: turning quiz results into a teacher-reviewed report of feedback and practice exercises.
- Two systems: synthetic CSV files (source) and the Notion API (destination).
- One LLM call per student with incorrect or skipped answers. Python alone determines grades and eligibility. The live commands support both the synthetic S001 example and the full 20-student class.
- One topic area (high-school algebra), 5 skills, 15 multiple-choice questions, 20 synthetic students.
- A complete happy path and tests for the six required failure cases.
- Public, synthetic data only. Credentials in environment variables.

**Out of scope**
- Agents, MCP and RAG.
- Separate dashboard applications, web UI, login or user accounts.
- Multi-tenant features.
- Extra systems or data sources.
- Open-ended answers or partial credit.
- Real student data.
- Claims that the exercises improve learning. The output is a draft for teacher review.
- Any decision or grade that goes to students automatically.
