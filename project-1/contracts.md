# Contracts – Project 1: Quiz Results to Teacher Report

## 0. Systems
- **Source system:** two synthetic CSV files in `data/`: `student_responses.csv` (student answers) and `quiz_questions.csv` (answer key).
- **Destination system:** Notion API, creating one child page per run under the "Teacher Reports" page.
- **LLM:** one direct API call per student, used only to write feedback and practice exercises.

**Division of work:** Python does all grading, scoring, validation and routing. The LLM only writes text.

---

## 1. Input contract
*What it does: decides which rows are allowed into the system. Anything that breaks a rule is stopped here.*

### 1.1 File 1: `data/student_responses.csv` (one row per student answer)

| Field | Required | Type | Rules |
|---|---|---|---|
| submission_id | yes | string | Format `QUIZ001-Sxxx`. The pair (submission_id, question_id) must be unique. |
| student_id | yes | string | Not empty. Format `Sxxx`. |
| question_id | yes | string | Not empty. Must exist in `quiz_questions.csv`. |
| selected_option | yes | string | Must be `A`, `B`, `C` or `D`. Spaces are trimmed and lowercase is converted to uppercase. |

Optional fields: none.

### 1.2 File 2: `data/quiz_questions.csv` (answer key, one row per question)

| Field | Required | Type | Rules |
|---|---|---|---|
| question_id | yes | string | Unique. Format `Qxx`. |
| question_text | yes | string | Not empty. |
| skill | yes | string | One of: `linear_equations`, `systems_of_equations`, `quadratic_equations`, `exponent_rules`, `functions_and_graphs`. |
| difficulty | yes | string | `easy`, `medium` or `hard`. |
| option_a, option_b, option_c, option_d | yes | string | Not empty. |
| correct_option | yes | string | `A`, `B`, `C` or `D`. |
| points | yes | integer | `1`, `2` or `3`. Must match difficulty: easy = 1, medium = 2, hard = 3. |

Optional fields: none.

### 1.3 Valid examples
File 1:
`QUIZ001-S001,S001,Q01,B`

File 2:
`Q01,Solve for x: 2x + 6 = 14,linear_equations,easy,A) x = 3,B) x = 4,C) x = 5,D) x = 8,B,1`

### 1.4 Invalid examples (`examples/input_invalid.csv`)

| Row | Rule it breaks | Brief failure case |
|---|---|---|
| `QUIZ001-S003,,Q04,B` | student_id is empty | Missing required input field |
| `QUIZ001-S004,S004,Q05,E` | selected_option is not A to D | Invalid input value or type |
| `QUIZ001-S001,S001,Q01,C` (after a row with the same submission_id and question_id) | duplicate | Duplicate source record |
| `QUIZ001-S005,S005,Q99,A` | question_id not in answer key | Invalid reference |

### 1.5 Rejection rules
- **Row-level:** an invalid row is rejected, logged with a reason, and excluded from grading. A rejected row is never counted as a wrong answer, because the answer is unknown.
- **File-level:** the whole file is rejected if it is empty or a required column is missing.
- Every rejection produces a clear error message: file, row number, field and reason.

---

## 2. LLM contract
*What it does: keeps the LLM in a single, narrow role. It receives only the facts it needs and must return a strict format.*

### 2.1 Task
For each wrong answer of one student, write short feedback and one practice exercise for the same skill and difficulty.

### 2.2 Context sent (one call per student, only if the student has at least one wrong answer)
```json
{
  "student_id": "S001",
  "wrong_answers": [
    {
      "question_id": "Q02",
      "skill": "linear_equations",
      "difficulty": "medium",
      "question_text": "Solve for x: 3(x - 2) = 2x + 5",
      "selected_option": "B",
      "correct_option": "C"
    }
  ]
}
```
Python never sends scores, other students' data or names.

### 2.3 Required output format (JSON only, no extra text)
```json
{
  "student_id": "S001",
  "exercises": [
    {
      "question_id": "Q02",
      "skill": "linear_equations",
      "feedback": "string, max 2 sentences",
      "exercise_text": "string"
    }
  ]
}
```

### 2.4 Allowed values
- `student_id` must equal the one sent.
- Each `question_id` must be one of the wrong answers sent.
- `skill` must equal the skill sent for that `question_id`.
- There must be exactly one exercise per wrong answer.

### 2.5 The LLM must NOT invent
Scores, points, student IDs, question IDs, skills, or which answers were right or wrong.

### 2.6 When information is missing
If it cannot produce an exercise, it returns `"exercise_text": null` for that item. It must not guess. A student with no wrong answers gets no LLM call, and Python returns an empty exercise list but prints "Perfect exam". 

### 2.7 Rejected LLM responses
Not valid JSON, a missing required field, an unknown `question_id`, or a duplicate `question_id`. Each is rejected and never sent to Notion.

---

## 3. Output contract
*What it does: decides what may be sent to Notion. Only fully validated results get through.*

### 3.1 Destination
Notion API, `POST https://api.notion.com/v1/pages`, creating a child page under the page ID in `NOTION_PARENT_PAGE_ID`. Authentication uses `NOTION_API_KEY` from the environment.

### 3.2 Required content of the report page

| Field | Type | Rules |
|---|---|---|
| title | string | `Quiz Report – QUIZ001` |
| class_summary | table | Computed by Python: average percentage correct per skill, and the score of each student out of 30. |
| students | list | One section per student with at least one exercise. |
| students[].student_id | string | Format `Sxxx`. |
| students[].exercises[] | list | Each with `question_id`, `skill`, `feedback`, `exercise_text`. |
| review_status | string | Always `Pending teacher review`. |

### 3.3 Validation before sending
- Every exercise's `question_id` is one of that student's wrong answers.
- `exercise_text` and `feedback` are not empty or null.
- `skill` matches the answer key.
- No duplicate page for the same quiz run.

### 3.4 Valid output example (`examples/output_record.json`)
```json
{
  "title": "Quiz Report – QUIZ001",
  "review_status": "Pending teacher review",
  "students": [
    {
      "student_id": "S001",
      "exercises": [
        {
          "submission_id": "QUIZ001-S001",
          "question_id": "Q02",
          "skill": "linear_equations",
          "feedback": "Remember to apply the 3 to both terms inside the brackets.",
          "exercise_text": "Solve for x: 4(x - 1) = 3x + 6"
        }
      ]
    }
  ]
}
```

### 3.5 Rejected output example
An exercise for `Q01` for student S001 who answered Q01 correctly. It is rejected because Q01 is not one of S001's wrong answers.

### 3.6 Traceability
Every exercise carries its `submission_id` and `question_id`, so a teacher can trace it back to the source row. Python also saves the request, the response and the Notion page ID in the evidence files.

### 3.7 Failure handling
- Notion API failure: retry with backoff, then stop with a clear error. Nothing partial is sent.
- Duplicate run: detected and skipped with a message.