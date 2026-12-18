import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
import requests

from src import integration as api


# Keep upload tests fast while chart rendering itself is covered separately.
@pytest.fixture(autouse=True)
def fake_charts(monkeypatch):
    def build(report, facts, folder):
        folder = api.Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        charts = []
        for name in ("skill.png", "scores.png", "heatmap.png"):
            path = folder / name
            path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            charts.append({"path": path, "filename": name, "caption": name})
        return charts

    monkeypatch.setattr(api, "build_charts", build)


# Build a valid raw reply for every item in one generated payload.
def valid_reply(payload):
    exercises = []
    seen_skills = set()
    for item in payload["items"]:
        question_id = item["question_id"]
        skill = item["skill"]
        topic_explanation = "" if skill in seen_skills else (
            f"Topic refresher for {skill} (see Algebra 1, Chapter 4, pages 45-47). "
            "Real-life example: A daily budget. Reflection question: What changes first?")
        seen_skills.add(skill)
        exercises.append({
            "question_id": question_id,
            "answer_type": item["answer_type"],
            "skill": skill,
            "difficulty": item["difficulty"],
            "explanation": f"Explanation for {question_id}.",
            "topic_explanation": topic_explanation,
            "practice_questions": [
                {"question": f"Practice one for {question_id}.",
                 "teacher_solution": "Worked solution one."},
                {"question": f"Practice two for {question_id}.",
                 "teacher_solution": "Worked solution two."},
            ],
        })
    return json.dumps({"student_id": payload["student_id"], "exercises": exercises})


# Return deterministic replies while recording which students were called.
def fake_llm(calls):
    def call(payload, post=None, pause=None, diagnostics=None, activity=None):
        calls.append(payload["student_id"])
        if diagnostics is not None:
            diagnostics.update(model="gpt-test", retries=0,
                               usage={"input_tokens": 10, "output_tokens": 20,
                                      "total_tokens": 30})
        return valid_reply(payload)

    return call


