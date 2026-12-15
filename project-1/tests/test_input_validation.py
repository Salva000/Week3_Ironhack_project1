import csv

import pytest

from src.input_validation import validate_inputs

Q = dict(question_id="Q01", question_text="Solve for x: 2x + 6 = 14",
         skill="linear_equations", difficulty="easy", option_a="A) x = 3",
         option_b="B) x = 4", option_c="C) x = 5", option_d="D) x = 8",
         correct_option="B", points="1")
R = dict(submission_id="QUIZ001-S001", student_id="S001",
         question_id="Q01", selected_option="B")
Q2 = dict(Q, question_id="Q02")
R2 = dict(R, question_id="Q02")
BAD = dict(R, student_id="S002")
OTHER = dict(R, student_id="S002", submission_id="QUIZ001-S002")
INVALID = dict(R, selected_option="E")


# Check that one usable ID triggers review without claiming ownership.
def check_unresolved(tmp_path, row, student_id):
    data = run(tmp_path, responses=[row, OTHER])
    student = summaries(data)[student_id]
    assert data["responses"]["valid_rows"] == [OTHER]
    assert data["rejected_rows_count"] == 1
    assert student["rejected_question_ids"] == ["Q01"]
    assert student["notices"] == [dict(
        type="id_mismatch", question_id="Q01",
        reason="Answer could not be attributed. Teacher review required.")]


# Use the submission ID when the student field is blank.
def test_missing_student_id_identifiable(tmp_path):
    check_unresolved(tmp_path, dict(R, submission_id="QUIZ001-S003", student_id=""), "S003")


# Use the student field when the submission ID is blank.
def test_missing_submission_id_identifiable(tmp_path):
    check_unresolved(tmp_path, dict(R, submission_id=""), "S001")


# A malformed student ID cannot establish a second identity.
def test_malformed_student_id_identifiable(tmp_path):
    check_unresolved(tmp_path, dict(R, student_id="S1"), "S001")


# Two malformed IDs produce errors without creating a student.
def test_neither_id_identifiable(tmp_path):
    row = dict(R, submission_id="QUIZ001-S01", student_id="S1")
    data = run(tmp_path, responses=[row, OTHER])
    assert data["errors"] and set(summaries(data)) == {"S002"}


# Another quiz cannot turn a skipped question into an exclusion.
def test_other_quiz_does_not_affect_grading(tmp_path):
    foreign = dict(R, submission_id="QUIZ002-S001")
    data = run(tmp_path, [Q, Q2], [foreign, R2])
    assert data["errors"] and data["rejected_rows_count"] == 1
    assert summaries(data) == summaries(run(tmp_path, [Q, Q2], [R2]))


# A valid answer resolves the warning while retaining the original error.
def test_single_id_mismatch_valid_answer_precedence(tmp_path):
    data = run(tmp_path, responses=[dict(R, student_id=""), R])
    student = summaries(data)["S001"]
    assert data["errors"] and student["used_question_ids"] == ["Q01"]
    assert not student["notices"] and student["answers_rejected"] == 0


# Look up summaries without relying on student order.
def summaries(data):
    return {s["student_id"]: s for s in data["responses"]["student_summaries"]}


# Write temporary CSV records with padded headers and values.
def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([f" {f} " for f in rows[0]] + ["extra"])
        for row in rows:
            writer.writerow([f" {v} " for v in row.values()] + ["ignored"])


# Run both loaders on temporary files.
def run(tmp_path, questions=(Q,), responses=(R,)):
    key = tmp_path / "quiz_questions.csv"
    answers = tmp_path / "student_responses.csv"
    write_csv(key, questions)
    write_csv(answers, responses)
    return validate_inputs(key, answers)


# Verify normalized records and all allowed skill and point combinations.
@pytest.mark.parametrize("skill", ["linear_equations", "systems_of_equations",
                                   "quadratic_equations", "exponent_rules", "functions_and_graphs"])
