"""Validate generated exercises against Python grading before building a report."""
import json


# Reject duplicate JSON keys instead of silently accepting the last value.
def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


# Require exactly the expected fields on every generated object.
def fields(value, expected, label):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError(f"Missing or unexpected fields in {label}")


# Compare prompts consistently while preserving original wording for display.
def normalized(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Expected non-empty text")
    return " ".join(text.casefold().split())


# Require a topic refresher on the first exercise and ignore later repeats.
def validate_topic_explanation(item, seen_skills):
    topic = item["topic_explanation"]
    if not isinstance(topic, str):
        raise ValueError("Expected topic explanation text")
    if item["skill"] in seen_skills:
        item["topic_explanation"] = ""
        return
    normalized(topic)
    seen_skills.add(item["skill"])


# Require a worked explanation and two different practice problems with solutions.
def validate_practice(item, original, seen_skills):
    normalized(item["explanation"])
    validate_topic_explanation(item, seen_skills)
    pair = item["practice_questions"]
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("Expected exactly two practice questions")
    prompts = {normalized(original)}
    for practice in pair:
        fields(practice, ("question", "teacher_solution"), "practice question")
        prompts.add(normalized(practice["question"]))
        normalized(practice["teacher_solution"])
    if len(prompts) != 3:
        raise ValueError("Repeated question")


# Match one raw JSON response to the eligible questions for one student.
def validate_llm_response(raw, student, questions):
    if not isinstance(raw, str):
        raise ValueError("Expected JSON text")
    reply = json.loads(raw, object_pairs_hook=unique_fields)
    fields(reply, ("student_id", "exercises"), "response")
    if reply["student_id"] != student["student_id"]:
        raise ValueError("Unexpected student ID")
    expected = dict.fromkeys(student["incorrect_question_ids"], "incorrect")
    expected.update(dict.fromkeys(student["missing_question_ids"], "missing"))
    if not isinstance(reply["exercises"], list):
        raise ValueError("Expected an exercise list")
    seen_skills = set()
    for item in reply["exercises"]:
        fields(item, ("question_id", "answer_type", "skill", "difficulty",
                      "explanation", "topic_explanation", "practice_questions"), "exercise")
        qid = item["question_id"]
        if not isinstance(qid, str) or qid not in expected:
            raise ValueError("Duplicate or unexpected question ID")
        question = questions[qid]
        if item["answer_type"] != expected.pop(qid):
            raise ValueError(f"Incorrect answer classification for {qid}")
        for field in ("skill", "difficulty"):
            if item[field] != question[field]:
                raise ValueError(f"Incorrect {field} for {qid}")
        validate_practice(item, question["question_text"], seen_skills)
    if expected:
        raise ValueError("Missing exercise for " + ", ".join(sorted(expected)))
    return reply["exercises"]


# Attach only trusted scores, original question text and response references.
def build_report(validation, grades, replies):
    if not validation["can_grade"] or not grades["can_grade"]:
        raise ValueError("Grading blocked by input validation")
    questions = validation["questions"]["valid_rows"]
    answers = {(r["student_id"], r["question_id"]): r
               for r in validation["responses"]["valid_rows"]}
    required = {s["student_id"] for s in grades["students"] if s["needs_learning_support"]}
    if set(replies) != required:
        raise ValueError("Response coverage does not match eligible students")
    students = []
    for grade in grades["students"]:
        sid = grade["student_id"]
        student = {k: grade[k] for k in ("student_id", "score", "max_score", "questions_total",
                                         "answers_used", "answers_missing", "answers_rejected", "notices")}
        student["exercises"] = []
        if sid in required:
            for item in validate_llm_response(replies[sid], grade, questions):
                qid = item["question_id"]
                row = answers.get((sid, qid), {})
                student["exercises"].append(dict(item, question_text=questions[qid]["question_text"],
                                                 submission_id=row.get("submission_id"),
                                                 selected_option=row.get("selected_option")))
        students.append(student)
    return dict(title="Quiz Report \u2013 QUIZ001", review_status="Pending teacher review",
                rejected_rows_count=grades["rejected_rows_count"],
                class_summary=grades["class_summary"], students=students)


# Compare the complete demo report with the independently prepared expected output.
def validate_sample_report(report, expected):
    if report != expected:
        raise ValueError("Sample report differs from examples/output_record.json")
