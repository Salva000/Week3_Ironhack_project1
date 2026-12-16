import copy

import pytest

from src.grading import grade_quiz
from src.llm_transform import build_llm_payload
from src.sample_report import EXAMPLES, sample_inputs


# Load the synthetic S001 example through real validation and grading.
def graded_sample():
    validation = sample_inputs(EXAMPLES)
    grade, = grade_quiz(validation)["students"]
    questions = validation["questions"]["valid_rows"]
    answers = {(row["student_id"], row["question_id"]): row["selected_option"]
               for row in validation["responses"]["valid_rows"]}
    return grade, questions, answers


# Collect every key in a nested payload so forbidden data cannot hide.
def nested_keys(value):
    if isinstance(value, dict):
        return set(value) | set().union(*(nested_keys(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(nested_keys(item) for item in value))
    return set()


# S001 receives missing Q02 first, then incorrect Q04, with stripped option text.
def test_s001_payload():
    grade, questions, answers = graded_sample()
    payload = build_llm_payload(grade, questions, answers)
    assert payload == {
        "student_id": "S001",
        "items": [
            {
                "question_id": "Q02",
                "answer_type": "missing",
                "skill": "linear_equations",
                "difficulty": "medium",
                "question_text": "Solve for x: 3(x - 2) = 2x + 5",
                "selected_option": None,
                "options": {"A": "x = 7", "B": "x = 9", "C": "x = 11", "D": "x = 13"},
                "correct_option": "C",
            },
            {
                "question_id": "Q04",
                "answer_type": "incorrect",
                "skill": "systems_of_equations",
                "difficulty": "easy",
                "question_text": "If x + y = 9 and x - y = 3, what is x?",
                "selected_option": "D",
                "options": {"A": "3", "B": "5", "C": "6", "D": "12"},
                "correct_option": "C",
            },
        ],
    }
    assert payload["items"][0]["options"][payload["items"][0]["correct_option"]] == "x = 11"
    assert payload["items"][1]["options"][payload["items"][1]["correct_option"]] == "6"


# Items follow source question order rather than question ID order.
def test_source_question_order():
    grade, questions, answers = graded_sample()
    reordered = {qid: questions[qid] for qid in ("Q04", "Q02", "Q01")}
    payload = build_llm_payload(grade, reordered, answers)
    assert [item["question_id"] for item in payload["items"]] == ["Q04", "Q02"]


# Perfect-score students get no payload, so the caller skips the LLM.
def test_perfect_student_gets_no_payload():
    grade, questions, answers = graded_sample()
    perfect = dict(grade, needs_learning_support=False, incorrect_question_ids=[],
                   missing_question_ids=[])
    assert build_llm_payload(perfect, questions, answers) is None


# Rejected questions, grades and reference fields never enter the payload.
def test_only_allowed_fields():
    grade, questions, answers = graded_sample()
    payload = build_llm_payload(dict(grade, rejected_question_ids=["Q03"]), questions, answers)
    allowed = {"student_id", "items", "question_id", "answer_type", "skill", "difficulty",
               "question_text", "selected_option", "options", "correct_option", "A", "B", "C", "D"}
    forbidden = {"score", "max_score", "percentage", "points", "submission_id", "notices",
                 "rejected_question_ids", "answers_rejected", "class_summary", "perfect_exam"}
    keys = nested_keys(payload)
    assert keys <= allowed
    assert not keys & forbidden
    assert "Q03" not in str(payload)


# Building a payload leaves the graded student and source rows untouched.
def test_inputs_not_mutated():
    grade, questions, answers = graded_sample()
    before = copy.deepcopy((grade, questions, answers))
    build_llm_payload(grade, questions, answers)
    assert (grade, questions, answers) == before
