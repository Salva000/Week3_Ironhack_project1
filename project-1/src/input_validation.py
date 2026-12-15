"""Validate quiz inputs without grading or writing reports."""
import csv
import re
from pathlib import Path

QUESTIONS = ("question_id", "question_text", "skill", "difficulty", "option_a",
             "option_b", "option_c", "option_d", "correct_option", "points")
RESPONSES = ("submission_id", "student_id", "question_id", "selected_option")
SKILLS = {"linear_equations", "systems_of_equations", "quadratic_equations",
          "exponent_rules", "functions_and_graphs"}
POINTS = {"easy": "1", "medium": "2", "hard": "3"}
OPTIONS = {"A", "B", "C", "D"}


# Build one error for the caller.
def error(path, number, field, reason):
    return dict(file=Path(path).name, row_number=number, field=field, reason=reason)


# Read and trim records, returning file errors separately.
def read_csv_file(path, fields):
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = [name.strip() for name in next(reader, [])]
            records = list(reader)
    except (OSError, UnicodeError, csv.Error) as exc:
        return [], [error(path, 1, "file", f"Cannot read file: {exc}")]
    if not header and not records:
        return [], [error(path, 1, "file", "Empty file")]
    errors = [error(path, 1, field, "Missing required column")
              for field in fields if field not in header]
    if not records:
        errors.append(error(path, 1, "file", "Header only, no data rows"))
    if errors:
        return [], errors
    rows = []
    for record in records:
        values = dict(zip(header, record))
        rows.append({field: values.get(field, "").strip() for field in fields})
    return rows, []


# Collect missing values before checking formats.
def required_errors(row):
    return [(field, "Missing required field") for field in row if not row[field]]


# Check one question and convert valid point values to integers.
def validate_question_row(row):
    issues = required_errors(row)
    if row["question_id"] and not re.fullmatch(r"Q[0-9]{2}", row["question_id"]):
        issues.append(("question_id", "Expected Q plus two digits"))
    for field, allowed in (("skill", SKILLS), ("difficulty", POINTS),
                           ("correct_option", OPTIONS)):
        if row[field] and row[field] not in allowed:
            issues.append((field, "Expected one of " + ", ".join(sorted(allowed))))
    points = row["points"]
    expected = POINTS.get(row["difficulty"])
    if points and points not in POINTS.values():
        issues.append(("points", "Expected integer 1, 2 or 3"))
    elif points:
        if expected and points != expected:
            issues.append(("points", f"Difficulty requires {expected} points"))
        row["points"] = int(points)
    return issues


# Keep structural rejection separate from a stop caused by invalid data.
def result(rows, errors, rejected, stop_reason):
    return dict(valid_rows=rows, errors=errors, file_rejected=rejected,
                stop_reason=stop_reason)


# Compare otherwise valid duplicates and block conflicting answer keys.
def load_quiz_questions(path):
    rows, errors = read_csv_file(path, QUESTIONS)
    valid, first, rejected = {}, {}, set()
    stop = "Answer key file rejected" if errors else None
    for number, row in enumerate(rows, 2):
        qid = row["question_id"]
        issues = validate_question_row(row)
        if qid in valid:
            differences = [f for f in QUESTIONS if row[f] != valid[qid][f]]
            if differences and not issues:
                stop = "Answer key conflict. Stop grading for teacher review."
                reason = (f"{stop} {qid} rows {first[qid]} and {number} differ in "
                          + ", ".join(differences))
            else:
                reason = f"Duplicate question {qid}, first valid row {first[qid]}"
            issues.append(("question_id", reason))
        if issues:
            rejected.add(qid)
            errors.extend(error(path, number, *issue) for issue in issues)
        else:
            valid[qid] = row
            first[qid] = number
    if rows and not valid:
        stop = "All questions rejected. Stop before grading."
    output = result(valid, errors, not rows, stop)
    output["rejected_ids"] = sorted(rejected.difference(valid))
    return output


