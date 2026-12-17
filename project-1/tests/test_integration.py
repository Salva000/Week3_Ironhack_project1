import json
import sys
from unittest.mock import Mock
from uuid import uuid4

import pytest
import requests

from src import integration as api

SECRET = "sk-test-secret-key-must-not-leak"


# Use generated test values and intercept all network traffic.
@pytest.fixture
def notion(monkeypatch):
    parent, child = str(uuid4()), str(uuid4())
    monkeypatch.setenv("NOTION_API_KEY", uuid4().hex)
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", parent)
    send = Mock()
    monkeypatch.setattr(api.requests, "request", send)
    monkeypatch.setattr(api, "sleep", Mock())
    return parent, child, send


# Build a small fake HTTP response.
def response(data=None, status=200):
    return Mock(status_code=status, headers={}, json=Mock(return_value=data or {}))


# Search beyond the first page and avoid a second write.
def test_existing(notion):
    parent, child, send = notion
    block = dict(type="child_page", child_page=dict(title=api.TITLE), id=child)
    send.side_effect = [response(), response(),
                        response(dict(results=[], has_more=True, next_cursor="next")),
                        response(dict(results=[block], has_more=False)),
                        response(dict(parent=dict(page_id=parent)))]
    assert "Existing" in api.check_notion(create=True)
    assert all(call.args[0] == "GET" for call in send.call_args_list)
    assert send.call_args_list[3].kwargs["params"] == {"start_cursor": "next"}


# Default mode cannot create a missing page.
def test_read_only(notion):
    _, _, send = notion
    send.side_effect = [response(), response(), response(dict(results=[], has_more=False))]
    assert "absent" in api.check_notion()
    assert send.call_count == 3


# Verify the destination after a single creation.
def test_create(notion):
    parent, child, send = notion
    send.side_effect = [response(), response(), response(dict(results=[], has_more=False)),
                        response(dict(id=child)), response(dict(parent=dict(page_id=parent)))]
    assert "Created" in api.check_notion(create=True)
    post = send.call_args_list[3]
    assert post.args == ("POST", api.API + "pages")
    assert post.kwargs["json"]["parent"]["page_id"] == parent


# Reject missing configuration before contacting Notion.
@pytest.mark.parametrize("name", ["NOTION_API_KEY", "NOTION_PARENT_PAGE_ID"])
def test_missing(notion, monkeypatch, name):
    monkeypatch.delenv(name)
    with pytest.raises(api.NotionError, match=name):
        api.check_notion()
    notion[2].assert_not_called()


# A failed lookup must never lead to page creation.
@pytest.mark.parametrize("status,count", [(401, 1), (403, 1), (404, 1), (503, 3)])
def test_lookup_failure(notion, status, count):
    _, _, send = notion
    send.side_effect = [response(), response()] + [response(status=status)] * count
    with pytest.raises(api.NotionError, match=str(status)):
        api.check_notion(create=True)
    assert send.call_count == 2 + count
    assert api.sleep.call_count == count - 1


# A timed-out create may have succeeded on the server.
def test_uncertain_delivery(notion):
    _, _, send = notion
    send.side_effect = [response(), response(), response(dict(results=[], has_more=False)),
                        requests.Timeout()]
    with pytest.raises(api.NotionError, match="uncertain"):
        api.check_notion(create=True)
    assert send.call_count == 4


# Respect a server-requested pause before trying again.
def test_rate_limit(notion):
    parent, child, send = notion
    limited = response(status=429)
    limited.headers["Retry-After"] = "5"
    send.side_effect = [limited, response(), response(), response(dict(results=[], has_more=False))]
    assert "absent" in api.check_notion()
    api.sleep.assert_called_once_with(5)


# Notion status codes map to stable delivery error codes.
@pytest.mark.parametrize("status,code", [
    (401, api.NOTION_AUTH_FAILED),
    (403, api.NOTION_AUTH_FAILED),
    (404, api.NOTION_PARENT_NOT_FOUND),
])
def test_notion_status_error_codes(monkeypatch, status, code):
    monkeypatch.setattr(api, "sleep", Mock())
    send = Mock(return_value=response(status=status))
    monkeypatch.setattr(api.requests, "request", send)
    with pytest.raises(api.NotionError) as caught:
        api.request({}, "GET", "blocks/parent/children",
                    not_found_code=api.NOTION_PARENT_NOT_FOUND)
    assert caught.value.code == code
    assert send.call_count == 1


