"""A small client for the GroupMe v3 REST API.

Every response is wrapped as {"response": ..., "meta": {"code": ..., "errors": [...]}}.
This client unwraps it, turns GroupMe's errors into readable messages, and
never puts the access token in a URL or an error message.

Docs: https://dev.groupme.com/docs/v3 (direct messages are documented by the
community at https://alureonthevirus.github.io/GroupMeCommunityDocs/dms).
"""

from __future__ import annotations

from typing import Any

import httpx

from .config import GroupMeConfig

#: GroupMe rejects message text longer than this.
MAX_TEXT_LENGTH = 1000
#: Most messages GroupMe returns in one page.
MAX_PAGE = 100


class GroupMeError(Exception):
    """GroupMe answered with an error, or could not be reached."""


class GroupMeUncertainError(GroupMeError):
    """The request may have reached GroupMe and been carried out (a timeout after
    sending, a dropped connection, or a 5xx). A post must not be treated as unsent."""


class GroupMeDuplicateError(GroupMeError):
    """409: GroupMe already has a message with this source_guid, so it was posted before."""


class GroupMeClient:
    def __init__(self, config: GroupMeConfig, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(
            base_url=config.api_base,
            # The token goes in a header, never the query string, so it can't end up in logs.
            headers={"X-Access-Token": config.access_token, "Accept": "application/json"},
            timeout=config.timeout_seconds,
            transport=transport,
        )

    async def __aenter__(self) -> GroupMeClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            res = await self._http.request(method, path, params=clean, json=json)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # The connection never opened, so nothing was sent.
            raise GroupMeError(f"Could not reach GroupMe: {type(exc).__name__}") from None
        except httpx.HTTPError as exc:
            # The request may already have been delivered.
            raise GroupMeUncertainError(f"No answer from GroupMe: {type(exc).__name__}") from None

        # 304 means "no messages" for the message lists.
        if res.status_code == 304:
            return None
        if res.status_code == 401:
            raise GroupMeError(
                "GroupMe refused the access token (401). Check GROUPME_ACCESS_TOKEN, "
                "or copy a fresh one from dev.groupme.com."
            )
        if res.status_code == 409:
            raise GroupMeDuplicateError("GroupMe already has this message (409), so it was posted earlier.")
        if res.status_code == 429:
            raise GroupMeError("GroupMe is rate limiting requests (429). Wait a minute and try again.")

        body: Any = None
        if res.content:
            try:
                body = res.json()
            except ValueError:
                body = None

        if res.status_code >= 400:
            errors = []
            if isinstance(body, dict):
                errors = (body.get("meta") or {}).get("errors") or []
            detail = "; ".join(str(e) for e in errors) or res.reason_phrase
            error = GroupMeUncertainError if res.status_code >= 500 else GroupMeError
            raise error(f"GroupMe returned {res.status_code}: {detail}")

        if isinstance(body, dict) and "response" in body:
            return body["response"]
        return body

    # Reading -------------------------------------------------------------

    async def me(self) -> dict[str, Any]:
        return await self._request("GET", "/users/me")

    async def groups(self, page: int = 1, per_page: int = 20) -> list[dict[str, Any]]:
        return await self._request(
            "GET", "/groups", params={"page": page, "per_page": per_page, "omit": "memberships"}
        ) or []

    async def group(self, group_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/groups/{check_id(group_id)}")

    async def group_messages(
        self,
        group_id: str,
        *,
        limit: int = 20,
        before_id: str | None = None,
        after_id: str | None = None,
        since_id: str | None = None,
    ) -> list[dict[str, Any]]:
        data = await self._request(
            "GET",
            f"/groups/{check_id(group_id)}/messages",
            params={
                "limit": min(limit, MAX_PAGE),
                "before_id": before_id,
                "after_id": after_id,
                "since_id": since_id,
            },
        )
        return (data or {}).get("messages") or []

    async def chats(self, page: int = 1, per_page: int = 20) -> list[dict[str, Any]]:
        return await self._request("GET", "/chats", params={"page": page, "per_page": per_page}) or []

    async def direct_messages(
        self,
        other_user_id: str,
        *,
        before_id: str | None = None,
        since_id: str | None = None,
    ) -> list[dict[str, Any]]:
        data = await self._request(
            "GET",
            "/direct_messages",
            params={"other_user_id": check_id(other_user_id), "before_id": before_id, "since_id": since_id},
        )
        return (data or {}).get("direct_messages") or []

    # Acting ----------------------------------------------------------------

    async def post_group_message(self, group_id: str, text: str, source_guid: str) -> dict[str, Any]:
        data = await self._request(
            "POST",
            f"/groups/{check_id(group_id)}/messages",
            json={"message": {"source_guid": source_guid, "text": text, "attachments": []}},
        )
        return (data or {}).get("message") or {}

    async def post_direct_message(self, recipient_id: str, text: str, source_guid: str) -> dict[str, Any]:
        data = await self._request(
            "POST",
            "/direct_messages",
            json={
                "direct_message": {
                    "source_guid": source_guid,
                    "recipient_id": check_id(recipient_id),
                    "text": text,
                    "attachments": [],
                }
            },
        )
        # The community docs show "message"; other clients see "direct_message". Accept both.
        data = data or {}
        return data.get("direct_message") or data.get("message") or {}

    async def like(self, conversation_id: str, message_id: str, *, liked: bool = True) -> None:
        verb = "like" if liked else "unlike"
        await self._request("POST", f"/messages/{_conversation(conversation_id)}/{check_id(message_id)}/{verb}")


def check_id(value: str) -> str:
    """GroupMe ids are digits. Refusing anything else keeps paths from being bent."""
    value = str(value).strip()
    if not value.isdigit():
        raise GroupMeError(f"Not a GroupMe id: {value!r}")
    return value


def _conversation(value: str) -> str:
    """A group id, or two user ids joined by '+' for a direct-message conversation."""
    parts = str(value).strip().split("+")
    if len(parts) not in (1, 2):
        raise GroupMeError(f"Not a GroupMe conversation id: {value!r}")
    return "+".join(check_id(p) for p in parts)
