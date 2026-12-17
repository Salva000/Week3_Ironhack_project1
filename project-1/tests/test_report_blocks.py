from copy import deepcopy

from src.report_blocks import (MAX_BLOCKS, MAX_TEXT, chunk_blocks, image_block,
                               progress_bar, report_blocks, score_text, split_text)
from src.sample_report import sample_report


def block_texts(block):
    kind = block["type"]
    content = block[kind]
    texts = []
    if isinstance(content.get("rich_text"), list):
        texts.append("".join(part["text"]["content"]
                             for part in content["rich_text"]))
    if isinstance(content.get("caption"), list):
        texts.append("".join(part["text"]["content"]
                             for part in content["caption"]))
    for child in content.get("children", []):
        texts.extend(block_texts(child))
    for cell in content.get("cells", []):
        texts.append("".join(part["text"]["content"] for part in cell))
    return texts


def all_texts(blocks):
    return [text for block in blocks for text in block_texts(block)]


# Render the class summary, exercises and separate teacher solution section.
def test_full_report_blocks_include_all_sections():
    report = sample_report()
    blocks = report_blocks(report, "QUIZ001-test-run")
    texts = all_texts(blocks)
    assert texts[0] == "Run ID: QUIZ001-test-run"
    assert "Pending teacher review" in texts
    assert "Class summary" in texts
    assert "Rejected rows: 0" in texts
    assert any(text.startswith("S001 | 1/4 points") for text in texts)
    assert any("Q02 | missing | linear_equations | medium" in text for text in texts)
    solution_heading = texts.index("Teacher only | Worked solutions")
    assert any("S001 / Q02 / 1." in text for text in texts[solution_heading + 1:])
    assert blocks[1]["type"] == "callout"
    assert any(block["type"] == "column_list" for block in blocks)
    assert any(block["type"] == "table" for block in blocks)


# Long text is split into Notion-safe pieces without losing words.
def test_long_text_is_split_for_notion():
    long_text = " ".join(["word"] * 1200)
    chunks = list(split_text(long_text))
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= MAX_TEXT for chunk in chunks)
    assert " ".join(chunks) == long_text


# A 5000-character string becomes several paragraph-safe chunks.
def test_5000_character_text_is_split_for_notion():
    text = "x" * 5000
    chunks = list(split_text(text))
    assert len(chunks) == 3
    assert all(0 < len(chunk) <= MAX_TEXT for chunk in chunks)
    assert "".join(chunks) == text


# Full-class report content includes traceability and teacher-only grouping.
def test_full_report_content_sections():
    report = sample_report()
    blocks = report_blocks(report, "QUIZ001-test-run", {
        "questions": 3,
        "max_points": 4,
        "students_needing_support": 1,
        "perfect_score_students": [],
        "student_skills": {"S001": {"linear_equations": 50}},
    })
    texts = all_texts(blocks)
    assert any(text.startswith("Students: 1 | Questions: 3 | Max points: 4") for text in texts)
    assert "Students needing support: 1 (S001)" in texts
    assert "Perfect-score students (no LLM call): 0" in texts
    assert any("Skills: Linear Equations: 50%" in text for text in texts)
    assert any("submission: null | student: S001" in text for text in texts)
    assert any("submission: QUIZ001-S001" in text for text in texts)
    assert "S001 | Worked solutions" in texts
    assert any(text.startswith("Review note: Teacher must verify") for text in texts)
    assert texts[-1].startswith("Review note:")
    assert "Linear Equations" in texts and "50%" in texts
    assert any("█" in text and "50%" in text for text in texts)


def test_report_blocks_include_uploaded_chart_images():
    report = sample_report()
    charts = [image_block("upload-123", "Class skill mastery (%)")]
    blocks = report_blocks(report, "QUIZ001-test-run", chart_blocks=charts)
    texts = all_texts(blocks)
    assert "Class charts" in texts
    assert "Class skill mastery (%)" in texts
    assert any(block["type"] == "image" for block in blocks)


def test_topic_refresher_appears_before_practice_questions():
    report = sample_report()
    blocks = report_blocks(report, "QUIZ001-test-run")
    texts = all_texts(blocks)
    item = report["students"][0]["exercises"][0]
    label = item["skill"].replace("_", " ").title()
    topic_text = f"Topic refresher — {label}: {item['topic_explanation']}"
    practice_text = item["practice_questions"][0]["question"]
    assert item["explanation"] in texts
    assert topic_text in texts
    assert practice_text in texts
    assert texts.index(item["explanation"]) < texts.index(topic_text) < texts.index(practice_text)


def test_repeated_skill_omits_duplicate_topic_refresher():
    report = deepcopy(sample_report())
    first, second = report["students"][0]["exercises"]
    second["skill"] = first["skill"]
    second["topic_explanation"] = "Duplicate refresher that must be ignored."
    blocks = report_blocks(report, "QUIZ001-test-run")
    texts = all_texts(blocks)
    assert sum(text.startswith("Topic refresher —") for text in texts) == 1
    assert second["explanation"] in texts


def test_progress_bar_handles_unavailable_and_clamps():
    assert progress_bar(None) == "Unavailable"
    assert progress_bar(0) == "░" * 10 + " 0%"
    assert progress_bar(100) == "█" * 10 + " 100%"
    assert progress_bar(50).startswith("█████")
    assert progress_bar(150) == "█" * 10 + " 100%"


# Blocks are divided into requests of at most 100 items.
def test_blocks_are_chunked_for_notion():
    blocks = [{"index": index} for index in range(250)]
    batches = chunk_blocks(blocks)
    assert [len(batch) for batch in batches] == [MAX_BLOCKS, MAX_BLOCKS, 50]
    assert [item for batch in batches for item in batch] == blocks


# Unavailable grades are displayed without a misleading percentage.
def test_unavailable_score_text():
    assert score_text(None, 30) == "Grade unavailable - teacher review required"
    assert score_text(12, 30) == "12/30 points"
