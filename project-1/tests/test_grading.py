import csv
import json
from pathlib import Path

import pytest

from src.grading import grade_quiz
from src.input_validation import validate_inputs

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
INPUT = json.loads((EXAMPLES / "input_valid.json").read_text(encoding="utf8"))
Q1, Q2, Q4 = INPUT["quiz_questions"]
RIGHT, WRONG = INPUT["student_responses"]
OTHER = dict(RIGHT, student_id="S002", submission_id="QUIZ001-S002")
INVALID = dict(RIGHT, selected_option="E")


# Pass temporary CSVs through the real validator before grading.
def grade(tmp_path, questions, responses):
    paths = []
    for name, rows in (("quiz_questions", questions), ("student_responses", responses)):
        path = tmp_path / (name + ".csv")
        with path.open("w", newline="", encoding="utf8") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        paths.append(path)
    return grade_quiz(validate_inputs(*paths))


# Compare against the independently prepared teacher report.
def test_example_report(tmp_path):
    expected = json.loads((EXAMPLES / "output_record.json").read_text(encoding="utf8"))
    result = grade(tmp_path, INPUT["quiz_questions"], INPUT["student_responses"])
    assert result["class_summary"] == expected["class_summary"]
    student, = result["students"]
    for field, value in expected["students"][0].items():
        if field != "exercises":
            assert student[field] == value
    assert student["percentage"] == 25
    assert student["correct_question_ids"] == ["Q01"]
    assert student["incorrect_question_ids"] == ["Q04"]
    assert student["missing_question_ids"] == ["Q02"]


# Missing and incorrect questions both require support, with separate classifications.
@pytest.mark.parametrize("extra,wrong,missing", [
    ([], [], ["Q02"]), ([dict(RIGHT, question_id="Q02")], ["Q02"], [])])
def test_learning_support(tmp_path, extra, wrong, missing):
    result = grade(tmp_path, [Q1, Q2], [RIGHT] + extra)
    student, = result["students"]
    assert student["score"] == 1 and student["max_score"] == 3
    assert student["percentage"] == 33.33
    assert student["needs_learning_support"] and not student["perfect_exam"]
    assert student["incorrect_question_ids"] == wrong
    assert student["missing_question_ids"] == missing
    assert result["class_summary"]["skill_percentages"]["linear_equations"] == 50


# A genuine perfect score needs no exercises, even after an invalid attempt.
def test_perfect_exam(tmp_path):
    result = grade(tmp_path, [Q1, Q2], [INVALID, RIGHT, dict(RIGHT, question_id="Q02", selected_option="C")])
    student, = result["students"]
    assert student["score"] == student["max_score"] == 3
    assert student["perfect_exam"] and not student["needs_learning_support"]
    assert result["rejected_rows_count"] == 1


# A smaller denominator can yield 100 percent without a perfect exam.
def test_rejected_only_question(tmp_path):
    result = grade(tmp_path, [Q1, Q2], [RIGHT, dict(INVALID, question_id="Q02")])
    student, = result["students"]
    assert student["score"] == student["max_score"] == 1
    assert student["percentage"] == 100 and not student["perfect_exam"]
    assert not student["needs_learning_support"] and student["notices"]
    assert result["class_summary"]["skill_percentages"]["linear_equations"] == 100


# A mismatch excludes the question only for the student without a valid answer.
def test_unavailable_grade(tmp_path):
    result = grade(tmp_path, [Q1], [dict(RIGHT, student_id="S002"), OTHER])
    first, second = result["students"]
    assert first["score"] is None and first["percentage"] is None
    assert first["max_score"] == 0 and not first["needs_learning_support"]
    assert second["score"] == 1 and not second["notices"]
    assert result["class_summary"]["skill_percentages"]["linear_equations"] == 100


# A skill with no eligible pairs has no percentage, while a wrong answer earns zero.
def test_unavailable_skill(tmp_path):
    result = grade(tmp_path, [Q1, Q4], [INVALID, WRONG])
    assert result["class_summary"]["skill_percentages"] == dict(
        linear_equations=None, systems_of_equations=0)
    assert result["students"][0]["score"] == 0


# Pool three eligible pairs instead of averaging two student percentages.
def test_pooled_skills(tmp_path):
    result = grade(tmp_path, [Q1, Q2], [RIGHT, OTHER, dict(INVALID, question_id="Q02")])
    assert result["class_summary"]["skill_percentages"]["linear_equations"] == 66.67


# No partial grades may escape a blocked run.
@pytest.mark.parametrize("questions,rows", [
    ([Q1], [INVALID]), ([Q1, dict(Q1, correct_option="C")], [RIGHT])])
def test_stop(tmp_path, questions, rows):
    result = grade(tmp_path, questions, rows)
    assert not result["can_grade"] and result["stop_reason"] and result["errors"]
    assert result["students"] == [] and result["class_summary"] is None
