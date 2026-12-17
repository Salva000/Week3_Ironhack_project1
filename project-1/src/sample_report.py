"""Offline demonstration using the three-question synthetic example."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .grading import grade_quiz
    from .input_validation import validate_inputs
    from .output_validation import build_report, validate_sample_report
else:
    from grading import grade_quiz
    from input_validation import validate_inputs
    from output_validation import build_report, validate_sample_report

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


# Convert the fixture into temporary CSVs to exercise the actual input loaders.
def sample_inputs(folder):
    source = json.loads((folder / "input_valid.json").read_text(encoding="utf-8"))
    with TemporaryDirectory() as directory:
        paths = []
        for name in ("quiz_questions", "student_responses"):
            rows = source[name]
            if not rows:
                raise ValueError(f"Empty sample {name}")
            path = Path(directory) / (name + ".csv")
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows)
            paths.append(path)
        return validate_inputs(*paths)


# Build the demo from source records and a static response, never from the expected report.
def sample_report(folder=EXAMPLES):
    validation = sample_inputs(folder)
    if not validation["can_grade"]:
        raise ValueError(validation["stop_reason"])
    grades = grade_quiz(validation)
    eligible = [s["student_id"] for s in grades["students"] if s["needs_learning_support"]]
    if len(eligible) != 1:
        raise ValueError("The sample expects one student needing support")
    raw = (folder / "llm_response.json").read_text(encoding="utf-8")
    report = build_report(validation, grades, {eligible[0]: raw})
    expected = json.loads((folder / "output_record.json").read_text(encoding="utf-8"))
    validate_sample_report(report, expected)
    return report


# Render the teacher page with solutions separate from student material.
def sample_blocks(report):
    blocks = []

    # Keep every text block within the supported single-request sample size.
    def add(text, kind="paragraph"):
        if not text.strip() or len(text) > 2000:
            raise ValueError("Invalid sample block length")
        blocks.append({"object": "block", "type": kind, kind: {
            "rich_text": [{"type": "text", "text": {"content": text}}]}})

    add("Synthetic demo | " + report["review_status"])
    add("Class summary", "heading_2")
    for skill, value in report["class_summary"]["skill_percentages"].items():
        add(f"{skill.replace('_', ' ').title()}: {value:g}%")
    add(f"Rejected rows: {report['rejected_rows_count']}")
    solutions = []
    for s in report["students"]:
        sid = s["student_id"]
        add(f"{sid} | {s['score']}/{s['max_score']} points", "heading_2")
        add(f"Questions: {s['questions_total']} | Used: {s['answers_used']} | "
            f"Missing: {s['answers_missing']} | Rejected: {s['answers_rejected']}")
        for notice in s["notices"]:
            add(f"{notice['question_id']}: {notice['reason']}")
        seen_topic_skills = set()
        for item in s["exercises"]:
            qid = item["question_id"]
            add(f"{qid} | {item['answer_type']} | {item['difficulty']}", "heading_3")
            add(item["question_text"])
            add("Student answer: " + (item["selected_option"] or "Skipped"))
            add(item["explanation"])
            skill = item["skill"]
            if skill not in seen_topic_skills:
                seen_topic_skills.add(skill)
                topic = item.get("topic_explanation", "")
                if isinstance(topic, str) and topic.strip():
                    label = skill.replace("_", " ").title()
                    add(f"Topic refresher — {label}: {topic.strip()}")
            for i, practice in enumerate(item["practice_questions"], 1):
                add(f"{i}. {practice['question']}")
                solutions.append(f"{sid} / {qid} / {i}. {practice['teacher_solution']}")
    add("Teacher only | Worked solutions", "heading_2")
    for text in solutions:
        add(text)
    if len(blocks) > 100:
        raise ValueError("Sample exceeds one request")
    return blocks