@pytest.mark.parametrize("level,value", [("easy", 1), ("medium", 2), ("hard", 3)])
def test_valid(tmp_path, skill, level, value):
    question = dict(Q, skill=skill, difficulty=level, points=str(value))
    data = run(tmp_path, [question])
    assert data["can_grade"] and not data["errors"]
    assert data["questions"]["valid_rows"] == {"Q01": dict(question, points=value)}
    assert data["responses"]["valid_rows"] == [R]


# Check every required field, including an empty student ID.
@pytest.mark.parametrize("source,field", [(i, f) for i, row in enumerate((Q, R)) for f in row])
def test_required(tmp_path, source, field):
    rows = [[Q], [R]]
    rows[source] = [dict(rows[source][0], **{field: ""})]
    data = run(tmp_path, *rows)
    assert any(e["field"] == field and "Missing required field" in e["reason"]
               for e in data["errors"])
    assert not data["can_grade"] and "All" in data["stop_reason"]


# Exercise formats, membership checks, matching and references.
@pytest.mark.parametrize("field,value,reason", [
    ("submission_id", "QUIZ002-S001", "QUIZ001"),
    ("submission_id", "QUIZ001-S01", "three digits"),
    ("student_id", "S0001", "three digits"),
    ("student_id", "S002", "mismatch"),
    ("question_id", "Q99", "unknown"),
    ("selected_option", "E", "Expected")])
def test_bad_response(tmp_path, field, value, reason):
    data = run(tmp_path, responses=[dict(R, **{field: value})])
    assert not data["can_grade"]
    assert any(reason in e["reason"] for e in data["errors"])


# Verify independent errors, row numbering and one rejection.
def test_multiple_errors(tmp_path):
    data = run(tmp_path, responses=[dict(R, student_id="", selected_option="E"), R])
    assert data["responses"]["valid_rows"] == [R]
    errors = data["errors"]
    assert data["rejected_rows_count"] == 1
    assert {e["field"] for e in errors} == {"student_id", "submission_id", "selected_option"}
    for e in errors:
        assert set(e) == {"file", "field", "reason", "row_number"}
        assert e["row_number"] == 2 and e["file"] == "student_responses.csv"


# Normalize before accepting the first valid pair.
def test_duplicate_pair(tmp_path):
    data = run(tmp_path, responses=[dict(R, selected_option="E"),
                                    dict(R, selected_option=" b "), dict(R, selected_option="C")])
    assert data["responses"]["valid_rows"] == [R]
    assert "Duplicate" in data["errors"][-1]["reason"]
    assert data["errors"][-1]["row_number"] == 4
    student = summaries(data)["S001"]
    assert student["used_question_ids"] == ["Q01"]
    assert student["answers_rejected"] == 0 and not student["notices"]


# Check every constrained answer-key field.
@pytest.mark.parametrize("field,value", [
    ("question_id", "Q1"), ("question_id", "Q001"), ("skill", "math"),
    ("difficulty", "Easy"), ("correct_option", "b"), ("correct_option", "E"),
    ("points", "1.5"), ("points", "4"), ("points", "2")])
def test_bad_question(tmp_path, field, value):
    data = run(tmp_path, [dict(Q, **{field: value})])
    assert not data["can_grade"] and data["errors"][0]["field"] == field


# Distinguish a rejected question from an unknown question.
def test_rejected_reference(tmp_path):
    data = run(tmp_path, [dict(Q, points="3"), Q2], [R, R2])
    assert data["responses"]["valid_rows"] == [R2]
    assert "Q01 was rejected" in data["responses"]["errors"][0]["reason"]
    student = summaries(data)["S001"]
    assert student["questions_total"] == student["answers_used"] == 1
    assert student["used_question_ids"] == ["Q02"]
    assert student["answers_missing"] == student["answers_rejected"] == 0


# Invalid and identical copies do not invalidate a valid question.
def test_question_duplicates(tmp_path):
    data = run(tmp_path, [dict(Q, points="3"), Q, Q])
    assert data["can_grade"] and data["responses"]["valid_rows"] == [R]
    assert [e["row_number"] for e in data["errors"]] == [2, 4]
    assert "Duplicate" in data["errors"][1]["reason"]


