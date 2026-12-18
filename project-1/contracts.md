# Contracts – Project 1: Quiz Results to Teacher Report

## 0. Systems
- **Source system:** two synthetic CSV files in `data/`: `student_responses.csv` (student answers) and `quiz_questions.csv` (answer key).
- **Destination system:** Notion API, creating one child page per run under the "Teacher Reports" page.
- **LLM:** one direct API call per eligible student for worked explanations, topic refreshers, practice questions and teacher-only worked solutions.

**Division of work:** Python does all grading, scoring, validation and routing. The LLM only writes text.

**Scope of this version:** one quiz only (`QUIZ001`). Other quiz codes are rejected.

---

## 1. Input contract
*What it does: decides which rows are allowed into the system. Anything that breaks a rule is stopped here.*

### 1.0 General rules (apply to both files)
- Files are UTF-8 CSV. A hidden byte-order mark (BOM) at the start of the file is ignored.
- Column names have leading and trailing spaces removed before they are checked.
- Leading and trailing spaces are removed from every value before it is validated.
- A value that is empty or contains only spaces counts as empty.
- Extra columns that are not listed in this contract are ignored.
- Row numbers in error messages count the header as row 1, so the first data row is row 2.
- `Sxxx` means the letter S plus exactly three digits. `Qxx` means the letter Q plus exactly two digits.

### 1.1 File 1: `data/student_responses.csv` (one row per student answer)

| Field | Required | Type | Rules |
|---|---|---|---|
| submission_id | yes | string | Not empty. Format `QUIZ001-Sxxx`. The student part must equal `student_id`. The pair (submission_id, question_id) must be unique. |
| student_id | yes | string | Not empty. Format `Sxxx`. |
| question_id | yes | string | Not empty. Must exist in the valid rows of `quiz_questions.csv`. |
| selected_option | yes | string | Not empty. Lowercase is converted to uppercase. Must then be `A`, `B`, `C` or `D`. |

Optional fields: none.

### 1.2 File 2: `data/quiz_questions.csv` (answer key, one row per question)

| Field | Required | Type | Rules |
|---|---|---|---|
| question_id | yes | string | Not empty. Format `Qxx`. Unique. |
| question_text | yes | string | Not empty. |
| skill | yes | string | One of: `linear_equations`, `systems_of_equations`, `quadratic_equations`, `exponent_rules`, `functions_and_graphs`. |
| difficulty | yes | string | `easy`, `medium` or `hard`. |
| option_a, option_b, option_c, option_d | yes | string | Not empty. |
| correct_option | yes | string | `A`, `B`, `C` or `D`. Uppercase only, no conversion. |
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
| `QUIZ001-S001,S001,Q01,C` (after a row with the same submission_id and question_id) | duplicate pair | Duplicate source record |
| `QUIZ001-S005,S005,Q99,A` | question_id not in answer key | Invalid reference |
| `QUIZ001-S006,S007,Q01,A` | student part of submission_id does not match student_id | Invalid input value or type |

Note: a row can break more than one rule. All independent errors of a row are reported, and the row is rejected once. For example, the first row above breaks the empty-field rule and also the submission/student match rule.

### 1.5 Rejection rules and grading notices

- **File rejection.** Reject a missing, unreadable, empty or header-only file, or a file missing any required column. Stop processing and return a clear error.
- **Row rejection.** Report every independent error, reject the row once and exclude it from grading. Never count a rejected row as a wrong answer. Return each error to the caller for logging with `file`, `row_number`, `field` and `reason`.
- **Answer key first.** Validate `quiz_questions.csv` before `student_responses.csv`. Only valid rows reserve identifiers. If a question has rejected rows and no valid occurrence, reject every response referencing it as an invalid reference and state that the question was rejected.
- **Identical questions.** If rows with the same `question_id` agree on all required fields after trimming, keep the first valid occurrence and report later copies as duplicates. Responses can still reference the retained question.
- **Conflicting questions.** If otherwise valid rows share a `question_id` but differ in any required field, stop grading and flag the conflict for teacher review. Report the question ID, affected row numbers and differing fields. The teacher must resolve the conflict before grading resumes.
- **Duplicate responses.** Keep the first valid occurrence of each (`submission_id`, `question_id`) pair and reject later occurrences as duplicates.
- **Nothing valid left.** If every row in either file is rejected, stop before grading and state the reason in the result.
- **Identifiable student.** Use a valid `Sxxx` from `student_id` or a valid `QUIZ001-Sxxx` submission ID. If both identifiers are valid and agree, apply normal validation. A submission explicitly naming a different quiz is rejected and recorded only in the error list. It cannot affect QUIZ001 grading eligibility.
- **Student ID mismatch.** If only one identifier is valid, treat the row as an unresolved mismatch for that student. If two valid IDs disagree, treat it as unresolved for both. Reject the row, record the identity errors and apply valid-answer precedence independently for each identifiable student. Never assign ownership of the disputed response.
- **Unattributable rows.** If no student or no valid answer-key question can be identified, retain the errors without changing any score.

