## Systems

**Source system:** synthetic CSV files (quiz_questions.csv, student_responses.csv)
**Destination system:** Notion API (teacher report page)

## Running tests

Open PowerShell in `project-1`. If you haven't created the virtual environment yet, run `python -m venv .venv` first.

Activate the environment and install the dependencies on first setup.

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

With the environment active, run the full test suite.

```powershell
python -m pytest
```

Pytest uses `pytest.ini` to discover tests in `tests/`.

## Success criteria

| # | Criterion | How it is measured | Target |
|---|---|---|---|
| 1 | Grading accuracy | Python scores for all 20 students are compared with a hand-checked answer key for 3 sample students | 100% match |
| 2 | Valid data in | Rows that break an input rule are rejected and logged with a reason | 100% of the invalid example rows rejected |
| 3 | No false "wrong" answers | Rejected rows are excluded from grading | 0 rejected rows counted as wrong |
| 4 | Exercise coverage | Number of exercises in the report vs. number of wrong answers per student | Exactly 1 exercise per wrong answer, for 100% of students |
| 5 | LLM stays in its role | Validation of every LLM response: valid JSON, required fields, known `question_id` and `skill` | 0 invalid LLM responses reach Notion |
| 6 | Perfect-score students | Students with 0 wrong answers | 0 LLM calls for them |
| 7 | Delivery | Run on the full dataset creates a Notion report page | 1 page created with class summary and all students |
| 8 | Duplicate protection | Run the same input twice | 0 additional pages on the second run |
| 9 | Failure handling | Tests for the six required failure cases, each with a clear error message and saved evidence | 6 of 6 cases pass |
| 10 | Traceability | Every exercise in the output carries `submission_id` and `question_id` | 100% of exercises |
| 11 | Secrets | Search the repository for API keys | 0 secrets committed; `.env` ignored |
| 12 | Reproducibility | Run the project from a clean environment using only the README | Works without manual fixes |
| 13 | Demo | Day 5 presentation | 5–7 minutes, happy path + 1 failure case + 1 `agents.md` decision |

## Scope limits

**In scope**
- One real problem: turning quiz results into a teacher-reviewed report of feedback and practice exercises.
- Two systems: synthetic CSV files (source) and the Notion API (destination).
- One LLM transformation (feedback and one exercise per wrong answer), one call per student.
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

## System flow

![System flow (ISO 5807 flowchart)]

Shapes follow ISO 5807: ovals for start/end, rectangles for processing, diamonds for decisions,
parallelograms for input/output. Red dashed lines (B1 to B4) are trust boundaries. Red boxes are
failure paths. Steps 3 to 8 run once per student.

### Steps

| # | Step | What happens | If it fails |
|---|---|---|---|
| 1 | Read CSV files | Python loads `student_responses.csv` and `quiz_questions.csv`. | Missing file: stop with a clear error. |
| 2 | Row valid? | Each row is checked: required fields, valid option (A to D), known `question_id`, no duplicate row. | Row is rejected and logged (file, row, field, reason). It is not counted as wrong. |
| 3 | Grade answers | Python compares answers with the key and scores each skill. The LLM never sees or changes scores. | Not applicable: deterministic code. |
| 4 | Wrong answers? | Students with no wrong answers skip the LLM. | Full marks: no LLM call. |
| 5 | Build payload | Python builds a minimal payload: `student_id` and the wrong answers. No names. | Not applicable. |
| 6 | Call LLM | One call per student for feedback and one exercise per wrong answer. | See step 7. |
| 7 | API call OK? | Checks that the provider answered. | Retry once, then stop and log the error. |
| 8 | Reply valid? | Checks valid JSON, required fields, known `question_id` and skill. | The reply is rejected and logged. Nothing is sent. |
| 9 | Build report | Python assembles the class summary and per-student exercises. Every exercise keeps its `submission_id` and `question_id`. | Not applicable. |
| 10 | Duplicate run? | Checks whether this report was already sent. | Skip and log. No second page is created. |
| 11 | Write to Notion | The validated report is sent to the Notion parent page. | See step 12. |
| 12 | Notion OK? | Checks the response. | Retry once, then stop and log the error. |

