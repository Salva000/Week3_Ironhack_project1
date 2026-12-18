# agents.md – Project 1: Quiz Results to Teacher Report

## 1. Project purpose
Teachers lack a quick way to see which skills each student is missing after a quiz. This integration reads synthetic maths quiz results from CSV files, grades them in Python, asks an LLM to write an explanation, a topic refresher and two distinct practice questions, with teacher-only worked solutions, for each incorrect or skipped answer, validates everything, and creates a teacher-review report page in Notion.

You are helping implement this one integration. Read `contracts.md` before writing any code.

## 2. Active scope
- Source: `data/quiz_questions.csv` (answer key) and `data/student_responses.csv` (answers).
- Destination: Notion API, one teacher-only child page per run under the page in `NOTION_PARENT_PAGE_ID`. `--full-class` without `--publish` creates no Notion page.
- One LLM call per student, only if the student has at least one incorrect or skipped answer.
- Python does ALL grading, scoring, validation, routing and duplicate checks.
- The LLM ONLY writes feedback text, topic refreshers and exercise text.

## 3. System contracts (summary; full rules in `contracts.md`)
- **Input:** each row needs `submission_id`, `student_id`, `question_id`, `selected_option` (A–D). Invalid rows are rejected, logged with a reason, and never counted as wrong answers. Missing columns or an empty file reject the whole file.
- **LLM:** receives only `student_id` and that student's eligible incorrect and skipped questions. Returns JSON only: `student_id` and a list of `exercises` (`question_id`, `answer_type`, `skill`, `difficulty`, `explanation`, `topic_explanation`, `practice_questions`). The first exercise for each skill has a simple topic refresher with a plausible textbook/chapter/page reference, real-life example and open reflection question; later exercises for that skill use `""`. If the LLM repeats non-empty refresher text on a later exercise for the same skill, Python normalizes it to `""` and the report still displays only the first refresher per skill. Each exercise has exactly two distinct `practice_questions`, each with `question` and a `teacher_solution` for teachers only. The LLM must not invent or change identifiers, grades, points, skills or difficulties (the illustrative citation is the only permitted generated reference).
- **Output:** only validated results go to Notion. Every exercise must match one of the student's eligible incorrect or skipped questions. Python attaches `submission_id` and `question_id` to each validated report exercise.
- **Evidence:** every run saves the request (payload and prompt), the response (raw reply) and the final destination record. Dry runs and `--live-student` write to `evidence_local/`; published runs write to `evidence_published/`, including `destination.json` with the page IDs, delivery status, verification flag and block count.
- If `contracts.md` and this file disagree, stop and ask. Do not choose silently.

## 4. Repository map
- `data/` – synthetic CSV input files. Read-only.
- `src/input_validation.py` – loads and validates both CSV files.
- `src/llm_transform.py` – builds the LLM request and calls the LLM.
- `src/output_validation.py` – validates the LLM response and the Notion payload.
- `src/integration.py` – runs the full flow and the Notion client.
- `examples/` – valid and invalid inputs, one LLM response, one output record.
- `tests/` – automated tests.
- `evidence_local/` – dry-run and `--live-student` evidence; ignored by git.
- `evidence_published/` – end-to-end published-run evidence with request, response and `destination.json`; teacher-restricted.
- `contracts.md`, `README.md`, `.env.example`, `requirements.txt`.

## 5. Commands to run and test
Run from the project-1 folder:
- Install: `pip install -r requirements.txt`
- Run: `python src/integration.py`
- Test: `python -m pytest tests/`
- Full-class dry run: `python src/integration.py --full-class`
- Full-class publish: `python src/integration.py --full-class --publish`
- Revalidate saved evidence for an offline dry run only: `python src/integration.py --full-class --evidence PATH` (cannot be combined with `--publish`)
(Adjust these if the actual commands change, and update this file.)

## 6. Definition of done
- The happy path runs end to end.
- The LLM performs one defined transformation per student.
- Output passes validation before it is sent to Notion.
- At least these failure cases are handled with clear error messages and tests: missing required field, invalid value or type, LLM response that is not valid JSON, LLM response with a missing field, Notion API failure, duplicate record.
- Evidence is saved for successful and failed runs, including the request, response and final destination record; published runs save under `evidence_published/`.
- README and setup instructions are complete and reproducible from a clean environment.

