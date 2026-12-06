"""Reads your GroupMe settings from environment variables.

Locally they come from the .env file; later, on AWS, they will come from
SSM Parameter Store. The code never contains the values themselves.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

DEFAULT_API_BASE = "https://api.groupme.com/v3"


@dataclass(frozen=True)
class GroupMeConfig:
    access_token: str
    api_base: str = DEFAULT_API_BASE
    #: Most messages the server will post in one day (UTC), enforced by the server.
    max_sends_per_day: int = 20
    #: How long a send preview code stays valid.
    confirm_ttl_minutes: int = 10
    #: Seconds to wait for GroupMe before giving up on a request.
    timeout_seconds: float = 20.0

    def __repr__(self) -> str:  # never print the token, even in a traceback
        return (
            f"GroupMeConfig(access_token='***', api_base={self.api_base!r}, "
            f"max_sends_per_day={self.max_sends_per_day}, confirm_ttl_minutes={self.confirm_ttl_minutes})"
        )


def _int_from_env(name: str, fallback: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return fallback
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if value < 0:
        raise ValueError(f"{name} must be a whole number")
    return value


def load_config() -> GroupMeConfig:
    load_dotenv()
    token = (os.environ.get("GROUPME_ACCESS_TOKEN") or "").strip()
    if not token:
        raise RuntimeError(
            "Missing GROUPME_ACCESS_TOKEN. Copy .env.example to .env and fill it in."
        )
    return GroupMeConfig(
        access_token=token,
        api_base=(os.environ.get("GROUPME_API_BASE") or DEFAULT_API_BASE).rstrip("/"),
        max_sends_per_day=_int_from_env("MAX_SENDS_PER_DAY", 20),
        confirm_ttl_minutes=_int_from_env("CONFIRM_TTL_MINUTES", 10),
    )