### Trust boundaries

| ID | Crossing | Why it matters | Control |
|---|---|---|---|
| B1 | CSV to Python | Input files can be incomplete or malformed. | Step 2 validation |
| B2 | Python to LLM | Data leaves your system. | Minimal payload, synthetic data (step 5) |
| B3 | LLM to Python | The reply is untrusted. | Step 8 validation |
| B4 | Python to Notion | Output goes to an external system. | Only validated data, duplicate check (step 10) |

Every reject and error goes to the evidence log. API keys are read from `.env` and are never in code.

```mermaid
flowchart TD
    START([START]) --> S1[/"1. Read student_responses.csv + quiz_questions.csv"/]
    S1 --> B1{{"B1: CSV to Python<br/>Risk: input files can be incomplete or malformed<br/>Control: step 2 validation"}}

    subgraph TRUSTED["Trusted zone: your Python application"]
        S2{"2. Row valid?"}
        S3["3. Grade answers, score by skill"]
        S4{"4. Student has wrong answers?"}
        S5["5. Build minimal payload, no names"]
        S8{"8. Reply valid? JSON, fields, IDs"}
        S9["9. Build report: class summary + exercises"]
        S10{"10. Duplicate run?"}
    end

    B1 --> S2
    S2 -- Yes --> S3
    S2 -- No --> R2["Reject row, log file, row, field, reason"]
    S3 --> S4
    S4 -- Yes --> S5
    S4 -- "No: full marks, no LLM call" --> S9

    S5 --> B2{{"B2: Python to LLM<br/>Risk: data leaves your system<br/>Control: minimal payload, synthetic data (step 5)"}}

    subgraph EXT1["External: LLM provider"]
        S6["6. Call LLM: feedback + exercise"]
    end

    B2 --> S6
    S6 --> S7{"7. API call OK?"}
    S7 -- No --> R7["Retry once, then stop, log error"]
    S7 -- Yes --> B3{{"B3: LLM to Python<br/>Risk: the reply is untrusted<br/>Control: step 8 validation"}}
    B3 --> S8
    S8 -- No --> R8["Reject reply, log, nothing is sent"]
    S8 -- Yes --> S9
    S9 --> S10
    S10 -- Yes --> R10["Skip: already sent, log and stop"]
    S10 -- No --> B4{{"B4: Python to Notion<br/>Risk: output goes to an external system<br/>Control: only validated data, duplicate check (step 10)"}}
    B4 --> S11[/"11. Write report to Notion"/]
    S11 --> S12{"12. Notion OK?"}
    S12 -- No --> R12["Retry once, then stop, log error"]
    S12 -- Yes --> END([END])

    R2 --> LOG[("Evidence log")]
    R7 --> LOG
    R8 --> LOG
    R10 --> LOG
    R12 --> LOG

    classDef reject fill:#fdecea,stroke:#c0392b,color:#111;
    classDef external fill:#fff5f4,stroke:#c0392b,color:#111;
    classDef boundary fill:#fff,stroke:#c0392b,stroke-width:2px,stroke-dasharray:5 3,color:#c0392b;
    class R2,R7,R8,R10,R12,LOG reject;
    class S6 external;
    class B1,B2,B3,B4 boundary;
```

### Trust boundaries

| ID | Crossing | Why it matters | Control |
|---|---|---|---|
| B1 | CSV to Python | Input files can be incomplete or malformed. | Step 2 validation |
| B2 | Python to LLM | Data leaves your system. | Minimal payload, synthetic data (step 5) |
| B3 | LLM to Python | The reply is untrusted. | Step 8 validation |
| B4 | Python to Notion | Output goes to an external system. | Only validated data, duplicate check (step 10) |