# In-memory Notion API used to test batching, verification and delivery state.
class FakeNotion:
    def __init__(self):
        self.pages = {}
        self.uploads = {}
        self.children = {}
        self.block_ids = {}
        self.calls = []
        self.fail_append = False
        self.fail_upload = False
        self.archive_failed = False

    @staticmethod
    def actual_rich(parts):
        rich_text = []
        for part in parts:
            content = part["text"]["content"]
            rich_text.append({"type": "text", "plain_text": content, "text": part["text"]})
        return rich_text

    def block_id(self, block):
        key = id(block)
        if key not in self.block_ids:
            self.block_ids[key] = str(uuid4())
        return self.block_ids[key]

    def response_block(self, block):
        kind = block["type"]
        content = block.get(kind, {})
        block_id = self.block_id(block)
        children = content.get("children", []) if isinstance(content, dict) else []
        if children:
            self.children[block_id] = children
        result = {"object": "block", "id": block_id, "type": kind,
                  "has_children": bool(children)}
        if kind == "divider":
            result[kind] = {}
        elif kind == "image":
            result[kind] = {
                "type": "file", "file": {"url": "fake://image"},
                "caption": self.actual_rich(content.get("caption", []))}
        elif kind == "table":
            result[kind] = {
                "table_width": content["table_width"],
                "has_column_header": content.get("has_column_header", False),
                "has_row_header": content.get("has_row_header", False)}
        elif kind == "column_list":
            result[kind] = {}
        elif kind == "column":
            result[kind] = {}
        elif kind == "table_row":
            result[kind] = {
                "cells": [self.actual_rich(cell) for cell in content.get("cells", [])]}
        else:
            result[kind] = {"rich_text": self.actual_rich(content.get("rich_text", []))}
            if isinstance(content, dict) and "color" in content:
                result[kind]["color"] = content["color"]
        return result

    def request(self, headers, method, route, **kwargs):
        self.calls.append((method, route, kwargs))
        params = kwargs.get("params") or {}
        if method == "GET" and route.startswith("blocks/") and route.endswith("/children"):
            identifier = route.split("/")[1]
            if identifier in self.pages:
                blocks = self.pages[identifier]["blocks"]
            elif identifier in self.children:
                blocks = self.children[identifier]
            else:
                results = [
                    {"type": "child_page", "id": page_id,
                     "child_page": {"title": page["title"]}}
                    for page_id, page in self.pages.items()
                    if page["parent"] == identifier
                ]
                return {"results": results, "has_more": False}
            start = int(params.get("start_cursor", 0))
            size = params.get("page_size", 100)
            batch = blocks[start:start + size]
            more = start + len(batch) < len(blocks)
            return {
                "results": [self.response_block(block) for block in batch],
                "has_more": more,
                "next_cursor": str(start + len(batch)) if more else None,
            }
        if method == "POST" and route == "file_uploads":
            if self.fail_upload:
                raise api.NotionError("Notion returned HTTP 503.")
            upload_id = str(uuid4())
            self.uploads[upload_id] = {"status": "pending"}
            return {"object": "file_upload", "id": upload_id, "status": "pending"}
        if method == "POST" and route.startswith("file_uploads/") and route.endswith("/send"):
            if self.fail_upload:
                raise api.NotionError("Notion returned HTTP 503.")
            upload_id = route.split("/")[1]
            self.uploads[upload_id]["status"] = "uploaded"
            return {"object": "file_upload", "id": upload_id, "status": "uploaded"}
        if method == "POST" and route == "pages":
            data = kwargs["json"]
            page_id = str(uuid4())
            title = data["properties"]["title"]["title"][0]["text"]["content"]
            self.pages[page_id] = {
                "parent": data["parent"]["page_id"],
                "title": title,
                "blocks": list(data.get("children", [])),
                "archived": False,
            }
            return {"id": page_id}
        if method == "PATCH" and route.startswith("blocks/") and route.endswith("/children"):
            if self.fail_append:
                self.fail_append = False
                raise api.NotionError("Notion returned HTTP 503. Delivery uncertain.")
            page_id = route.split("/")[1]
            self.pages[page_id]["blocks"].extend(kwargs["json"]["children"])
            return {"results": []}
        if method == "GET" and route.startswith("pages/"):
            page_id = route.split("/")[1]
            return {"id": page_id, "parent": {"page_id": self.pages[page_id]["parent"]}}
        if method == "PATCH" and route.startswith("pages/"):
            page_id = route.split("/")[1]
            if self.archive_failed:
                raise api.NotionError("Archive failed.")
            self.pages[page_id]["archived"] = kwargs["json"].get("archived", False)
            return {"id": page_id}
        raise AssertionError(f"Unexpected Notion request: {method} {route}")


