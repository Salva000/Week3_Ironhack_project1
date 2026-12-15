"""Grade validated quiz data without network calls or file writes."""


# Return no percentage when every possible point was excluded.
def percentage(earned, possible):
    return round(100 * earned / possible, 2) if possible else None


# Grade one student and identify the questions needing learning support.
def grade_student(summary, questions, answers):
    correct, incorrect = [], []
    earned = maximum = 0
    for qid in summary["used_question_ids"]:
        question = questions[qid]
        maximum += question["points"]
        if answers[summary["student_id"], qid] == question["correct_option"]:
            correct.append(qid)
            earned += question["points"]
        else:
            incorrect.append(qid)

    # Skipped questions earn zero. Rejected questions contribute no points either way.
    maximum += sum(questions[q]["points"] for q in summary["missing_question_ids"])
    return dict(summary, score=earned if maximum else None, max_score=maximum,
                percentage=percentage(earned, maximum),
                correct_question_ids=correct, incorrect_question_ids=incorrect,
                perfect_exam=len(correct) == len(questions),
                needs_learning_support=bool(incorrect or summary["missing_question_ids"]))


# Pool eligible question counts across students, regardless of point weights.
def skill_percentages(questions, students):
    possible = {q["skill"]: 0 for q in questions.values()}
    correct = dict.fromkeys(possible, 0)
    for student in students:
        for qid in student["used_question_ids"] + student["missing_question_ids"]:
            possible[questions[qid]["skill"]] += 1
        for qid in student["correct_question_ids"]:
            correct[questions[qid]["skill"]] += 1
    return {skill: percentage(correct[skill], count) for skill, count in possible.items()}


# Stop on validation failure, otherwise return student grades and class results.
def grade_quiz(validation):
    result = {k: validation[k] for k in ("can_grade", "stop_reason", "errors", "rejected_rows_count")}
    if not result["can_grade"]:
        return dict(result, students=[], class_summary=None)

    questions = validation["questions"]["valid_rows"]
    responses = validation["responses"]
    answers = {(r["student_id"], r["question_id"]): r["selected_option"]
               for r in responses["valid_rows"]}
    students = [grade_student(s, questions, answers) for s in responses["student_summaries"]]
    scores = [{key: s[key] for key in ("student_id", "score", "max_score")} for s in students]
    return dict(result, students=students, class_summary=dict(
        student_scores=scores, skill_percentages=skill_percentages(questions, students)))