# Exhausted rate limits report the rate-limit code after Retry-After sleeps.
def test_notion_rate_limit_exhausted(monkeypatch):
    monkeypatch.setattr(api, "sleep", Mock())
    limited = response(status=429)
    limited.headers["Retry-After"] = "5"
    send = Mock(return_value=limited)
    monkeypatch.setattr(api.requests, "request", send)
    with pytest.raises(api.NotionError) as caught:
        api.request({}, "GET", "blocks/parent/children")
    assert caught.value.code == api.NOTION_RATE_LIMITED
    assert send.call_count == 3
    assert [call.args[0] for call in api.sleep.call_args_list] == [5, 5]


def test_live_student_success(monkeypatch, tmp_path):
    calls = []

    def fake_call(payload, post=None, pause=None, diagnostics=None):
        calls.append(payload)
        diagnostics.update(model="gpt-test", retries=0,
                           usage={"input_tokens": 10, "output_tokens": 20, "total_tokens": 30})
        return (api.EXAMPLES / "llm_response.json").read_text(encoding="utf-8")

    monkeypatch.setattr(api, "call_llm", fake_call)
    monkeypatch.setattr(api.requests, "request",
                        Mock(side_effect=AssertionError("Notion was called")))
    report, run_dir, diagnostics = api.run_live_student("S001", folder=tmp_path)
    assert len(calls) == 1
    assert calls[0]["student_id"] == "S001"
    assert report["students"][0]["student_id"] == "S001"
    assert len(report["students"][0]["exercises"]) == 2
    assert (run_dir / "payload.json").is_file()
    assert (run_dir / "prompt.txt").is_file()
    assert (run_dir / "raw_reply.txt").is_file()
    assert (run_dir / "report.json").is_file()
    assert diagnostics["retries"] == 0
    assert "No Notion page created." in api.live_summary(
        report, run_dir, diagnostics, "S001")


def test_live_student_validation_failure_saves_evidence(monkeypatch, tmp_path, capsys):
    raw = '{"student_id": "S001", "exercises": []}'

    def fake_call(payload, post=None, pause=None, diagnostics=None):
        diagnostics.update(model="gpt-test", retries=0, usage=None)
        return raw

    monkeypatch.setattr(api, "call_llm", fake_call)
    with pytest.raises(api.LLMError) as caught:
        api.run_live_student("S001", folder=tmp_path)
    run_dir, = tmp_path.iterdir()
    expected = ("Error [LLM_OUTPUT_INVALID]: The model reply failed validation: "
                f"Missing exercise for Q02, Q04. The raw reply was saved to "
                f"{run_dir / 'raw_reply.txt'}.")
    assert str(caught.value) == expected
    assert caught.value.code == "LLM_OUTPUT_INVALID"
    assert caught.value.exit_code == api.EXIT_LLM
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == expected + "\n"
    assert (run_dir / "raw_reply.txt").read_text(encoding="utf-8") == raw
    assert "Missing exercise" in (run_dir / "error.txt").read_text(encoding="utf-8")
    assert "validation_failed" in (run_dir / "run.json").read_text(encoding="utf-8")