# Dry-run generates every student's exercises and never contacts Notion.
def test_full_class_dry_run(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    notion = Mock(side_effect=AssertionError("Notion was called"))
    monkeypatch.setattr(api.requests, "request", notion)
    report, run_dir, metadata = api.run_full_class(folder=tmp_path)
    assert len(calls) == 20
    assert len(report["students"]) == 20
    assert sum(len(student["exercises"]) for student in report["students"]) == 107
    assert metadata["status"] == "validated"
    assert metadata["calls"] == 20 and metadata["eligible_students"] == 20
    assert metadata["model"] == "gpt-test"
    assert metadata["usage"] == {"input_tokens": 200, "output_tokens": 400,
                                 "total_tokens": 600}
    assert metadata["blocks"] > 100
    assert notion.call_count == 0
    assert metadata["run_id"].startswith("QUIZ001-")
    assert (run_dir / "report.json").is_file()
    assert (run_dir / "blocks.json").is_file()
    assert (run_dir / "run.json").is_file()
    assert (run_dir / "S001" / "raw_reply.txt").is_file()
    stored = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert stored["status"] == "validated"
    summary = api.full_summary(report, run_dir, metadata)
    assert "Full class validated: 20 students, 107 exercises." in summary
    assert "No Notion page created." in summary


# A reported LLM failure stops the run before report building or Notion.
def test_full_class_spinner_reports_each_student(monkeypatch, tmp_path, capsys):
    calls = []
    spinners = []

    class RecordingSpinner:
        def __init__(self, label):
            self.label = label
            self.starts = 0
            self.pauses = 0
            self.resumes = 0
            self.finals = []
            spinners.append(self)

        def start(self):
            self.starts += 1
            return self

        def pause(self):
            self.pauses += 1

        def resume(self):
            self.resumes += 1

        def stop(self, final=None):
            self.finals.append(final)

    monkeypatch.setattr(api, "Spinner", RecordingSpinner)
    monkeypatch.setattr(api, "progress_enabled", lambda stream=None: True)
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    api.run_full_class(folder=tmp_path)
    assert len(spinners) == 20
    for index, spinner in enumerate(spinners, 1):
        assert spinner.label.startswith(f"[{index:>2}/20] S")
        assert spinner.label.endswith(" | LLM generating feedback")
        assert spinner.starts == 1
        assert len(spinner.finals) == 1
        assert spinner.finals[0].startswith(f"[{index:>2}/20] S")
        assert " | validated (" in spinner.finals[0]
        assert spinner.finals[0].endswith("s)")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "LLM generation complete: 20/20 validated. Preparing report...\n")


def test_full_class_llm_failure_stops_before_notion(monkeypatch, tmp_path, capsys):
    def failed(payload, post=None, pause=None, diagnostics=None, activity=None):
        if diagnostics is not None:
            diagnostics.update(model="gpt-test", retries=0, usage=None)
        api.fail("LLM_SERVER_ERROR",
                 "OpenAI is unavailable after 3 attempts. Nothing was sent to Notion.",
                 api.EXIT_LLM)

    monkeypatch.setattr(api, "call_llm", failed)
    notion = Mock(side_effect=AssertionError("Notion was called"))
    monkeypatch.setattr(api.requests, "request", notion)
    with pytest.raises(api.LLMError):
        api.run_full_class(folder=tmp_path)
    assert notion.call_count == 0
    run_dir, = tmp_path.iterdir()
    stored = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert stored["status"] == "failed"
    assert stored["failed_student"] == "S001"
    assert not (run_dir / "report.json").exists()
    assert (run_dir / "S001" / "error.txt").is_file()
    assert "Error [LLM_SERVER_ERROR]:" in capsys.readouterr().err


# Invalid model output is saved with the raw reply and stops before Notion.
def test_full_class_validation_failure_stops_before_notion(monkeypatch, tmp_path, capsys):
    def invalid(payload, post=None, pause=None, diagnostics=None, activity=None):
        if diagnostics is not None:
            diagnostics.update(model="gpt-test", retries=0, usage=None)
        return "{"

    monkeypatch.setattr(api, "call_llm", invalid)
    notion = Mock(side_effect=AssertionError("Notion was called"))
    monkeypatch.setattr(api.requests, "request", notion)
    with pytest.raises(api.LLMError, match="The model reply failed validation") as caught:
        api.run_full_class(folder=tmp_path)
    assert notion.call_count == 0
    run_dir, = tmp_path.iterdir()
    stored = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert stored["status"] == "failed"
    assert stored["failed_student"] == "S001"
    assert (run_dir / "S001" / "raw_reply.txt").read_text(encoding="utf-8") == "{"
    assert not (run_dir / "report.json").exists()
    assert caught.value.code == "LLM_OUTPUT_INVALID"
    assert "Error [LLM_OUTPUT_INVALID]:" in capsys.readouterr().err


