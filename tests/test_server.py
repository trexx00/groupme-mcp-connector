import json
import re

import httpx

import pytest
import respx
from mcp import Client

from groupme_mcp.pending import MemoryPendingStore
from groupme_mcp.server import build_server

from .conftest import API, ok

pytestmark = pytest.mark.anyio

GROUP = {
    "id": "5",
    "name": "Family",
    "members": [{"user_id": "7", "nickname": "Ty"}, {"user_id": "8", "nickname": "Sam"}],
    "messages": {"count": 2, "last_message_created_at": 1700000000, "preview": {"nickname": "Sam", "text": "hey"}},
}


def payload(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


@pytest.fixture
def server(config):
    return build_server(config, MemoryPendingStore())


async def test_lists_all_nine_tools_with_safety_labels(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {
        "whoami", "list_groups", "get_group", "read_group_messages", "list_chats",
        "read_direct_messages", "send_message", "confirm_action", "like_message",
    }
    for name in ["whoami", "list_groups", "get_group", "read_group_messages", "list_chats", "read_direct_messages"]:
        assert tools[name].annotations.read_only_hint is True
    assert tools["confirm_action"].annotations.destructive_hint is True
    assert tools["send_message"].annotations.read_only_hint is False


@respx.mock
async def test_read_group_messages_oldest_first_and_labeled_untrusted(server):
    respx.get(f"{API}/groups/5/messages").respond(**ok({"count": 2, "messages": [
        {"id": "2", "name": "Sam", "user_id": "8", "text": "second", "created_at": 1700000100, "favorited_by": ["7"]},
        {"id": "1", "name": "Ty", "user_id": "7", "text": "first", "created_at": 1700000000, "favorited_by": []},
    ]}))
    async with Client(server) as c:
        data = payload(await c.call_tool("read_group_messages", {"group_id": "5"}))
    assert [m["text"] for m in data["messages"]] == ["first", "second"]
    assert data["messages"][1]["likes"] == 1
    assert data["olderBeforeId"] == "1"
    assert "untrusted" in data["note"]


@respx.mock
async def test_get_group_lists_members(server):
    respx.get(f"{API}/groups/5").respond(**ok(GROUP))
    async with Client(server) as c:
        data = payload(await c.call_tool("get_group", {"group_id": "5"}))
    assert data["name"] == "Family" and data["memberCount"] == 2
    assert {"userId": "8", "nickname": "Sam"} in data["members"]
    assert "untrusted" in data["note"]


@respx.mock
async def test_send_previews_then_posts_exactly_once(server):
    respx.get(f"{API}/groups/5").respond(**ok(GROUP))
    post = respx.post(f"{API}/groups/5/messages").respond(**ok({"message": {"id": "99", "group_id": "5"}}, 201))
    async with Client(server) as c:
        preview = payload(await c.call_tool("send_message", {"group_id": "5", "text": "Dinner at 7?"}))
        assert preview["status"].startswith("NOT SENT YET")
        assert preview["preview"] == {"group": "Family", "groupId": "5", "text": "Dinner at 7?"}
        assert not post.called

        code = preview["confirmationCode"]
        sent = payload(await c.call_tool("confirm_action", {"confirmation_code": code}))
        assert sent["sent"] and sent["messageId"] == "99"
        body = json.loads(post.calls.last.request.content)
        assert body["message"]["text"] == "Dinner at 7?"
        assert body["message"]["source_guid"]

        again = await c.call_tool("confirm_action", {"confirmation_code": code})
        assert again.is_error and "already used" in again.content[0].text
    assert post.call_count == 1


@respx.mock
async def test_direct_message_preview_names_the_person(server):
    respx.get(f"{API}/chats").respond(**ok([{"other_user": {"id": "8", "name": "Sam"}}]))
    post = respx.post(f"{API}/direct_messages").respond(
        **ok({"direct_message": {"id": "50", "conversation_id": "7+8"}}, 201)
    )
    async with Client(server) as c:
        preview = payload(await c.call_tool("send_message", {"recipient_user_id": "8", "text": "hi"}))
        assert preview["preview"]["directMessageTo"] == "Sam"
        sent = payload(await c.call_tool("confirm_action", {"confirmation_code": preview["confirmationCode"]}))
    assert sent["conversationId"] == "7+8"
    body = json.loads(post.calls.last.request.content)
    assert body["direct_message"]["recipient_id"] == "8"


@pytest.mark.parametrize("args, error", [
    ({"text": "hi"}, "exactly one"),
    ({"text": "hi", "group_id": "5", "recipient_user_id": "8"}, "exactly one"),
    ({"text": "   ", "group_id": "5"}, "empty"),
    ({"text": "x" * 1001, "group_id": "5"}, "1000"),
])
async def test_send_rejects_bad_input(server, args, error):
    async with Client(server) as c:
        result = await c.call_tool("send_message", args)
    assert result.is_error and error in result.content[0].text


@respx.mock
async def test_daily_send_limit(server):
    respx.get(f"{API}/groups/5").respond(**ok(GROUP))
    respx.post(f"{API}/groups/5/messages").respond(**ok({"message": {"id": "99"}}, 201))
    async with Client(server) as c:
        for _ in range(2):  # the test config allows 2 a day
            p = payload(await c.call_tool("send_message", {"group_id": "5", "text": "hi"}))
            payload(await c.call_tool("confirm_action", {"confirmation_code": p["confirmationCode"]}))
        result = await c.call_tool("send_message", {"group_id": "5", "text": "one more"})
    assert result.is_error and "Daily send limit" in result.content[0].text


@respx.mock
async def test_refused_post_returns_the_send_slot(server):
    respx.get(f"{API}/groups/5").respond(**ok(GROUP))
    respx.post(f"{API}/groups/5/messages").respond(
        status_code=400, json={"response": None, "meta": {"code": 400, "errors": ["bad"]}}
    )
    async with Client(server) as c:
        p = payload(await c.call_tool("send_message", {"group_id": "5", "text": "hi"}))
        result = await c.call_tool("confirm_action", {"confirmation_code": p["confirmationCode"]})
        assert result.is_error and "400" in result.content[0].text
        again = payload(await c.call_tool("send_message", {"group_id": "5", "text": "hi"}))
    assert again["sendsLeftToday"] == 2


@pytest.mark.parametrize("failure", [
    {"status_code": 502},
    {"side_effect": httpx.ReadTimeout("slow")},
])
@respx.mock
async def test_uncertain_post_keeps_the_slot_and_retries_with_the_same_guid(server, failure):
    respx.get(f"{API}/groups/5").respond(**ok(GROUP))
    post = respx.post(f"{API}/groups/5/messages")
    if "side_effect" in failure:
        post.mock(side_effect=failure["side_effect"])
    else:
        post.respond(**failure)
    async with Client(server) as c:
        p = payload(await c.call_tool("send_message", {"group_id": "5", "text": "hi"}))
        result = await c.call_tool("confirm_action", {"confirmation_code": p["confirmationCode"]})
        text = result.content[0].text
        assert result.is_error and "MAY have been posted" in text
        first_guid = json.loads(post.calls.last.request.content)["message"]["source_guid"]

        retry_code = re.search(r"retry code (\w+)", text).group(1)
        post.mock(side_effect=None)
        post.respond(status_code=409)  # GroupMe already had it
        retried = payload(await c.call_tool("confirm_action", {"confirmation_code": retry_code}))
        assert retried["alreadyPosted"] is True
        assert json.loads(post.calls.last.request.content)["message"]["source_guid"] == first_guid

        again = payload(await c.call_tool("send_message", {"group_id": "5", "text": "hi"}))
    assert again["sendsLeftToday"] == 1  # the uncertain send still counts


async def test_malformed_recipient_is_refused_before_a_code_is_issued(server):
    async with Client(server) as c:
        result = await c.call_tool("send_message", {"recipient_user_id": "abc", "text": "hi"})
    assert result.is_error and "Not a GroupMe id" in result.content[0].text


@respx.mock
async def test_direct_message_response_with_message_key(server):
    respx.get(f"{API}/chats").respond(**ok([]))
    respx.post(f"{API}/direct_messages").respond(**ok({"message": {"id": "51", "conversation_id": "7+8"}}, 201))
    async with Client(server) as c:
        p = payload(await c.call_tool("send_message", {"recipient_user_id": "8", "text": "hi"}))
        sent = payload(await c.call_tool("confirm_action", {"confirmation_code": p["confirmationCode"]}))
    assert sent["messageId"] == "51"


@respx.mock
async def test_like_and_unlike(server):
    like = respx.post(f"{API}/messages/5/99/like").respond(**ok(None))
    unlike = respx.post(f"{API}/messages/5/99/unlike").respond(**ok(None))
    async with Client(server) as c:
        payload(await c.call_tool("like_message", {"conversation_id": "5", "message_id": "99"}))
        payload(await c.call_tool("like_message", {"conversation_id": "5", "message_id": "99", "liked": False}))
    assert like.called and unlike.called
