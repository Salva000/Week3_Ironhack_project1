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


# Build one simple Notion text block.
def text_block(kind, text, color=None):
    content = {"rich_text": [{"type": "text", "text": {"content": text}}]}
    if color:
        content["color"] = color
    return {"object": "block", "type": kind, kind: content}


# Build rich text parts, preserving word-safe limits for long cell text.
def rich_text_parts(text, bold=False, code=False, color=None):
    parts = []
    for chunk in split_text(text):
        part = {"type": "text", "text": {"content": chunk}}
        if bold or code or color:
            part["annotations"] = {
                "bold": bold, "italic": False, "strikethrough": False,
                "underline": False, "code": code, "color": color or "default"}
        parts.append(part)
    return parts


# Build a colored callout block used for KPI cards and status messages.
def callout_block(text, color="default", bold_prefix=None):
    rich = []
    if bold_prefix:
        rich.extend(rich_text_parts(bold_prefix, bold=True))
    rich.extend(rich_text_parts(text))
    return {"object": "block", "type": "callout",
            "callout": {"rich_text": rich, "color": color}}


# Build one table row; header rows get bold text.
def table_row(cells, bold=False):
    return {"object": "block", "type": "table_row", "table_row": {
        "cells": [rich_text_parts(cell, bold=bold) for cell in cells]}}


# Build a Notion table with a header row and uniformly sized rows.
def table_block(headers, rows):
    width = len(headers)
    children = [table_row(headers, bold=True)]
    for row in rows:
        values = list(row)
        if len(values) != width:
            raise ValueError("Table row does not match the header width.")
        children.append(table_row(values))
    return {"object": "block", "type": "table", "table": {
        "table_width": width, "has_column_header": True, "has_row_header": False,
        "children": children}}


# Build a multi-column dashboard row from lists of child blocks.
def column_list_block(columns):
    if len(columns) < 2 or any(not children for children in columns):
        raise ValueError("A Notion column list needs at least two non-empty columns.")
    return {"object": "block", "type": "column_list", "column_list": {
        "children": [{"object": "block", "type": "column",
                      "column": {"children": list(children)}}
                     for children in columns]}}


# Build an uploaded image block for a chart.
def image_block(file_upload_id, caption):
    return {"object": "block", "type": "image", "image": {
        "type": "file_upload", "file_upload": {"id": file_upload_id},
        "caption": rich_text_parts(caption)}}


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


# Draw a small text progress bar that works everywhere in Notion.
def progress_bar(value):
    if value is None:
        return "Unavailable"
    value = max(0, min(100, float(value)))
    filled = round(value / 10)
    return f"{'█' * filled}{'░' * (10 - filled)} {value:g}%"


# Compute the numeric class average percentage when scores are available.
def class_average_text(report):
    percentages = []
    for item in report.get("class_summary", {}).get("student_scores", []):
        score, maximum = item.get("score"), item.get("max_score")
        if isinstance(score, (int, float)) and isinstance(maximum, (int, float)) and maximum:
            percentages.append(100 * score / maximum)
    return "Unavailable" if not percentages else f"{sum(percentages) / len(percentages):.1f}%"