# Publishing batches blocks and verifies the created page.
def test_full_class_publish_creates_page(monkeypatch, tmp_path):
    calls = []
    notion = FakeNotion()
    parent = str(uuid4())
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    report, run_dir, metadata = api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert metadata["status"] == "delivered"
    assert metadata["run_id"].startswith(api.class_run_id(api.input_digests()) + "-")
    assert metadata["page_id"] in notion.pages
    page = notion.pages[metadata["page_id"]]
    assert len(page["blocks"]) == metadata["blocks"] > 100
    assert not page["archived"]
    stored = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert stored["status"] == "delivered"
    assert stored["page_id"] == metadata["page_id"]
    creates = [call for call in notion.calls if call[0] == "POST" and call[1] == "pages"]
    appends = [call for call in notion.calls
               if call[0] == "PATCH" and call[1].startswith("blocks/")]
    assert len(creates) == 1
    assert all(len(call[2]["json"]["children"]) <= 100 for call in creates + appends)
    delivered_children = len(creates[0][2]["json"]["children"]) + sum(
        len(call[2]["json"]["children"]) for call in appends)
    assert delivered_children == metadata["blocks"]
    assert any(block["type"] == "image" for block in page["blocks"])
    assert len(notion.uploads) == 3
    assert metadata["charts"] == 3


# A chart upload failure degrades gracefully and still delivers the page.
def test_publish_continues_when_chart_upload_fails(monkeypatch, tmp_path, capsys):
    calls = []
    notion = FakeNotion()
    notion.fail_upload = True
    parent = str(uuid4())
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    _, _, metadata = api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert metadata["status"] == "delivered"
    assert metadata["charts"] == 0
    page = notion.pages[metadata["page_id"]]
    assert not any(block["type"] == "image" for block in page["blocks"])
    assert "could not be uploaded" in capsys.readouterr().err


def test_chart_generation_failure_returns_no_blocks(monkeypatch, tmp_path, capsys):
    def fail(*args, **kwargs):
        raise RuntimeError("no matplotlib")

    monkeypatch.setattr(api, "build_charts", fail)
    blocks = api.chart_image_blocks({}, {}, {}, tmp_path)
    assert blocks == []
    assert "could not be generated" in capsys.readouterr().err


# A failed append leaves the partial page for review and identifies the batch.
def test_publish_report_marks_partial_page(monkeypatch):
    notion = FakeNotion()
    parent = str(uuid4())
    blocks = [{"object": "block", "type": "paragraph", "paragraph": {
        "rich_text": [{"type": "text", "text": {"content": f"Block {index}"}}]}}
        for index in range(150)]
    notion.fail_append = True
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    with pytest.raises(api.NotionError, match="batch 2/2") as caught:
        api.publish_report({}, parent, api.REPORT_TITLE, blocks, "run-append-failure")
    assert caught.value.code == api.NOTION_PUBLISH_PARTIAL
    assert caught.value.batch == 2
    assert len(notion.pages) == 1
    page = next(iter(notion.pages.values()))
    assert page["archived"] is False
    assert len(page["blocks"]) == 100


# An uncertain append is not replayed automatically.
def test_patch_uncertain_delivery_not_retried(monkeypatch):
    send = Mock(side_effect=requests.Timeout())
    monkeypatch.setattr(api.requests, "request", send)
    monkeypatch.setattr(api, "sleep", Mock())
    with pytest.raises(api.NotionError, match="Delivery uncertain"):
        api.request({}, "PATCH", "blocks/example/children", json={"children": []})
    assert send.call_count == 1