For each identifiable student, classify each valid answer-key question once after processing all rows.

1. **Used.** A valid answer takes precedence over all rejected rows for the same question. Grade it normally. For this student, keep those rejections only in the error list and issue no notice for that question.
2. **Rejected.** Without a valid answer, exclude the question from the student's maximum score and skill averages if there are attributable rejected responses or an unresolved ID mismatch. List the question and rejection reasons in the student's notices. For a mismatch, notify each identifiable student who lacks a valid answer to that question. Exclude it provisionally and say "Answer could not be attributed. Teacher review required."
3. **Missing.** Otherwise, count the question as skipped. Award zero points, include it in the maximum score and skill averages, and report the missing count without a warning.

For learning support, include valid incorrect answers and ordinary omissions only. Exclude rejected questions, including unresolved mismatches.

Count distinct questions so that `questions_total = answers_used + answers_missing + answers_rejected`. A student with valid answers to all questions receives no warning.

### 1.6 Current validation result

- `validate_inputs()` returns `questions`, `responses`, combined `errors`, `rejected_rows_count`, `can_grade` and `stop_reason` (null when grading may proceed).
- Both loaders return `valid_rows`, `errors`, `file_rejected` and `stop_reason`. Only file-level failures set `file_rejected` to true.
- `questions` also contains `rejected_ids`. Each entry in `responses.student_summaries` contains `student_id`, `questions_total`, `answers_used`, `answers_missing`, `answers_rejected`, `used_question_ids`, `missing_question_ids`, `rejected_question_ids` and `notices`. Ordinary omissions increase the missing count without generating a warning.

---

## 2. LLM contract
*What it does: keeps the LLM in a single, narrow role. It receives only the facts it needs and must return a strict format.*

### 2.1 Task
For each valid incorrect answer or ordinary omission, explain how to solve the original question step by step. For an incorrect answer, explain why the selected option fails. For a skipped question, explain the method without guessing why the student skipped it.

Treat `skill` as the overarching topic, such as linear equations, systems of equations, quadratic equations, exponent rules or functions and graphs. For the first exercise for each distinct `skill` in the student's exercise list, also write a concise topic refresher in `topic_explanation`. The refresher must use very simple language, break down the key concept, include one everyday analogy, cite a plausible textbook/chapter/page reference such as `(see Algebra 1, Chapter 4, pages 45-47)`, give an easy-to-relate real-life example, and end with one unanswered open reflection question. The textbook reference is illustrative because no course textbook is stored; the teacher must verify it. Later exercises with the same `skill` must set `topic_explanation` to the empty string `""` while keeping their own specific explanation and practice questions.

Write exactly two distinct new practice questions targeting the original skill at the same difficulty. In the report, the topic refresher (when present) appears after the specific explanation and before the two practice questions. Provide one worked solution per practice question for teacher review only. Keep practice solutions out of the original explanation, the topic refresher and the question prompts.

### 2.2 Context sent
Python groups all eligible questions into one call per student. Set `answer_type` to `incorrect` with the actual selected option or `missing` with `selected_option: null`. Include the answer-key options so the model can interpret each letter. Never send rejected rows, scores, names or other students' data.

```json
{
  "student_id": "S001",
  "items": [
    {
      "question_id": "Q02",
      "answer_type": "missing",
      "skill": "linear_equations",
      "difficulty": "medium",
      "question_text": "Solve for x: 3(x - 2) = 2x + 5",
      "selected_option": null,
      "options": {
        "A": "x = 1",
        "B": "x = 5",
        "C": "x = 11",
        "D": "x = 7"
      },
      "correct_option": "C"
    }
  ]
}
```

### 2.3 Required output format (JSON only, no extra text)
```json
{
  "student_id": "S001",
  "exercises": [
    {
      "question_id": "Q02",
      "answer_type": "missing",
      "skill": "linear_equations",
      "difficulty": "medium",
      "explanation": "Expand to get 3x - 6 = 2x + 5. Subtract 2x from both sides to get x - 6 = 5, then add 6 to get x = 11.",
      "topic_explanation": "A linear equation is like a balance scale: whatever you do to one side, you must do to the other to keep it equal. To isolate x, undo operations in reverse order using opposite operations, like unwrapping a parcel one layer at a time. Here, expanding 3(x - 2) gives 3x - 6, then collecting x terms and constants gives x = 11 (see Algebra 1, Chapter 2, pages 34-37). Real-life example: If a taxi charges $3 plus $2 per kilometre, the total fare 2k + 3 = 15 is a linear equation you solve to find the distance. Reflection question: Why is it important to keep both sides of an equation balanced?",
      "practice_questions": [
        {
          "question": "Solve for x: 4(x - 2) = 3x + 1.",
          "teacher_solution": "Expand to get 4x - 8 = 3x + 1. Subtract 3x from both sides, then add 8 to get x = 9."
        },
        {
          "question": "Solve for x: 5(x + 1) = 3x + 17.",
          "teacher_solution": "Expand to get 5x + 5 = 3x + 17. Subtract 3x and then 5 from both sides to get 2x = 12. Divide by 2 to get x = 6."
        }
      ]
    }
  ]
}
```

