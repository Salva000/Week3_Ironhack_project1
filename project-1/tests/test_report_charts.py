from src.report_charts import (HEATMAP_CAPTION, HEATMAP_FILENAME, SCORE_CAPTION,
                               SCORE_FILENAME, SKILL_CAPTION, SKILL_FILENAME,
                               build_charts)
from src.sample_report import sample_report


def test_build_charts_creates_three_png_files(tmp_path):
    report = sample_report()
    facts = {
        "student_skills": {
            "S001": {
                "linear_equations": 50,
                "systems_of_equations": 100,
                "word_problems": None,
            }
        }
    }
    charts = build_charts(report, facts, tmp_path / "charts")
    by_name = {chart["filename"]: chart for chart in charts}
    assert set(by_name) == {SKILL_FILENAME, SCORE_FILENAME, HEATMAP_FILENAME}
    assert by_name[SKILL_FILENAME]["caption"] == SKILL_CAPTION
    assert by_name[SCORE_FILENAME]["caption"] == SCORE_CAPTION
    assert by_name[HEATMAP_FILENAME]["caption"] == HEATMAP_CAPTION
    for chart in charts:
        path = chart["path"]
        assert path.is_file()
        assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert path.stat().st_size > 1000


def test_build_charts_handles_missing_student_skills(tmp_path):
    report = sample_report()
    charts = build_charts(report, {}, tmp_path)
    assert len(charts) == 3
    assert all(chart["path"].is_file() for chart in charts)