# Build the complete teacher report with solutions kept in their own section.
def report_blocks(report, run_id, facts=None, chart_blocks=None):
    facts = facts or {}
    chart_blocks = list(chart_blocks or [])
    students = report["students"]
    blocks = []

    def add(text, kind="paragraph", color=None):
        for chunk in split_text(text):
            blocks.append(text_block(kind, chunk, color=color))

    def add_callout(text, color="default"):
        for chunk in split_text(text):
            blocks.append(callout_block(chunk, color=color))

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
    add_callout(report["review_status"], "gray_background")
    add("Class summary", "heading_2")

    kpi_columns = [
        [callout_block(f"Students: {len(students)} | Questions: {questions} | "
                       f"Max points: {max_points}", "blue_background")],
        [callout_block(f"Class average: {class_average_text(report)} | "
                       f"Perfect scores: {len(perfect)}", "green_background")],
        [callout_block(f"Needs support: {needs_support} | "
                       f"Rejected rows: {report['rejected_rows_count']}",
                       "yellow_background")],
    ]
    blocks.append(column_list_block(kpi_columns))

    if chart_blocks:
        add("Class charts", "heading_3")
        blocks.extend(chart_blocks)

    summary = report["class_summary"]
    add("Skill percentages", "heading_3")
    skill_rows = [
        [skill.replace("_", " ").title(), skill_text(value)]
        for skill, value in sorted(summary["skill_percentages"].items())
    ]
    blocks.append(table_block(["Skill", "Class mastery"], skill_rows))

    support_line = f"Students needing support: {needs_support}"
    if support_ids:
        support_line += " (" + ", ".join(support_ids) + ")"
    blocks.append(callout_block(support_line, "yellow_background"))
    perfect_line = f"Perfect-score students (no LLM call): {len(perfect)}"
    if perfect:
        perfect_line += " (" + ", ".join(perfect) + ")"
    blocks.append(callout_block(perfect_line, "green_background"))
    add(f"Rejected rows: {report['rejected_rows_count']}")

    add("Student scores", "heading_3")
    score_rows = []
    for score in summary["student_scores"]:
        sid = score["student_id"]
        value = score.get("score")
        maximum = score.get("max_score")
        percent = (f"{100 * value / maximum:g}%" if isinstance(value, (int, float))
                   and isinstance(maximum, (int, float)) and maximum else "Unavailable")
        if sid in support_ids:
            status = "Needs support"
        elif sid in perfect:
            status = "Perfect"
        else:
            status = "No support needed"
        score_rows.append([sid, score_text(value, maximum), percent, status])
    blocks.append(table_block(["Student", "Score", "Percent", "Status"], score_rows))

    solutions = {}
    for student in students:
        student_id = student["student_id"]
        add(f"{student_id} | {score_text(student['score'], student['max_score'])}",
            "heading_2")
        skills = student_skills.get(student_id)
        if skills:
            skills_line = "Skills: " + " | ".join(
                f"{skill.replace('_', ' ').title()}: {skill_text(value)}"
                for skill, value in sorted(skills.items()))
        else:
            exercise_skills = sorted({item["skill"] for item in student["exercises"]})
            skills_line = ("Skills needing practice: " + ", ".join(
                skill.replace("_", " ").title() for skill in exercise_skills)
                if exercise_skills else "")
        summary_lines = [
            f"Questions: {student['questions_total']} | Used: {student['answers_used']} | "
            f"Missing: {student['answers_missing']} | Rejected: {student['answers_rejected']}",
        ]
        if skills_line:
            summary_lines.append(skills_line)
        student_color = "yellow_background" if student_id in support_ids else "green_background"
        blocks.append(callout_block(" | ".join(summary_lines), student_color))
        if skills:
            blocks.append(table_block(
                ["Skill", "Mastery", "Progress"],
                [[skill.replace("_", " ").title(), skill_text(value), progress_bar(value)]
                 for skill, value in sorted(skills.items())]))
        for notice in student["notices"]:
            add(f"{notice['question_id']}: {notice['reason']}", "bulleted_list_item")
        seen_topic_skills = set()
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
            skill = item["skill"]
            if skill not in seen_topic_skills:
                seen_topic_skills.add(skill)
                topic = item.get("topic_explanation", "")
                if isinstance(topic, str) and topic.strip():
                    label = skill.replace("_", " ").title()
                    add_callout(f"Topic refresher — {label}: {topic.strip()}",
                                "blue_background")
            for index, practice in enumerate(item["practice_questions"], 1):
                add(practice["question"], "numbered_list_item")
                solutions.setdefault(student_id, []).append(
                    (question_id, index, practice["teacher_solution"]))

    add("Teacher only | Worked solutions", "heading_2")
    blocks.append(callout_block(
        "Teacher only. Remove worked solutions and review metadata before sharing.",
        "red_background"))
    for student in students:
        student_id = student["student_id"]
        entries = solutions.get(student_id, [])
        if not entries:
            continue
        add(f"{student_id} | Worked solutions", "heading_3")
        for question_id, index, solution in entries:
            add(f"{student_id} / {question_id} / {index}. {solution}")

    add("Review note: Teacher must verify the maths, generated topic explanations and "
        "source references, and remove solutions and review metadata before sharing.")
    return blocks