# 928 report blocks produce one create and nine ordered appends.
def test_create_report_page_batches_928_blocks(monkeypatch, capsys):
    notion = FakeNotion()
    parent = str(uuid4())
    blocks = [{"object": "block", "type": "paragraph", "paragraph": {
        "rich_text": [{"type": "text", "text": {"content": f"Block {index}"}}]}}
        for index in range(928)]
    sleep = Mock()
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", sleep)
    child = api.create_report_page({}, parent, api.REPORT_TITLE, blocks)
    creates = [call for call in notion.calls
               if call[0] == "POST" and call[1] == "pages"]
    appends = [call for call in notion.calls
               if call[0] == "PATCH" and call[1].startswith("blocks/")]
    assert child in notion.pages
    assert len(creates) == 1
    assert len(appends) == 9
    assert len(creates + appends) == 10
    sent = list(creates[0][2]["json"]["children"])
    for call in appends:
        sent.extend(call[2]["json"]["children"])
    assert sent == blocks
    assert all(len(call[2]["json"]["children"]) <= 100 for call in creates + appends)
    assert sleep.call_count == 9
    assert all(call.args == (0.4,) for call in sleep.call_args_list)
    assert "Publishing batch 10/10 (28 blocks)..." in capsys.readouterr().err


# Repeated commands with the same inputs generate fresh LLM output and a new page.
def test_second_publish_same_inputs_generates_new_page(monkeypatch, tmp_path):
    calls = []
    notion = FakeNotion()
    parent = str(uuid4())
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    _, first_dir, first = api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert first["status"] == "delivered"
    assert len(calls) == 20

    _, second_dir, second = api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert second["status"] == "delivered"
    assert second["page_id"] != first["page_id"]
    assert second["run_id"] != first["run_id"]
    assert first_dir != second_dir
    assert len(calls) == 40
    assert len(notion.pages) == 2
    assert len([call for call in notion.calls
                if call[0] == "POST" and call[1] == "pages"]) == 2


# Changing input bytes changes the delivery run ID.
def test_changed_csv_changes_run_id(monkeypatch, tmp_path):
    quiz = tmp_path / "quiz_questions.csv"
    responses = tmp_path / "student_responses.csv"
    original_quiz, original_responses = api.QUIZ_PATH, api.RESPONSES_PATH
    quiz.write_bytes(original_quiz.read_bytes())
    responses.write_bytes(original_responses.read_bytes())
    monkeypatch.setattr(api, "QUIZ_PATH", quiz)
    monkeypatch.setattr(api, "RESPONSES_PATH", responses)
    first = api.class_run_id(api.input_digests())
    quiz.write_bytes(quiz.read_bytes() + b"\n")
    second = api.class_run_id(api.input_digests())
    assert first.startswith("QUIZ001-")
    assert second.startswith("QUIZ001-")
    assert first != second


# A timed-out create is reconciled against the existing complete page.
def test_uncertain_create_reconciles_without_second_create(monkeypatch, tmp_path):
    calls = []
    notion = FakeNotion()
    parent = str(uuid4())
    captured = {}
    real_report_blocks = api.report_blocks

    def capture_report_blocks(*args, **kwargs):
        blocks = real_report_blocks(*args, **kwargs)
        captured["blocks"] = blocks
        return blocks

    monkeypatch.setattr(api, "report_blocks", capture_report_blocks)
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "sleep", Mock())

    def timed_out_request(headers, method, route, **kwargs):
        if method == "POST" and route == "pages":
            data = kwargs["json"]
            page = str(uuid4())
            notion.calls.append((method, route, kwargs))
            notion.pages[page] = {
                "parent": data["parent"]["page_id"],
                "title": data["properties"]["title"]["title"][0]["text"]["content"],
                "blocks": list(captured["blocks"]),
                "archived": False,
            }
            raise api.NotionError("Delivery uncertain. Check Notion before retrying.",
                                  code=api.NOTION_DELIVERY_UNCERTAIN, uncertain=True)
        return notion.request(headers, method, route, **kwargs)

    monkeypatch.setattr(api, "request", timed_out_request)
    _, _, metadata = api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert metadata["status"] == "delivered"
    assert metadata["page_id"] in notion.pages
    assert len(calls) == 20
    assert len(notion.pages) == 1
    assert len([call for call in notion.calls
                if call[0] == "POST" and call[1] == "pages"]) == 1
    row = api.get_delivery(api.delivery_db_path(tmp_path), parent, metadata["run_id"])
    assert row["status"] == "delivered"
    assert row["page_id"] == metadata["page_id"]