# Check both IDs, the answer, the reference and the response pair.
def validate_response_row(row, key, seen):
    issues = required_errors(row)
    submission, student, qid, option = (row[f] for f in RESPONSES)
    if submission and not re.fullmatch(r"QUIZ001-S[0-9]{3}", submission):
        issues.append(("submission_id", "Expected QUIZ001-S plus three digits"))
    if student and not re.fullmatch(r"S[0-9]{3}", student):
        issues.append(("student_id", "Expected S plus three digits"))
    embedded = submission.partition("-")[2]
    if embedded and embedded != student:
        issues.append(("submission_id", f"Student ID mismatch: {embedded} vs {student!r}"))
    row["selected_option"] = option.upper()
    if option and option.upper() not in OPTIONS:
        issues.append(("selected_option", "Expected A, B, C or D"))
    if qid and qid not in key["valid_rows"]:
        why = "was rejected" if qid in key["rejected_ids"] else "is unknown"
        issues.append(("question_id", f"Invalid reference: question {qid} {why}"))
    if (submission, qid) in seen:
        issues.append(("submission_id", f"Duplicate pair {submission}, {qid}"))
    return issues


# Identify possible students without assigning ownership of a conflicting row.
def record_rejection(row, issues, rejected):
    student = row["student_id"]
    submission = row["submission_id"]
    quiz = submission.partition("-")[0]
    if re.fullmatch(r"QUIZ[0-9]+", quiz) and quiz != "QUIZ001":
        return
    explicit = student if re.fullmatch(r"S[0-9]{3}", student) else None
    embedded = submission[-4:] if re.fullmatch(r"QUIZ001-S[0-9]{3}", submission) else None
    candidates = {explicit, embedded} - {None}
    if not candidates:
        return
    if explicit != embedded:
        notice = dict(type="id_mismatch", question_id=row["question_id"],
                      reason="Answer could not be attributed. Teacher review required.")
    else:
        reasons = [f"{field}: {reason}" for field, reason in issues]
        notice = dict(type="rejected_answer", question_id=row["question_id"],
                      reason=". ".join(reasons))
    for candidate in candidates:
        entries = rejected.setdefault(candidate, {}).setdefault(row["question_id"], [])
        if notice not in entries:
            entries.append(notice)


# Classify each valid question once, giving accepted answers priority.
def student_summary(student, questions, used, rejected):
    remaining = questions.keys() - used
    excluded = sorted(remaining.intersection(rejected))
    missing = sorted(remaining.difference(rejected))
    notices = [notice for qid in excluded for notice in rejected[qid]]
    return dict(student_id=student, questions_total=len(questions),
                answers_used=len(used), answers_missing=len(missing),
                answers_rejected=len(excluded), used_question_ids=sorted(used),
                missing_question_ids=missing, rejected_question_ids=excluded,
                notices=notices)


# Include students whose only identifiable answers were rejected.
def build_student_summaries(valid, questions, rejected):
    answered = {}
    for row in valid:
        answered.setdefault(row["student_id"], set()).add(row["question_id"])
    summaries = []
    for student in sorted(answered.keys() | rejected.keys()):
        used = answered.get(student, set())
        issues = rejected.get(student, {})
        if used or questions.keys() & issues.keys():
            summaries.append(student_summary(student, questions, used, issues))
    return summaries


# Keep each valid response once and collect all rejection reasons.
def load_student_responses(path, key):
    if key["stop_reason"]:
        return dict(result([], [], False, key["stop_reason"]), student_summaries=[])
    rows, errors = read_csv_file(path, RESPONSES)
    valid, seen, rejected = [], set(), {}
    for number, row in enumerate(rows, 2):
        issues = validate_response_row(row, key, seen)
        if issues:
            record_rejection(row, issues, rejected)
            errors.extend(error(path, number, *issue) for issue in issues)
        else:
            valid.append(row)
            seen.add((row["submission_id"], row["question_id"]))
    stop = None
    if not rows:
        stop = "Response file rejected"
    elif not valid:
        stop = "All responses rejected. Stop before grading."
    output = result(valid, errors, not rows, stop)
    output["student_summaries"] = build_student_summaries(
        valid, key["valid_rows"], rejected
    )
    return output


# Read the key first and expose a single grading decision.
def validate_inputs(questions_path, responses_path):
    key = load_quiz_questions(questions_path)
    answers = load_student_responses(responses_path, key)
    # Multiple errors on a single data row count as one rejection.
    rejected_count = sum(len({e["row_number"] for e in loader["errors"]
                              if e["row_number"] > 1}) for loader in (key, answers))
    return dict(rejected_rows_count=rejected_count, questions=key, responses=answers, stop_reason=answers["stop_reason"],
                can_grade=answers["stop_reason"] is None,
                errors=key["errors"] + answers["errors"])
