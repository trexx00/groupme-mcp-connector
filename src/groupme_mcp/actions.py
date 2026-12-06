"""Tools that change things: posting messages and liking them.

Safety rules built in here:
- send_message only PREVIEWS. It returns a one-time code; confirm_action with
  that code is the only way to actually post.
- The server refuses to post more than MAX_SENDS_PER_DAY messages a day.
- Nothing here deletes anything. A like can be undone with like_message(liked=False).
"""

from __future__ import annotations

import dataclasses
import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .client import (
    MAX_TEXT_LENGTH,
    GroupMeDuplicateError,
    GroupMeError,
    GroupMeUncertainError,
    check_id,
)
from .config import GroupMeConfig
from .pending import PendingSend, PendingStore
from .tools import ClientFactory


def register_action_tools(
    server: MCPServer, config: GroupMeConfig, store: PendingStore, client: ClientFactory
) -> None:
    ttl_seconds = config.confirm_ttl_minutes * 60

    @server.tool(
        title="Send a message (preview)",
        description=(
            "Step 1 of 2. Prepares a message to a group (group_id) or a direct message to one person "
            "(recipient_user_id) and returns a PREVIEW with a one-time confirmation code. Nothing is posted yet. "
            "Show the preview to the user, and only after they clearly approve it, call confirm_action with the code. "
            f"Codes expire after {config.confirm_ttl_minutes} minutes. Text is limited to {MAX_TEXT_LENGTH} characters."
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
    )
    async def send_message(
        text: Annotated[str, Field(description="The message text, exactly as it should appear")],
        group_id: Annotated[str | None, Field(description="Post to this group (id from list_groups)")] = None,
        recipient_user_id: Annotated[
            str | None, Field(description="Send a direct message to this user (id from list_chats or get_group)")
        ] = None,
    ) -> dict[str, Any]:
        if bool(group_id) == bool(recipient_user_id):
            raise ToolError("Give exactly one of group_id or recipient_user_id.")
        if not text.strip():
            raise ToolError("The message text is empty.")
        if len(text) > MAX_TEXT_LENGTH:
            raise ToolError(f"GroupMe allows at most {MAX_TEXT_LENGTH} characters; this text has {len(text)}.")
        try:
            # Catch a malformed id now, before a code is handed out.
            target_id = check_id(group_id or recipient_user_id or "")
        except GroupMeError as exc:
            raise ToolError(str(exc)) from None

        sent = await store.sent_today()
        if sent >= config.max_sends_per_day:
            raise ToolError(f"Daily send limit reached ({config.max_sends_per_day}). Try again tomorrow (UTC).")

        # Look the destination up, so the preview names it and a wrong id fails now, not on confirm.
        try:
            async with client() as gm:
                if group_id:
                    g = await gm.group(target_id)
                    to = {"group": g.get("name"), "groupId": str(g.get("id", target_id))}
                else:
                    to = {"directMessageTo": await _chat_name(gm, target_id), "userId": target_id}
        except GroupMeError as exc:
            raise ToolError(str(exc)) from None

        # The whole text, never shortened: what is approved is exactly what is posted.
        preview = {**to, "text": text}
        code = await store.put(
            PendingSend(
                kind="group" if group_id else "direct",
                target_id=target_id,
                text=text,
                source_guid=str(uuid.uuid4()),
                preview=preview,
            ),
            ttl_seconds,
        )
        return {
            "status": "NOT SENT YET. Show this preview to the user and ask them to approve it.",
            "confirmationCode": code,
            "expiresInMinutes": config.confirm_ttl_minutes,
            "sendsLeftToday": config.max_sends_per_day - sent,
            "preview": preview,
        }

    @server.tool(
        title="Confirm a send",
        description=(
            "Step 2 of 2. Posts the message that a previous send_message previewed. "
            "Only call this after the user has seen the preview and clearly approved it. Each code works once."
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True),
    )
    async def confirm_action(
        confirmation_code: Annotated[str, Field(min_length=1, description="The code send_message returned")],
    ) -> dict[str, Any]:
        action = await store.take(confirmation_code.strip())
        if action is None:
            raise ToolError("That code is unknown, already used, or expired. Start again with send_message.")
        # A retry after an uncertain send already holds a slot, so it doesn't take another.
        day = action.slot_day or await store.reserve_send(config.max_sends_per_day)
        if day is None:
            raise ToolError(f"Daily send limit reached ({config.max_sends_per_day}).")

        try:
            async with client() as gm:
                if action.kind == "group":
                    posted = await gm.post_group_message(action.target_id, action.text, action.source_guid)
                else:
                    posted = await gm.post_direct_message(action.target_id, action.text, action.source_guid)
        except GroupMeDuplicateError:
            # A retry of a message GroupMe already has: it was posted, so the slot stays used.
            return {"sent": True, "alreadyPosted": True, "preview": action.preview}
        except GroupMeUncertainError as exc:
            # It may have been posted. Keep the slot, and offer a retry with the SAME
            # source_guid, so GroupMe refuses a duplicate if the first one went through.
            retry = await store.put(dataclasses.replace(action, slot_day=day), ttl_seconds)
            raise ToolError(
                f"{exc}. The message MAY have been posted. Ask the user to check GroupMe first. "
                f"If it is not there, confirm_action with retry code {retry} sends it once; "
                "GroupMe ignores the retry if the first attempt did arrive (within about a minute)."
            ) from None
        except GroupMeError as exc:
            await store.release_send(day)  # GroupMe refused it, so nothing went out
            raise ToolError(str(exc)) from None

        return {
            "sent": True,
            "messageId": posted.get("id"),
            "conversationId": posted.get("conversation_id") or posted.get("group_id"),
            "sendsLeftToday": config.max_sends_per_day - await store.sent_today(),
            "preview": action.preview,
        }

    @server.tool(
        title="Like or unlike a message",
        description=(
            "Likes a message, or removes your like with liked=false. For a group message the conversation_id "
            "is the group id; for a direct message use the conversationId shown by read_direct_messages."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        ),
    )
    async def like_message(
        conversation_id: Annotated[str, Field(description="Group id, or a direct-message conversationId")],
        message_id: Annotated[str, Field(description="Message id from read_group_messages or read_direct_messages")],
        liked: bool = True,
    ) -> dict[str, Any]:
        try:
            async with client() as gm:
                await gm.like(conversation_id, message_id, liked=liked)
        except GroupMeError as exc:
            raise ToolError(str(exc)) from None
        return {"updated": True, "conversationId": conversation_id, "messageId": message_id, "liked": liked}


async def _chat_name(gm: Any, user_id: str | None) -> str | None:
    """Best effort: the person's name from your recent chats, or None if they aren't there."""
    try:
        for chat in await gm.chats(per_page=100):
            other = chat.get("other_user") or {}
            if str(other.get("id")) == str(user_id):
                return other.get("name")
    except GroupMeError:
        pass
    return None