# A partial append is recorded and the partial page is retained.
def test_partial_append_is_recorded_and_page_retained(monkeypatch, tmp_path):
    calls = []
    notion = FakeNotion()
    parent = str(uuid4())
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    notion.fail_append = True
    with pytest.raises(api.NotionError) as caught:
        api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert caught.value.code == api.NOTION_PUBLISH_PARTIAL
    assert caught.value.batch == 2
    assert len(notion.pages) == 1
    page_id = next(iter(notion.pages))
    assert notion.pages[page_id]["archived"] is False
    run_dir, = tmp_path.glob("full_*")
    run_key = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["run_id"]
    db_path = api.delivery_db_path(tmp_path)
    row = api.get_delivery(db_path, parent, run_key)
    assert row["status"] == "partial"
    assert row["page_id"] == page_id
    assert row["failed_batch"] == 2
    record = json.loads((run_dir / "destination.json").read_text(encoding="utf-8"))
    assert record["status"] == "partial"
    assert record["verified"] is False
    assert record["page_id"] == page_id
    assert record["failed_batch"] == 2


# A second worker cannot claim a delivery key that is already in progress.
def test_claim_delivery_is_exclusive(tmp_path):
    db_path = api.delivery_db_path(tmp_path)
    parent = str(uuid4())
    run_key = "QUIZ001-claim-test"
    assert api.claim_delivery(db_path, parent, run_key) == "claimed"
    assert api.claim_delivery(db_path, parent, run_key) == "in_progress"
    row = api.get_delivery(db_path, parent, run_key)
    assert row["status"] == "claimed"


# Publish stops immediately when another worker holds the claim.
def test_publish_in_progress_stops_before_llm_or_notion(monkeypatch, tmp_path):
    parent = str(uuid4())
    run_key = "QUIZ001-claim-test"
    db_path = api.delivery_db_path(tmp_path)
    api.save_delivery(db_path, parent, run_key, "claimed")
    monkeypatch.setattr(api, "new_run_id", lambda digests: run_key)
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "call_llm", Mock(side_effect=AssertionError("LLM called")))
    monkeypatch.setattr(api, "request", Mock(side_effect=AssertionError("Notion called")))
    with pytest.raises(api.NotionError) as caught:
        api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert caught.value.code == api.NOTION_DELIVERY_IN_PROGRESS


# Publishing cannot reuse an evidence folder; the CLI only allows evidence with dry runs.
def test_publish_rejects_explicit_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "call_llm", Mock(side_effect=AssertionError("LLM called")))
    monkeypatch.setattr(api, "configuration", Mock(side_effect=AssertionError("Notion called")))
    with pytest.raises(ValueError, match="only available for dry runs"):
        api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path,
                           evidence=tmp_path)


# Output validation failure on the publish path never creates a page.
def test_publish_refused_when_output_validation_fails(monkeypatch, tmp_path):
    parent = str(uuid4())
    run_key = "QUIZ001-validation-test"

    def invalid(payload, post=None, pause=None, diagnostics=None, activity=None):
        return "{"

    monkeypatch.setattr(api, "new_run_id", lambda digests: run_key)
    monkeypatch.setattr(api, "call_llm", invalid)
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    notion = FakeNotion()
    monkeypatch.setattr(api, "request", notion.request)
    with pytest.raises(api.LLMError) as caught:
        api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert caught.value.code == "LLM_OUTPUT_INVALID"
    assert not notion.pages
    assert not [call for call in notion.calls
                if call[0] == "POST" and call[1] == "pages"]
    assert api.get_delivery(api.delivery_db_path(tmp_path), parent, run_key) is None


