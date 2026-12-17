# Quiz Results to Teacher Report

This Ironhack project helps teachers identify which algebra skills need more practice. Python validates synthetic quiz responses, calculates weighted scores and prepares a teacher-reviewed report for Notion.

**Start with the offline demo.** It uses one student, three questions and a saved LLM response. No API keys are needed. You can also grade all 20 students locally, or run an opt-in single-student live LLM check for S001. Full-class live generation and full-class Notion delivery are still planned.

## Setup on Windows

Open PowerShell at the repository root. The project was tested with Python 3.14.6. Skip the second command if the project already has a working virtual environment.

```powershell
Set-Location project-1
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Run the remaining commands from `project-1`. Reactivate the environment in each new terminal. If PowerShell blocks activation, replace `python` in the install and run commands with `.\.venv\Scripts\python.exe`. In VS Code, select that executable using **Python: Select Interpreter**.

## Run offline

### Verify the sample

```powershell
python src/integration.py --sample
```

Expected output

```text
Sample validated: S001, 1/4 points, 2 exercises, 24 blocks. Offline only.
```

The demo converts [valid input](examples/input_valid.json) to temporary CSVs, grades them, validates the [saved LLM response](examples/llm_response.json) and compares the generated report with the [expected output](examples/output_record.json). The [invalid input](examples/input_invalid.json) illustrates five rejected rows for comparison.

S001 earns one point for Q01, skips Q02 and answers Q04 incorrectly. Each skipped or incorrect question receives a worked explanation and two distinct practice questions of the same skill and difficulty. The four worked solutions appear in a separate teacher section.

### Run the tests

```powershell
python -m pytest
```

[pytest.ini](pytest.ini) selects the tests in `tests/`. They mock Notion and LLM requests and make no live API calls. Keep personal files outside `.pytest_tmp/` because pytest clears that directory when creating temporary fixtures.

### Grade the full class locally

Run this PowerShell snippet to print the class summary without publishing anything.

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

The full quiz has 15 questions worth 30 points. Skips earn zero. Rejected-only questions are excluded from the student's maximum score and skill averages. Valid answers take precedence over rejected rows. Skill percentages count eligible questions equally, while student scores use question points. See [contracts.md](contracts.md) for details.

## Optional live LLM run

The live command currently runs only the synthetic S001 example. It validates and grades the example, builds the learning-support payload and prompt, makes one logical LLM request, validates the reply and builds a local report. It never publishes to Notion. Full-class live generation is still planned.

Create `.env` from `.env.example` if needed, then set the OpenAI values in `project-1/.env`. Notion settings are not used by this command.

| Variable | Purpose |
|---|---|
| `OPENAI_API_KEY` | Required API key. Never commit or print it. |
| `OPENAI_MODEL` | Required model name; the example uses `gpt-5.4-mini`. |
| `OPENAI_MAX_OUTPUT_TOKENS` | Optional output limit; the example uses `5000`. |
| `OPENAI_USE_TEMPERATURE` | Set to `true` to send the fixed temperature `0.1`; otherwise it is omitted. |
| `OPENAI_REASONING_EFFORT` | Optional `reasoning.effort` value. Allowed values are `none`, `minimal`, `low`, `medium`, `high` and `xhigh`; the example uses `low`. Leave unset to omit the field. |

Run from `project-1`:

```powershell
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

Evidence is saved under `evidence_local/`, which is ignored by git. Each run stores the payload, prompt, raw reply, report and run metadata. If validation or the API call fails, the raw reply when available and sanitized error details are saved before the command stops. The prompt template is in [src/prompts/llm_prompt.md](src/prompts/llm_prompt.md), and the worked example is in [examples/prompt_example.json](examples/prompt_example.json).

## Optional Notion setup and delivery

1. Create or select an internal Notion integration in the workspace containing **Teacher Reports**. Enable read access and, for page creation, insert access.
2. Connect the integration to the parent page. Confirm that only teachers can access it because the report includes solutions.
3. Create the local configuration if needed. In PowerShell run `if (-not (Test-Path .env)) { Copy-Item .env.example .env }`.
4. Set `NOTION_API_KEY` to the integration token and `NOTION_PARENT_PAGE_ID` to the parent page ID in `.env`. Use the ID alone without the rest of the URL. OpenAI settings are only needed for the live LLM command, not the offline sample or Notion demo. Never commit or share `.env`.

| Command | Effect |
|---|---|
| `python src/integration.py` | Check authentication and parent access, then look for the connectivity test page. Read-only. |
| `python src/integration.py --create-test-page` | Create **Ironhack - Notion connectivity test** if absent and verify its parent. |
| `python src/integration.py --publish-sample` | Validate the sample, create **Quiz Report – QUIZ001** if absent and verify the page contents. |

