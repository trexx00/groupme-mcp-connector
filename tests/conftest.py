import pytest

from groupme_mcp.config import GroupMeConfig

API = "https://api.groupme.test/v3"
TOKEN = "secret-token-123"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def config():
    return GroupMeConfig(access_token=TOKEN, api_base=API, max_sends_per_day=2, confirm_ttl_minutes=10)


def ok(response, status=200):
    """A GroupMe-style JSON envelope."""
    return {"json": {"response": response, "meta": {"code": status}}, "status_code": status}