def test_live_student_unknown_makes_no_call(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("LLM was called")

    monkeypatch.setattr(api, "call_llm", forbidden)
    with pytest.raises(ValueError, match="Unknown student ID"):
        api.run_live_student("S999", folder=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_live_student_llm_failure_saves_diagnostics(monkeypatch, tmp_path):
    error = ("Error [LLM_QUOTA_EXHAUSTED]: OpenAI reports no remaining quota "
             "(insufficient_quota). Retrying won't help. Check billing and credits, "
             "then run again.")

    def fake_call(payload, post=None, pause=None, diagnostics=None):
        diagnostics.update(model="gpt-test", retries=0, usage=None, http_status=429,
                           error_code="insufficient_quota", error_type="insufficient_quota",
                           error_message="quota exhausted", retry_after=None)
        raise api.LLMError(error, code="LLM_QUOTA_EXHAUSTED", exit_code=api.EXIT_LLM)

    monkeypatch.setattr(api, "call_llm", fake_call)
    with pytest.raises(api.LLMError, match="no remaining quota"):
        api.run_live_student("S001", folder=tmp_path)
    run_dir, = tmp_path.iterdir()
    run = (run_dir / "run.json").read_text(encoding="utf-8")
    assert '"status": "failed"' in run
    assert '"error_code": "insufficient_quota"' in run
    assert error in (run_dir / "error.txt").read_text(encoding="utf-8")
    assert not (run_dir / "raw_reply.txt").exists()


# A failed HTTP request saves only sanitized status and API error details.
def test_live_student_request_failure_saves_evidence(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("OPENAI_MODEL", "gpt-test")
    reply = Mock(status_code=403, headers={}, json=Mock(return_value={
        "error": {"message": f"Forbidden. {SECRET}"}}))
    with pytest.raises(api.LLMError) as caught:
        api.run_live_student("S001", folder=tmp_path, post=lambda *a, **k: reply)
    expected = ("Error [LLM_REQUEST_FAILED]: OpenAI returned HTTP 403. "
                "See the saved evidence for details.")
    assert str(caught.value) == expected
    assert caught.value.code == "LLM_REQUEST_FAILED"
    assert caught.value.exit_code == api.EXIT_LLM
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == expected + "\n"
    run_dir, = tmp_path.iterdir()
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert run["status"] == "failed"
    assert run["http_status"] == 403
    assert run["error_message"] == "Forbidden. [redacted]"
    assert (run_dir / "error.txt").read_text(encoding="utf-8") == expected
    assert SECRET not in json.dumps(run)
    assert SECRET not in captured.err
    assert not (run_dir / "raw_reply.txt").exists()


# CLI success returns zero and prints its normal result to stdout.
def test_main_sample_returns_ok(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["integration.py", "--sample"])
    assert api.main() == api.EXIT_OK
    captured = capsys.readouterr()
    assert "Sample validated" in captured.out
    assert captured.err == ""


# A reported LLM failure exits 3 and is printed once to stderr.
def test_main_llm_failure_returns_llm_exit(monkeypatch, capsys):
    def failed(student_id):
        api.fail("LLM_SERVER_ERROR",
                 "OpenAI is unavailable after 3 attempts. Nothing was sent to Notion.",
                 api.EXIT_LLM)

    monkeypatch.setattr(sys, "argv", ["integration.py", "--live-student", "S001"])
    monkeypatch.setattr(api, "run_live_student", failed)
    assert api.main() == api.EXIT_LLM
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Error [LLM_SERVER_ERROR]: OpenAI is unavailable after 3 attempts. "
        "Nothing was sent to Notion.\n")


# Invalid input and delivery failures keep distinct nonzero exit codes.
def test_main_input_and_delivery_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["integration.py", "--live-student", "S999"])
    monkeypatch.setattr(api, "run_live_student", Mock(side_effect=ValueError("Unknown student ID")))
    assert api.main() == api.EXIT_INPUT
    assert capsys.readouterr().err == "Unknown student ID\n"
    monkeypatch.setattr(sys, "argv", ["integration.py"])
    monkeypatch.setattr(api, "check_notion",
                        Mock(side_effect=api.NotionError("Notion returned HTTP 403.")))
    assert api.main() == api.EXIT_DELIVERY
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Error [NOTION_REQUEST_FAILED]: Notion returned HTTP 403.\n"


# The new full-class publish flag prints the required success format.
def test_main_full_class_publish_output(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["integration.py", "--full-class", "--publish"])
    seen = {}

    def fake_run_full_class(**kwargs):
        seen.update(kwargs)
        return None, None, {
            "run_id": "QUIZ001-1234567890abcdef-abcdef1234567890-"
                      "20261217T120000000000Z-deadbeef",
            "status": "delivered",
            "page_id": "page-placeholder",
            "blocks": 972,
        }

    monkeypatch.setattr(api, "run_full_class", fake_run_full_class)
    assert api.main() == api.EXIT_OK
    assert seen == {"publish": True, "evidence": None}
    assert capsys.readouterr().out == (
        "Published: page-placeholder | blocks: 972 | "
        "run: QUIZ001-12345678-abcdef12-deadbeef\n")


# Publishing with evidence is rejected so publish always generates fresh output.
def test_main_rejects_evidence_with_publish(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [
        "integration.py", "--full-class", "--publish", "--evidence", "some-folder"])
    with pytest.raises(SystemExit) as caught:
        api.main()
    assert caught.value.code == 2
    assert "--evidence cannot be combined with --publish" in capsys.readouterr().err
