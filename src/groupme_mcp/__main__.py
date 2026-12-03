"""Entry point for LOCAL use over stdin/stdout (the Inspector's STDIO mode, or
Claude Desktop). It has no sign-in, because only programs on your own computer
can reach it. A later step adds an HTTPS entry point with sign-in.

Run with:  groupme-mcp   or   python -m groupme_mcp
"""

from __future__ import annotations

import sys

from .config import load_config
from .pending import MemoryPendingStore
from .server import build_server


def main() -> None:
    server = build_server(load_config(), MemoryPendingStore())
    # stdout is reserved for the MCP protocol, so status goes to stderr.
    print("groupme MCP server running (stdio)", file=sys.stderr)
    server.run("stdio")


if __name__ == "__main__":
    main()
