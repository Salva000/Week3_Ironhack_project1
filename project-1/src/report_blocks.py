"""Render a validated full-class report as Notion blocks."""

MAX_TEXT = 2000
MAX_BLOCKS = 100


# Split long text without exceeding Notion's rich-text limit.
def split_text(text, limit=MAX_TEXT):
    text = str(text).strip()
    while len(text) > limit:
        cut = text.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        chunk = text[:cut].strip()
        if chunk:
            yield chunk
        text = text[cut:].strip()
    if text:
        yield text


# Build one Notion block with a single text object.
def text_block(kind, text):
    return {"object": "block", "type": kind, kind: {
        "rich_text": [{"type": "text", "text": {"content": text}}]}}


# Split a block list into Notion-sized requests.
def chunk_blocks(blocks, size=MAX_BLOCKS):
    return [blocks[index:index + size] for index in range(0, len(blocks), size)]


# Display one score without hiding an unavailable grade.
def score_text(score, maximum):
    if score is None:
        return "Grade unavailable - teacher review required"
    return f"{score}/{maximum} points"


# Format one skill percentage for the teacher report.
def skill_text(value):
    return "Unavailable" if value is None else f"{value:g}%"


# Build the complete teacher report with solutions kept in their own section.
def report_blocks(report, run_id, facts=None):
    facts = facts or {}
    students = report["students"]
    blocks = []

    def add(text, kind="paragraph"):
        for chunk in split_text(text):
            blocks.append(text_block(kind, chunk))

    questions = facts.get("questions", students[0]["questions_total"] if students else 0)
    max_points = facts.get("max_points",
                            max((student["max_score"] for student in students), default=0))
    support_ids = facts.get(
        "students_needing_support_ids",
        [student["student_id"] for student in students if student["exercises"]])
    needs_support = facts.get("students_needing_support", len(support_ids))
    perfect = facts.get(
        "perfect_score_students",
        [student["student_id"] for student in students
         if not student["exercises"] and student["score"] == student["max_score"]])
    student_skills = facts.get("student_skills", {})

    add(f"Run ID: {run_id}")
    add(report["review_status"])
    add("Class summary", "heading_2")
    add(f"Students: {len(students)} | Questions: {questions} | Max points: {max_points}")
    add(f"Rejected rows: {report['rejected_rows_count']}")

    summary = report["class_summary"]
    add("Skill percentages", "heading_3")
    for skill, value in sorted(summary["skill_percentages"].items()):
        label = skill.replace("_", " ").title()
        add(f"{label}: {skill_text(value)}")

    support_line = f"Students needing support: {needs_support}"
    if support_ids:
        support_line += " (" + ", ".join(support_ids) + ")"
    add(support_line)
    perfect_line = f"Perfect-score students (no LLM call): {len(perfect)}"
    if perfect:
        perfect_line += " (" + ", ".join(perfect) + ")"
    add(perfect_line)

    add("Student scores", "heading_3")
    for score in summary["student_scores"]:
        add(f"{score['student_id']}: {score_text(score['score'], score['max_score'])}")

    solutions = {}
    for student in students:
        student_id = student["student_id"]
        add(f"{student_id} | {score_text(student['score'], student['max_score'])}",
            "heading_2")
        add(f"Questions: {student['questions_total']} | Used: {student['answers_used']} | "
            f"Missing: {student['answers_missing']} | Rejected: {student['answers_rejected']}")
        skills = student_skills.get(student_id)
        if skills:
            add("Skills: " + " | ".join(
                f"{skill.replace('_', ' ').title()}: {skill_text(value)}"
                for skill, value in sorted(skills.items())))
        else:
            exercise_skills = sorted({item["skill"] for item in student["exercises"]})
            if exercise_skills:
                add("Skills needing practice: " + ", ".join(
                    skill.replace("_", " ").title() for skill in exercise_skills))
        for notice in student["notices"]:
            add(f"{notice['question_id']}: {notice['reason']}")
        for item in student["exercises"]:
            question_id = item["question_id"]
            submission = item.get("submission_id")
            submission_text = "null" if submission is None else submission
            add(f"{question_id} | {item['answer_type']} | {item['skill']} | "
                f"{item['difficulty']} | submission: {submission_text} | "
                f"student: {student_id}", "heading_3")
            add(item["question_text"])
            add("Student answer: " + (item["selected_option"] or "Skipped"))
            add(item["explanation"])
            for index, practice in enumerate(item["practice_questions"], 1):
                add(f"{index}. {practice['question']}")
                solutions.setdefault(student_id, []).append(
                    (question_id, index, practice["teacher_solution"]))

    add("Teacher only | Worked solutions", "heading_2")
    for student in students:
        student_id = student["student_id"]
        entries = solutions.get(student_id, [])
        if not entries:
            continue
        add(f"{student_id} | Worked solutions", "heading_3")
        for question_id, index, solution in entries:
            add(f"{student_id} / {question_id} / {index}. {solution}")

    add("Review note: Teacher must verify the maths and remove solutions and review "
        "metadata before sharing.")
    return blocks
