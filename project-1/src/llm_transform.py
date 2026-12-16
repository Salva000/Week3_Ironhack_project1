"""Build the narrow LLM request from graded quiz data."""
import json
import re
from pathlib import Path
from string import Template

if __package__:
    from .input_validation import POINTS, SKILLS
else:
    from input_validation import POINTS, SKILLS

ROOT = Path(__file__).resolve().parents[1]
PROMPT = Path(__file__).resolve().parent / "prompts" / "llm_prompt.md"
EXAMPLE = ROOT / "examples" / "prompt_example.json"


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


# Read the prompt text from its own file.
def load_prompt_template():
    return PROMPT.read_text(encoding="utf-8")


# Insert one payload, allowed values and the worked example into the template.
def build_prompt(payload):
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    values = {
        "payload": json.dumps(payload, indent=2, ensure_ascii=False),
        "allowed_skills": ", ".join(f"`{skill}`" for skill in sorted(SKILLS)),
        "allowed_difficulties": ", ".join(f"`{level}`" for level in POINTS),
        "example_input": json.dumps(example["input"], indent=2, ensure_ascii=False),
        "example_output": json.dumps(example["output"], indent=2, ensure_ascii=False),
    }
    return Template(load_prompt_template()).substitute(values)