## 7. Rules for secrets
- Never write API keys or tokens in code, tests, logs, examples or documentation.
- Page IDs may be stored in the teacher-restricted evidence (`evidence_published/` for published runs, `evidence_local/` for dry runs) and local SQLite delivery state, and printed in the required publish output. Do not commit real page IDs to code, tests, examples or documentation; use placeholders there.
- Read secrets only from environment variables: `OPENAI_API_KEY` (or the chosen provider's key), `NOTION_API_KEY`, `NOTION_PARENT_PAGE_ID`.
- `.env` is never committed. `.env.example` holds names with placeholder values only.
- If a variable is missing, stop with a clear error naming it.
- Do not print secrets in logs or error messages.

## 8. Rules for changing files
- Do not edit anything in `data/` or `examples/` without asking.
- Do not change `contracts.md` or this file without asking.
- Make small changes, one task at a time, and explain what changed.
- Add or update tests whenever you change validation logic.
- Do not add libraries beyond `requirements.txt` without asking.
- Never delete files.

## 9. Out of scope (do NOT build)
- No agents or agent frameworks, no autonomous loops.
- No MCP.
- No RAG, vector stores or document retrieval.
- No multi-tenant features, login or user accounts.
- No separate dashboards or web UI beyond the teacher-only Notion report layout.
- No extra systems beyond the CSV source and the Notion destination.
- No grading or scoring by the LLM.
- No use of real student data.

## 10. Error and output rules
- Normal results go to stdout. Warnings and errors go to stderr only.
- Format errors as one short line: `Error [CODE]: <what happened>. <next step>.`
- Format retries as: `Warning: <what happened>. Retrying in <N>s (attempt <X> of <MAX>).`
- Never print tracebacks, raw API responses, full headers or secrets. Save sanitized evidence before stopping.
- Keep LLM retry policy unchanged: HTTP 400 fails immediately; quota 429 stops immediately; other 429 and 5xx retry at most 3 attempts; invalid model output is not retried.
- Use these process exit codes: `0` success, `2` invalid input or arguments, `3` all LLM failures, `4` Notion delivery or connectivity failures.
- Use the LLM error codes `LLM_REQUEST_REJECTED`, `LLM_QUOTA_EXHAUSTED`, `LLM_RATE_LIMITED`, `LLM_SERVER_ERROR`, `LLM_AUTH_FAILED`, `LLM_MODEL_NOT_FOUND`, `LLM_REQUEST_FAILED`, `LLM_UNREACHABLE`, `LLM_OUTPUT_INVALID` and `LLM_CONFIGURATION`.
- Use the Notion error codes `NOTION_AUTH_FAILED`, `NOTION_PARENT_NOT_FOUND`, `NOTION_RATE_LIMITED`, `NOTION_REQUEST_FAILED`, `NOTION_DELIVERY_UNCERTAIN`, `NOTION_PUBLISH_PARTIAL`, `NOTION_DUPLICATE_AMBIGUOUS`, `NOTION_VERIFY_FAILED`, `NOTION_CONFIGURATION` and `NOTION_DELIVERY_IN_PROGRESS`.
- Full-class publishing rules:
  - Build one page: class summary, per-student material, clearly separated teacher-only worked solutions, final review note. Keep the title `Quiz Report – QUIZ001`; put the full run ID in the body.
  - Every invocation always generates fresh LLM output for every eligible student, validates it, saves a new evidence folder under `evidence_published/` (request, response and `destination.json`), and creates a new Notion page. Do not reuse older evidence or skip repeated identical inputs. `--evidence` is allowed only for offline dry runs, not `--publish`.
  - Give every invocation a unique run ID containing both input SHA-256 hashes plus a UTC timestamp and random token. Check/claim SQLite delivery state `(parent page ID, run ID)` before LLM work and record `pending_delivery` before the create request. Each successful invocation records its own delivered attempt and prints `Published: <page ID> | blocks: <N> | run: <short id>` to stdout.
  - Send at most 100 total blocks per request, including nested layout children, pause 0.4s between write batches and split rich text over 2000 characters at word boundaries. The teacher dashboard may use Notion tables, columns, callouts and uploaded chart images. Print `Publishing batch X/Y (N blocks)...` to stderr.
  - Verify parent, block count, nested layout content and first/last block content after publishing. On append failure retain the partial page, record the failed batch and never create a second page within that invocation. On timeout/uncertain create, reconcile the current unique run ID against Notion before any retry; never blindly retry page creation.
  - Write `destination.json` for every publish outcome with title, parent page ID, page ID, run ID, status, verification flag, block count and timestamp; mark `verified: false` on partial, uncertain, failed or unverified delivery and include the failed batch when present.
  - Keep `NOTION_API_KEY`, API keys and tokens out of output, logs and git. Tests must mock Notion/LLM and must not sleep or call live services.