# Published runs save request, response and destination record in the published folder.
def test_publish_writes_evidence_to_published_folder(monkeypatch, tmp_path):
    calls = []
    notion = FakeNotion()
    parent = str(uuid4())
    dry_root = tmp_path / "dry"
    publish_root = tmp_path / "published"
    dry_root.mkdir()
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    report, run_dir, metadata = api.run_full_class(
        folder=dry_root, publish=True, published_folder=publish_root)
    assert run_dir.parent == publish_root
    assert list(dry_root.iterdir()) == []
    assert (publish_root / "delivery_state.sqlite3").is_file()
    assert (run_dir / "blocks.json").is_file()
    for name in ("payload.json", "prompt.txt", "raw_reply.txt"):
        assert (run_dir / "S001" / name).is_file()
    record = json.loads((run_dir / "destination.json").read_text(encoding="utf-8"))
    assert record["run_id"] == metadata["run_id"]
    assert record["title"] == api.REPORT_TITLE
    assert record["parent_page_id"] == parent
    assert record["page_id"] == metadata["page_id"]
    assert record["status"] == "delivered"
    assert record["verified"] is True
    assert record["blocks"] == metadata["blocks"] > 100
    assert "failed_batch" not in record
    assert record["recorded_at"].endswith("Z")


# Dry runs stay in the dry-run folder and do not write a destination record.
def test_dry_run_saves_evidence_in_dry_run_folder(monkeypatch, tmp_path):
    calls = []
    dry_root = tmp_path / "dry"
    publish_root = tmp_path / "published"
    dry_root.mkdir()
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "request",
                        Mock(side_effect=AssertionError("Notion was called")))
    report, run_dir, metadata = api.run_full_class(
        folder=dry_root, published_folder=publish_root)
    assert run_dir.parent == dry_root
    assert (run_dir / "run.json").is_file()
    assert (run_dir / "blocks.json").is_file()
    assert not (run_dir / "destination.json").exists()
    assert not publish_root.exists()
    assert metadata["status"] == "validated"


# A verification failure still records the created destination page.
def test_verification_failure_records_destination(monkeypatch, tmp_path):
    calls = []
    notion = FakeNotion()
    parent = str(uuid4())
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", notion.request)
    monkeypatch.setattr(api, "sleep", Mock())
    monkeypatch.setattr(api, "verify_report", Mock(side_effect=api.NotionError(
        "Same title but different content. Review in Notion.",
        code=api.NOTION_VERIFY_FAILED)))
    with pytest.raises(api.NotionError) as caught:
        api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert caught.value.code == api.NOTION_VERIFY_FAILED
    run_dir, = tmp_path.glob("full_*")
    record = json.loads((run_dir / "destination.json").read_text(encoding="utf-8"))
    assert record["status"] == "verification_failed"
    assert record["verified"] is False
    assert record["page_id"] == next(iter(notion.pages))
    row = api.get_delivery(api.delivery_db_path(tmp_path), parent, record["run_id"])
    assert row["status"] == "uncertain"


# A failed create with no page still records the failed destination attempt.
def test_delivery_failure_records_destination(monkeypatch, tmp_path):
    calls = []
    parent = str(uuid4())
    monkeypatch.setattr(api, "call_llm", fake_llm(calls))
    monkeypatch.setattr(api, "configuration", lambda: ({}, parent))
    monkeypatch.setattr(api, "request", Mock(side_effect=api.NotionError(
        "Notion returned HTTP 400.", code=api.NOTION_REQUEST_FAILED)))
    with pytest.raises(api.NotionError) as caught:
        api.run_full_class(folder=tmp_path, publish=True, published_folder=tmp_path)
    assert caught.value.code == api.NOTION_REQUEST_FAILED
    run_dir, = tmp_path.glob("full_*")
    record = json.loads((run_dir / "destination.json").read_text(encoding="utf-8"))
    assert record["status"] == "delivery_failed"
    assert record["verified"] is False
    assert record["page_id"] is None