### 2.4 Allowed values
- Match the requested `student_id`. Return exactly one exercise per requested `question_id`, preserving `answer_type`, `skill` and `difficulty`. Keep the input item order so the refresher appears with the first eligible exercise for that topic.
- Each exercise requires a non-empty `explanation` and exactly two `practice_questions`. Each requires non-empty `question` and `teacher_solution` strings. Neither prompt may repeat the original or the other prompt.
- Each exercise requires `topic_explanation`. It must be a non-empty topic refresher on the first exercise for each distinct `skill`, and `""` on every later exercise with the same `skill`. If a later exercise repeats non-empty `topic_explanation` text, Python normalizes that later field to `""` so the refresher still appears only once; null or non-string values remain invalid. The first refresher must use simple language, include an analogy, a plausible textbook/chapter/page reference, a real-life example and an unanswered open reflection question at the end.

### 2.5 The LLM must NOT invent
Python alone determines IDs, answer classification, skill, difficulty, grades and points. The LLM must not change these facts or invent a student's response. The only permitted fabricated reference is the illustrative textbook/chapter/page citation inside `topic_explanation`, which remains subject to teacher review.

### 2.6 When information is missing
If the model cannot provide a required text, return null for that field for rejection under Section 2.7. A skipped question has no selected option by design.

If there are no valid incorrect answers or ordinary omissions, skip the call and return an empty exercise list. Correct and rejected questions receive no exercises. Display "Perfect exam" only when every valid answer-key question has a valid correct response.

### 2.7 Rejected LLM responses
Python rejects malformed JSON, missing fields, invalid types, blank or null required text, missing, duplicate or unexpected exercises, altered metadata, invalid practice pairs and invalid topic refreshers (missing first refresher, null or non-string topic fields) under Section 2.4. A non-empty refresher repeated on a later exercise for the same skill is normalized to `""` rather than rejected. Never send a rejected response to Notion.

---

## 3. Output contract
*What it does: decides what may be sent to Notion. Only fully validated results get through.*

### 3.1 Destination
Notion API, `POST https://api.notion.com/v1/pages`, creating a child page under the page ID in `NOTION_PARENT_PAGE_ID`. Authentication uses `NOTION_API_KEY` from the environment.

### 3.2 Required content of the report page

| Field | Type | Rules |
|---|---|---|
| title | string | `Quiz Report – QUIZ001` |
| class_summary | object | Python computes `skill_percentages` by skill and `student_scores` with each student's `student_id`, `score` and `max_score`. |
| rejected_rows_count | integer | Count each rejected input row once across both files, regardless of error count or students notified. |
| students | list | Include every identifiable student, even those with only rejected responses or no exercises. |
| students[].student_id | string | Format `Sxxx`. |
| students[].questions_total | integer | Number of valid answer-key questions. |
| students[].answers_used | integer | Number of questions with a valid response. |
| students[].answers_missing | integer | Number of ordinary omissions. |
| students[].answers_rejected | integer | Number of distinct questions excluded under Section 1.5. |
| students[].score | integer or null | Points earned from correct valid answers. Return `null` if `max_score` is zero. |
| students[].max_score | integer | Sum of points for used and missing questions. |
| students[].notices | list | Each notice contains `type` (`rejected_answer` or `id_mismatch`), `question_id` and `reason`. Use `[]` when none apply. |
| students[].exercises | list | One Section 2.3 item per valid incorrect or skipped question, including its validated `topic_explanation` (non-empty only on the first exercise for each skill, otherwise `""`). Python adds `submission_id`, `question_text` and `selected_option`. For skipped questions, `submission_id` and `selected_option` are null. Use `[]` if none qualify. |
| review_status | string | Always `Pending teacher review`. |

Show each score alongside its maximum. When the maximum is zero, display "Grade unavailable - teacher review required" without a percentage.

For each skill, divide the number of correct answers by the number of used and missing student-question pairs for that skill and multiply by 100. Exclude rejected questions. If no eligible pairs remain, return `null` and display "Unavailable".

