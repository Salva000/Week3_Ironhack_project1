from src.report_blocks import (MAX_BLOCKS, MAX_TEXT, chunk_blocks, report_blocks,
                               score_text, split_text)
from src.sample_report import sample_report


# Render the class summary, exercises and separate teacher solution section.
def test_full_report_blocks_include_all_sections():
    report = sample_report()
    blocks = report_blocks(report, "QUIZ001-test-run")
    texts = [block[block["type"]]["rich_text"][0]["text"]["content"] for block in blocks]
    assert texts[0] == "Run ID: QUIZ001-test-run"
    assert "Pending teacher review" in texts
    assert "Class summary" in texts
    assert "Rejected rows: 0" in texts
    assert any(text.startswith("S001 | 1/4 points") for text in texts)
    assert any("Q02 | missing | linear_equations | medium" in text for text in texts)
    solution_heading = texts.index("Teacher only | Worked solutions")
    assert any("S001 / Q02 / 1." in text for text in texts[solution_heading + 1:])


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
    texts = [block[block["type"]]["rich_text"][0]["text"]["content"] for block in blocks]
    assert any(text.startswith("Students: 1 | Questions: 3 | Max points: 4") for text in texts)
    assert "Students needing support: 1 (S001)" in texts
    assert "Perfect-score students (no LLM call): 0" in texts
    assert any("Skills: Linear Equations: 50%" in text for text in texts)
    assert any("submission: null | student: S001" in text for text in texts)
    assert any("submission: QUIZ001-S001" in text for text in texts)
    assert "S001 | Worked solutions" in texts
    assert any(text.startswith("Review note: Teacher must verify") for text in texts)
    assert texts[-1].startswith("Review note:")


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
