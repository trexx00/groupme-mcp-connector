import httpx
import pytest
import respx

from groupme_mcp.client import GroupMeClient, GroupMeError

from .conftest import API, TOKEN, ok

pytestmark = pytest.mark.anyio


@respx.mock
async def test_token_goes_in_the_header_not_the_url(config):
    route = respx.get(f"{API}/users/me").respond(**ok({"id": "7", "name": "Ty"}))
    async with GroupMeClient(config) as gm:
        assert (await gm.me())["name"] == "Ty"
    request = route.calls.last.request
    assert request.headers["X-Access-Token"] == TOKEN
    assert TOKEN not in str(request.url)


@respx.mock
async def test_304_means_no_messages(config):
    respx.get(f"{API}/groups/5/messages").respond(status_code=304)
    async with GroupMeClient(config) as gm:
        assert await gm.group_messages("5", before_id="1") == []


@respx.mock
async def test_errors_are_readable_and_never_show_the_token(config):
    respx.get(f"{API}/groups/5").respond(
        status_code=404, json={"response": None, "meta": {"code": 404, "errors": ["not found"]}}
    )
    async with GroupMeClient(config) as gm:
        with pytest.raises(GroupMeError) as err:
            await gm.group("5")
    assert "404" in str(err.value) and "not found" in str(err.value)
    assert TOKEN not in str(err.value)


@respx.mock
async def test_bad_token_gets_a_clear_message(config):
    respx.get(f"{API}/users/me").respond(status_code=401)
    async with GroupMeClient(config) as gm:
        with pytest.raises(GroupMeError, match="access token"):
            await gm.me()


@respx.mock
async def test_network_errors_are_wrapped(config):
    respx.get(f"{API}/users/me").mock(side_effect=httpx.ConnectError("boom"))
    async with GroupMeClient(config) as gm:
        with pytest.raises(GroupMeError, match="Could not reach GroupMe"):
            await gm.me()


@pytest.mark.parametrize("bad", ["../users/me", "12/../../x", "", "abc"])
async def test_ids_must_be_digits(config, bad):
    async with GroupMeClient(config) as gm:
        with pytest.raises(GroupMeError, match="Not a GroupMe id"):
            await gm.group(bad)


@respx.mock
async def test_direct_message_conversation_ids_are_allowed_for_likes(config):
    route = respx.post(f"{API}/messages/11+22/33/like").respond(**ok(None))
    async with GroupMeClient(config) as gm:
        await gm.like("11+22", "33")
    assert route.called