### 3.3 Validation before sending
- Python checks exercise coverage and content against Sections 1.5 and 2.4, including topic refresher coverage; repeated non-empty refreshers on later exercises for the same skill are normalized to `""` and the report displays only the first refresher per skill. Original question text, submission references and selected options must match the source data.
- The Notion page is restricted to teachers. Present the original question, the student's answer or "Skipped", the specific explanation, the topic refresher when present, and the two practice questions together, in that order.
- Show worked practice solutions in a separate teacher-only section keyed by student, original question and practice number. Keep solutions, validation errors, notices and review metadata out of any student-facing copy. Never share the raw report or LLM response with students.
- The teacher must verify the explanations, topic refreshers, mathematical solutions, illustrative source references, skill and difficulty before releasing learning material. Nothing is distributed automatically.
- No duplicate page for the same quiz run.

### 3.4 Valid output example

In this illustration, all three questions assess linear equations. S001 answers Q01 correctly (1 point), skips Q02 (2 points) and has only a rejected response for Q03 (3 points). The score is 1/3 points and the skill result is 1/2 eligible questions correct.

```json
{
  "title": "Quiz Report – QUIZ001",
  "review_status": "Pending teacher review",
  "rejected_rows_count": 1,
  "class_summary": {
    "skill_percentages": {
      "linear_equations": 50
    },
    "student_scores": [
      {
        "student_id": "S001",
        "score": 1,
        "max_score": 3
      }
    ]
  },
  "students": [
    {
      "student_id": "S001",
      "questions_total": 3,
      "answers_used": 1,
      "answers_missing": 1,
      "answers_rejected": 1,
      "score": 1,
      "max_score": 3,
      "notices": [
        {
          "type": "rejected_answer",
          "question_id": "Q03",
          "reason": "Expected A, B, C or D"
        }
      ],
      "exercises": [
        {
          "submission_id": null,
          "question_text": "Solve for x: 3(x - 2) = 2x + 5",
          "selected_option": null,
          "question_id": "Q02",
          "answer_type": "missing",
          "skill": "linear_equations",
          "difficulty": "medium",
          "explanation": "Expand to get 3x - 6 = 2x + 5. Subtract 2x from both sides to get x - 6 = 5, then add 6 to get x = 11.",
          "topic_explanation": "A linear equation is like a balance scale: whatever you do to one side, you must do to the other to keep it equal. To isolate x, undo operations in reverse order using opposite operations, like unwrapping a parcel one layer at a time. Here, expanding 3(x - 2) gives 3x - 6, then collecting x terms and constants gives x = 11 (see Algebra 1, Chapter 2, pages 34-37). Real-life example: If a taxi charges $3 plus $2 per kilometre, the total fare 2k + 3 = 15 is a linear equation you solve to find the distance. Reflection question: Why is it important to keep both sides of an equation balanced?",
          "practice_questions": [
            {
              "question": "Solve for x: 4(x - 2) = 3x + 1.",
              "teacher_solution": "Expand to get 4x - 8 = 3x + 1. Subtract 3x from both sides, then add 8 to get x = 9."
            },
            {
              "question": "Solve for x: 5(x + 1) = 3x + 17.",
              "teacher_solution": "Expand to get 5x + 5 = 3x + 17. Subtract 3x and then 5 from both sides to get 2x = 12. Divide by 2 to get x = 6."
            }
          ]
        }
      ]
    }
  ]
}
```

### 3.5 Rejected output example
Reject an exercise for Q01 if S001 answered it correctly. Also reject an exercise for Q03 if that question was excluded under Section 1.5, a Q02 practice pair missing either worked solution, or a null/non-string `topic_explanation` or a missing first refresher for its skill. A repeated non-empty `topic_explanation` on a later exercise for the same skill is normalized to `""`, not rejected.

### 3.6 Traceability
Python attaches the source `submission_id` for an incorrect answer. For a skipped question, use `submission_id: null` because no response row exists. Trace it through the quiz, `student_id` and answer-key `question_id`.

Keep the request (payload and prompt), the response (raw reply) and the final destination record in teacher-restricted evidence files. Dry runs and `--live-student` save under `evidence_local/`; runs published to Notion save under `evidence_published/full_<timestamp>/`. Each published folder includes `destination.json` with the title, parent page ID, page ID, run ID, delivery status, verification flag, block count and timestamp, plus the failed batch for partial deliveries. Published evidence contains real Notion page IDs and must stay teacher-restricted.

### 3.7 Failure handling
- If input validation returns `can_grade = false`, return the validation errors and `stop_reason`. Do not grade, call the LLM or create a Notion page. The teacher must resolve answer-key conflicts before grading resumes.
- Notion API failure: retry with backoff, then stop with a clear error. Nothing partial is sent.
- Duplicate run: detected and skipped with a message.
- Every publish outcome records a destination record. Partial, uncertain, failed or unverified delivery writes `destination.json` with `verified: false` and the page ID when one exists.
