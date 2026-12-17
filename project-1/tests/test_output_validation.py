import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src import integration as api
from src.sample_report import EXAMPLES, sample_blocks, sample_report
from src.output_validation import validate_sample_report


# Keep the real reference files unchanged when simulating broken replies.
@pytest.fixture
def sample(tmp_path):
    for name in ("input_valid.json", "llm_response.json", "output_record.json"):
        (tmp_path / name).write_bytes((EXAMPLES / name).read_bytes())
    return tmp_path


# Capture both eligible questions and keep teacher solutions in a separate section.
def test_offline(monkeypatch):
    monkeypatch.setattr(api, "request", Mock(side_effect=AssertionError))
    assert "1/4 points" in api.run_sample()
    report = sample_report()
    missing, wrong = report["students"][0]["exercises"]
    assert missing["selected_option"] is missing["submission_id"] is None
    assert wrong["selected_option"] == "D" and wrong["submission_id"]
    blocks = sample_blocks(report)
    assert blocks[-5]["type"] == "heading_2"
    for item in (missing, wrong):
        for practice in item["practice_questions"]:
            assert practice["teacher_solution"] not in str(blocks[:-5])
            assert practice["teacher_solution"] in str(blocks[-4:])


# Reject malformed or inconsistent generation before attempting any network call.
@pytest.mark.parametrize("case", ["json", "student", "duplicate", "omitted", "skill",
                                   "difficulty", "answer_type", "question_id", "null",
                                   "blank", "pair", "repeat", "extra", "missing_field",
                                   "topic_null", "topic_blank", "topic_missing"])
def test_invalid_reply(sample, monkeypatch, case):
    path = sample / "llm_response.json"
    reply = json.loads(path.read_text(encoding="utf8"))
    item = reply["exercises"][0]
    pair = item["practice_questions"]
    if case == "student":
        reply["student_id"] = "S999"
    elif case == "duplicate":
        reply["exercises"].append(item)
    elif case == "omitted":
        reply["exercises"].pop()
    elif case == "null":
        item["explanation"] = None
    elif case == "topic_null":
        item["topic_explanation"] = None
    elif case == "topic_blank":
        item["topic_explanation"] = " "
    elif case == "topic_missing":
        del item["topic_explanation"]
    elif case == "blank":
        pair[0]["teacher_solution"] = " "
    elif case == "pair":
        pair.pop()
    elif case == "repeat":
        pair[1]["question"] = pair[0]["question"]
    elif case == "extra":
        item["score"] = 4
    elif case == "missing_field":
        del pair[0]["teacher_solution"]
    else:
        item[case] = "unexpected"
    path.write_text("{" if case == "json" else json.dumps(reply), encoding="utf8")
    monkeypatch.setattr(api, "sample_report", lambda: sample_report(sample))
    monkeypatch.setattr(api, "configuration", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        api.run_sample(True)


# Block changes to grades and original response references.
def test_report_integrity():
    report = sample_report()
    report["students"][0]["score"] = 4
    with pytest.raises(ValueError):
        validate_sample_report(report, sample_report())


# Simulate two delivery attempts and verify that only one POST is issued.
def test_publish_twice(monkeypatch):
    parent, child = str(uuid4()), str(uuid4())
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    lookup = Mock(side_effect=[None, child])
    monkeypatch.setattr(api, "find_test_page", lookup)
    blocks = sample_blocks(sample_report())
    actual = [{b["type"]: {"rich_text": [{"plain_text": b[b["type"]]["rich_text"][0]["text"]["content"]}]}}
              for b in blocks]
    page = {"parent": {"page_id": parent}}
    body = {"results": actual, "has_more": False}
    send = Mock(side_effect=[{"id": child}, page, body, page, body])
    monkeypatch.setattr(api, "request", send)
    assert "created" in api.run_sample(True)
    assert "skipped" in api.run_sample(True)
    assert [call.args[1] for call in send.call_args_list] == ["POST", "GET", "GET", "GET", "GET"]
    assert send.call_args_list[0].kwargs["json"]["children"] == blocks