# Block grading for every kind of otherwise valid conflict.
@pytest.mark.parametrize("changes", [
    {"question_text": "Other"}, {"skill": "exponent_rules"},
    {"difficulty": "hard", "points": "3"}, {"correct_option": "C"},
    *[{f"option_{letter}": "Other"} for letter in "abcd"]])
def test_conflict(tmp_path, changes):
    data = run(tmp_path, [Q, dict(Q, **changes)], [BAD])
    assert not data["can_grade"] and not data["responses"]["errors"]
    reason = data["errors"][0]["reason"]
    assert all(word in reason for word in ["teacher review", "Q01", "2 and 3", *changes])


# Reject broken files at either stage and stop before grading.
@pytest.mark.parametrize("source", ["questions", "responses"])
@pytest.mark.parametrize("content,reason", [
    (None, "Cannot read"), (b"\xff", "Cannot read"), (b"", "Empty"),
    (b"header", "Header only"), (b"question_id\nQ01", "Missing required column")])
def test_file_errors(tmp_path, source, content, reason):
    paths = [tmp_path / "questions.csv", tmp_path / "responses.csv"]
    target = paths[0] if source == "questions" else paths[1]
    if source == "responses":
        write_csv(paths[0], [Q])
    if content == b"header":
        content = ",".join(Q if source == "questions" else R).encode()
    if content is not None:
        target.write_bytes(content)
    data = validate_inputs(*paths)
    assert data[source]["file_rejected"] and not data["can_grade"]
    assert any(reason in e["reason"] for e in data[source]["errors"])
    if source == "questions":
        assert not data["responses"]["errors"]
        assert data["responses"]["student_summaries"] == []
        assert data["can_grade"] is False
        assert "notices" not in data["responses"]


# Only relevant mismatches warn, and later valid answers resolve them.
def test_notices(tmp_path):
    other = dict(R2, student_id="S002", submission_id="QUIZ001-S002")
    data = run(tmp_path, [Q, Q2], [BAD, R2, other])
    students = summaries(data)
    assert set(students) == {"S001", "S002"}
    for student in students.values():
        notice, = student["notices"]
        assert notice["type"] == "id_mismatch" and notice["question_id"] == "Q01"
    ordinary = summaries(run(tmp_path, [Q, Q2], [BAD, R]))["S001"]
    assert ordinary["missing_question_ids"] == ["Q02"] and not ordinary["notices"]
    complete = run(tmp_path, [Q, Q2], [BAD, R, R2])
    assert not summaries(complete)["S001"]["notices"] and complete["errors"]
    for student in summaries(data).values():
        assert student["rejected_question_ids"] == ["Q01"]
        assert student["used_question_ids"] == ["Q02"]
        assert student["answers_missing"] == 0


# An ordinary omission has no rejection warning.
def test_missing_answer(tmp_path):
    student = summaries(run(tmp_path, [Q, Q2]))["S001"]
    assert student["missing_question_ids"] == ["Q02"]
    assert student["answers_missing"] == 1
    assert student["answers_rejected"] == 0 and not student["notices"]


# An invalid choice excludes that question from grading.
def test_rejected_answer(tmp_path):
    student = summaries(run(tmp_path, [Q, Q2], [INVALID, R2]))["S001"]
    assert student["rejected_question_ids"] == ["Q01"]
    assert student["answers_rejected"] == 1 and student["answers_missing"] == 0


# A submitted blank is distinct from an absent response.
def test_empty_selected_option(tmp_path):
    data = run(tmp_path, [Q, Q2], [dict(R, selected_option=""), R2])
    student = summaries(data)["S001"]
    assert student["rejected_question_ids"] == ["Q01"]
    assert not student["missing_question_ids"]


# Preserve the affected question and the validation reason.
def test_rejection_reason_in_notice(tmp_path):
    data = run(tmp_path, [Q, Q2], [INVALID, R2])
    notice, = summaries(data)["S001"]["notices"]
    assert notice["type"] == "rejected_answer" and notice["question_id"] == "Q01"
    assert data["errors"][0]["reason"] in notice["reason"]


# Count distinct excluded questions separately from rejected rows.
def test_multiple_rejections_same_question(tmp_path):
    data = run(tmp_path, [Q, Q2], [INVALID, INVALID, R2])
    assert data["rejected_rows_count"] == 2
    assert summaries(data)["S001"]["answers_rejected"] == 1


