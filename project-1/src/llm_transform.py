"""Build the narrow LLM request from graded quiz data."""
import re


# Pack only one student's eligible questions in source answer-key order.
def build_llm_payload(student, questions, answers):
    if not student["needs_learning_support"]:
        return None
    eligible = dict.fromkeys(student["incorrect_question_ids"], "incorrect")
    eligible.update(dict.fromkeys(student["missing_question_ids"], "missing"))
    order = {qid: index for index, qid in enumerate(questions)}
    fields = ("option_a", "option_b", "option_c", "option_d")
    items = []
    for qid in sorted(eligible, key=lambda item: order[item]):
        question = questions[qid]
        answer_type = eligible[qid]
        items.append({
            "question_id": qid,
            "answer_type": answer_type,
            "skill": question["skill"],
            "difficulty": question["difficulty"],
            "question_text": question["question_text"],
            "selected_option": answers[student["student_id"], qid] if answer_type == "incorrect" else None,
            "options": {letter: re.sub(r"^[A-D]\)\s*", "", question[field])
                        for letter, field in zip("ABCD", fields)},
            "correct_option": question["correct_option"],
        })
    return {"student_id": student["student_id"], "items": items}
