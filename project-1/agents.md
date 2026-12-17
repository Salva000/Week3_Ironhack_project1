# agents.md – Project 1: Quiz Results to Teacher Report

## 1. Project purpose
Teachers lack a quick way to see which skills each student is missing after a quiz. This integration reads synthetic maths quiz results from CSV files, grades them in Python, asks an LLM to write an explanation and two distinct practice questions, with teacher-only worked solutions, for each incorrect or skipped answer, validates everything, and creates a teacher-review report page in Notion.

You are helping implement this one integration. Read `contracts.md` before writing any code.

## 2. Active scope
- Source: `data/quiz_questions.csv` (answer key) and `data/student_responses.csv` (answers).
- Destination: Notion API, one child page per run under the page in `NOTION_PARENT_PAGE_ID`.
- One LLM call per student, only if the student has at least one incorrect or skipped answer.
- Python does ALL grading, scoring, validation, routing and duplicate checks.
- The LLM ONLY writes feedback text and exercise text.

## 3. System contracts (summary; full rules in `contracts.md`)
- **Input:** each row needs `submission_id`, `student_id`, `question_id`, `selected_option` (A–D). Invalid rows are rejected, logged with a reason, and never counted as wrong answers. Missing columns or an empty file reject the whole file.
- **LLM:** receives only `student_id` and that student's eligible incorrect and skipped questions. Returns JSON only: `student_id` and a list of `exercises` (`question_id`, `answer_type`, `skill`, `difficulty`, `explanation`, `practice_questions`). Each exercise has exactly two distinct `practice_questions`, each with `question` and a `teacher_solution` for teachers only. The LLM must not invent or change identifiers, grades, points, skills or difficulties.
- **Output:** only validated results go to Notion. Every exercise must match one of the student's eligible incorrect or skipped questions. Python attaches `submission_id` and `question_id` to each validated report exercise.
- If `contracts.md` and this file disagree, stop and ask. Do not choose silently.

## 4. Repository map
- `data/` – synthetic CSV input files. Read-only.
- `src/input_validation.py` – loads and validates both CSV files.
- `src/llm_transform.py` – builds the LLM request and calls the LLM.
- `src/output_validation.py` – validates the LLM response and the Notion payload.
- `src/integration.py` – runs the full flow and the Notion client.
- `examples/` – valid and invalid inputs, one LLM response, one output record.
- `tests/` – automated tests.
- `contracts.md`, `README.md`, `.env.example`, `requirements.txt`.

## 5. Commands to run and test
Run from the project-1 folder:
- Install: `pip install -r requirements.txt`
- Run: `python src/integration.py`
- Test: `python -m pytest tests/`
(Adjust these if the actual commands change, and update this file.)

## 6. Definition of done
- The happy path runs end to end.
- The LLM performs one defined transformation per student.
- Output passes validation before it is sent to Notion.
- At least these failure cases are handled with clear error messages and tests: missing required field, invalid value or type, LLM response that is not valid JSON, LLM response with a missing field, Notion API failure, duplicate record.
- Evidence is saved for successful and failed runs.
- README and setup instructions are complete and reproducible from a clean environment.

## 7. Rules for secrets
- Never write API keys, tokens or page IDs in code, tests, logs, examples or documentation.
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
- No dashboards or web UI.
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