# Both IDs need teacher review when neither has a valid Q01.
def test_mismatch_both_students(tmp_path):
    data = run(tmp_path, [Q, Q2], [BAD, R2, dict(OTHER, question_id="Q02")])
    students = summaries(data)
    assert set(students) == {"S001", "S002"}
    assert data["rejected_rows_count"] == 1
    for student in students.values():
        assert student["notices"] == [dict(
            type="id_mismatch", question_id="Q01",
            reason="Answer could not be attributed. Teacher review required.")]


# Resolve a mismatch independently for each student.
def test_mismatch_one_valid_answer(tmp_path):
    students = summaries(run(tmp_path, responses=[BAD, R]))
    assert not students["S001"]["notices"]
    assert students["S001"]["answers_used"] == 1
    assert students["S002"]["rejected_question_ids"] == ["Q01"]
    assert students["S002"]["notices"][0]["type"] == "id_mismatch"


# Keep the mismatch error even when both students have valid answers.
def test_mismatch_both_valid_answers(tmp_path):
    data = run(tmp_path, responses=[R, BAD, OTHER])
    assert any("mismatch" in e["reason"] for e in data["errors"])
    students = summaries(data)
    assert set(students) == {"S001", "S002"}
    for student in students.values():
        assert student["answers_used"] == 1 and not student["notices"]


# A row without either ID cannot change a student's omission.
def test_unattributable_rejection(tmp_path):
    unknown = dict(R2, submission_id="", student_id="")
    data = run(tmp_path, [Q, Q2], [R, unknown])
    assert data["rejected_rows_count"] == 1
    assert summaries(data) == summaries(run(tmp_path, [Q, Q2], [R]))


# Unknown questions cannot replace or exclude expected questions.
def test_unknown_question_preserves_counts(tmp_path):
    data = run(tmp_path, [Q, Q2], [R, dict(R, question_id="Q99")])
    student = summaries(data)["S001"]
    assert data["errors"] and student["questions_total"] == 2
    assert student["missing_question_ids"] == ["Q02"]
    assert student["answers_rejected"] == 0 and not student["notices"]


# Keep identifiable students with no accepted responses.
def test_student_only_rejected_answers(tmp_path):
    data = run(tmp_path, responses=[INVALID, OTHER])
    assert data["can_grade"]
    student = summaries(data)["S001"]
    assert student["answers_used"] == student["answers_missing"] == 0
    assert student["answers_rejected"] == student["questions_total"] == 1
    assert student["notices"]


# Each question belongs to exactly one category.
def test_answer_count_invariant(tmp_path):
    data = run(tmp_path, [Q, Q2, dict(Q, question_id="Q03")], [INVALID, R2])
    student = summaries(data)["S001"]
    ids = []
    for category in ("used", "missing", "rejected"):
        questions = student[f"{category}_question_ids"]
        assert student[f"answers_{category}"] == len(questions) == 1
        ids.extend(questions)
    assert sorted(ids) == ["Q01", "Q02", "Q03"]
    assert len(ids) == student["questions_total"]


# Identical row numbers in different files count separately.
def test_rejected_rows_across_files(tmp_path):
    data = run(tmp_path, [dict(Q, points="3"), Q2], [INVALID, R2])
    assert data["can_grade"] and data["rejected_rows_count"] == 2
    assert len(data["errors"]) > 2


# Summaries and notices must omit the retired status field.
def test_no_student_status(tmp_path):
    data = run(tmp_path, [Q, Q2], [BAD, R2])
    assert "notices" not in data["responses"]
    assert data["responses"]["student_summaries"]
    for student in data["responses"]["student_summaries"]:
        assert "status" not in student


# Accepted answers override rejections regardless of input order.
def test_complete_student_no_notices(tmp_path):
    data = run(tmp_path, [Q, Q2], [INVALID, R, R2, dict(R2, selected_option="E")])
    student = summaries(data)["S001"]
    assert student["answers_used"] == student["questions_total"] == 2
    assert not student["notices"]
    assert data["rejected_rows_count"] == 2
