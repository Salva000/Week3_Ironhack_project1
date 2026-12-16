from unittest.mock import Mock
from uuid import uuid4

import pytest
import requests

from src import integration as api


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
    _, _, send = notion
    limited = response(status=429)
    limited.headers["Retry-After"] = "5"
    send.side_effect = [limited, response(), response(), response(dict(results=[], has_more=False))]
    assert "absent" in api.check_notion()
    api.sleep.assert_called_once_with(5)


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


def test_live_student_validation_failure_saves_evidence(monkeypatch, tmp_path):
    raw = '{"student_id": "S001", "exercises": []}'

    def fake_call(payload, post=None, pause=None, diagnostics=None):
        diagnostics.update(model="gpt-test", retries=0, usage=None)
        return raw

    monkeypatch.setattr(api, "call_llm", fake_call)
    with pytest.raises(api.LLMError, match="Live reply rejected"):
        api.run_live_student("S001", folder=tmp_path)
    run_dir, = tmp_path.iterdir()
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