The sample searches child pages by exact title. It reuses a verified match and stops for review if multiple pages or different content are found. If a create request times out, check Notion before retrying. This check does not protect against concurrent publishers.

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
| Python to LLM (live command) | Send only eligible questions for one synthetic student. Omit scores and rejected rows. Retry only transient failures. |
| Saved or generated response to Python | Check JSON structure, eligibility, metadata, practice pairs and solutions. |
| Python to Notion | Require explicit publication, check for an existing page and verify delivery. |

## Success criteria for the finished project

| # | Criterion | How it is measured | Target |
|---|---|---|---|
| 1 | Grading accuracy | Grade all 20 students and manually check three against the answer key | 100% match |
| 2 | Valid data in | Rows that break an input rule are rejected and logged with a reason | 100% of the invalid example rows rejected |
| 3 | No false "wrong" answers | Rejected rows are excluded from grading | 0 rejected rows counted as wrong |
| 4 | Exercise coverage | Compare support items with incorrect and skipped questions | One explanation, two practice questions and two teacher solutions per eligible question |
| 5 | LLM stays in its role | Validation of every LLM response: valid JSON, required fields, known `question_id` and `skill` | 0 invalid LLM responses reach Notion |
| 6 | Perfect-score students | All valid questions answered correctly | 0 LLM calls for them |
| 7 | Delivery | Run on the full dataset creates a Notion report page | 1 page created with class summary and all students |
| 8 | Duplicate protection | Run the same input twice | 0 additional pages on the second run |
| 9 | Failure handling | Tests for the six required failure cases, each with a clear error message and saved evidence | 6 of 6 cases pass |
| 10 | Traceability | Trace by student and question ID. Include submission ID for incorrect answers and null for skips | 100% of exercises |
| 11 | Secrets | Search the repository for API keys | 0 secrets committed; `.env` ignored |
| 12 | Reproducibility | Run the project from a clean environment using only the README | Works without manual fixes |
| 13 | Demo | Day 5 presentation | 5–7 minutes, happy path + 1 failure case + 1 `agents.md` decision |

## Planned duplicate-run detection for full reports

This is the delivery design for the Notion integration. The current validator and grader do not create pages.

### Identifying a run

Read each input file once and use the same snapshot for validation and hashing. Compute the full SHA-256 hex digest of each file's original bytes. Build the run ID in this fixed order.

```text
QUIZ001-<quiz_questions.csv digest>-<student_responses.csv digest>
```

Use the pair of destination parent page ID and run ID as the delivery key. Repeating the same inputs under the same parent must create zero additional pages. Changing either file creates a new run, even if only whitespace, line endings or row order changed. Row order matters because the first valid duplicate wins. Timestamps, generated exercises and retry counts do not affect the key.

### Checking delivery

1. Stop if validation blocks grading. For an eligible run, check delivery before any LLM call or page creation.
2. Use a persistent local SQLite table with a unique key on the parent and run ID. A single integration instance owns delivery. Claim the key in a transaction before starting work. A second worker must skip an active claim.
3. If the key is already delivered, return the saved page ID and report "Duplicate run skipped". Otherwise, check existing reports under the parent for the exact run ID, including all result pages. Include the run ID in the report body when creating the page. Keep the report title unchanged.
4. If one complete matching report exists, record its page ID as delivered and skip creation. If multiple matches or a partial report exist, stop for teacher review. If the lookup fails, stop without creating a page.
5. For a new run with no match, prepare and validate the report. Persist a pending delivery state before sending the create request. Record the returned page ID and mark delivery complete only after confirming the report was created.
6. Retry a confirmed pre-delivery failure with the same key. After a timeout, crash during delivery or uncertain response, reconcile the pending key against Notion before retrying. If delivery cannot be established, require manual verification before another create request. Never blindly retry page creation.

Keep the local database private and outside version control. Separate installations must share a delivery coordinator before running concurrently.

### Acceptance checks

| Scenario | Expected result |
|---|---|
| First successful run | One report and one delivered record |
| Identical inputs after restart | Same page ID, no additional page or LLM call |
| Either CSV changes | New run ID, subject to validation |
| Two workers claim the same key | Only one proceeds |
| Local history missing, matching complete report found | Recover the page ID and skip creation |
| Creation times out and delivery remains uncertain | Stop for verification without a second create request |

## Scope limits

**In scope**
- One real problem: turning quiz results into a teacher-reviewed report of feedback and practice exercises.
- Two systems: synthetic CSV files (source) and the Notion API (destination).
- One LLM call per student with incorrect or skipped answers. Python alone determines grades and eligibility. The current live command supports one synthetic student; full-class orchestration is planned.
- One topic area (high-school algebra), 5 skills, 15 multiple-choice questions, 20 synthetic students.
- A complete happy path and tests for the six required failure cases.
- Public, synthetic data only. Credentials in environment variables.

**Out of scope**
- Agents, MCP and RAG.
- Dashboards, web UI, login or user accounts.
- Multi-tenant features.
- Extra systems or data sources.
- Open-ended answers or partial credit.
- Real student data.
- Claims that the exercises improve learning. The output is a draft for teacher review.
- Any decision or grade that goes to students automatically.
