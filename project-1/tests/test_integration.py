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
