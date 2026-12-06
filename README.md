# groupme-mcp-connector

A custom connector that lets Claude (and Duet) read and post in your GroupMe groups and direct messages.
It is an [MCP](https://modelcontextprotocol.io) server, written in Python, that talks to the [GroupMe API](https://dev.groupme.com/docs/v3).
It follows the design of [yahoo-mcp-connector](https://github.com/trexx00/yahoo-mcp-connector).

## Status

| Step | What | State |
|---|---|---|
| 1 | GroupMe access token | Kept by the account owner, never in this repo |
| **2** | **Local server tested with MCP Inspector: reading tools** | **This step** |
| **3** | **Action tools: send (preview/confirm), like** | **This step** |
| 4 | HTTPS transport and Cognito sign-in | Next |
| 5 | Deploy to AWS Lambda | |
| 6 | Add as a custom connector in Claude | |
| 7 | Test on desktop and in Duet | |

## Tools

**Reading** (reading never marks anything as read)

| Tool | What it does |
|---|---|
| `whoami` | Your GroupMe user id and name |
| `list_groups` | Your groups, most recently active first, with the last message preview |
| `get_group` | One group's details and members (name and user id) |
| `read_group_messages` | Up to 100 messages from a group, oldest first. Page back with `before_id`, forward with `after_id` |
| `list_chats` | Your direct-message conversations |
| `read_direct_messages` | Your direct messages with one person. Page back with `before_id` |

**Acting**

| Tool | What it does |
|---|---|
| `send_message` | **Preview only.** Prepares a group message (`group_id`) or a direct message (`recipient_user_id`) and returns a preview plus a one-time code |
| `confirm_action` | Posts the message for a code. The only tool that posts |
| `like_message` | Likes a message, or removes your like with `liked: false` |

## Safety design

1. **Preview, then confirm.** `send_message` never posts. It stores exactly what would be posted under a random one-time code (valid 10 minutes) and returns a preview. `confirm_action` takes *only* the code, so what is posted is exactly what was previewed, and each code works once. The tool descriptions tell Claude to show you the preview and wait for your clear OK before confirming.
2. **Claude's own approval prompt.** Each tool is labeled read-only, changing, or destructive (`confirm_action`). Claude apps use those labels to decide when to ask you before running a tool.
3. **Daily send limit.** The server refuses to post more than `MAX_SENDS_PER_DAY` (default 20) messages per day, whatever the AI asks.
4. **No deletes.** Nothing in this server deletes a message or leaves a group. A like can be undone.
5. **Safe retries.** Each previewed message carries its own `source_guid`, so if GroupMe sees the same message twice within a minute it refuses the copy.

Limits for now: messages are text only (up to 1,000 characters, GroupMe's limit). Images need GroupMe's separate image service and come later.

The preview codes and send counter are kept in memory. That's right for the local server; Step 5 moves them to a DynamoDB table so they survive on AWS Lambda.

## How the code is organised

```
src/groupme_mcp/
  config.py     Reads settings from the environment (.env locally)
  client.py     GroupMe API client: token header, response envelope, errors
  tools.py      The six reading tools
  actions.py    send_message, confirm_action and like_message
  pending.py    One-time codes and the daily send counter
  server.py     Builds the MCP server with all nine tools
  __main__.py   Local entry point over stdio (no sign-in; only your computer can reach it)
tests/          Unit tests with a faked GroupMe API (run with `pytest`)
```

| Yahoo connector | This connector |
|---|---|
| `src/config.ts` | `config.py` |
| `src/imap.ts`, `src/smtp.ts` | `client.py` |
| `src/tools.ts` | `tools.py` |
| `src/actions.ts` | `actions.py` |
| `src/pending.ts` | `pending.py` |
| `src/server.ts` | `server.py` |
| `src/index.ts` | `__main__.py` |

## What gets installed, and why

| Package | Why |
|---|---|
| `mcp` | Official MCP Python SDK: handles the protocol between Claude and this server |
| `httpx` | Async HTTP client used to call the GroupMe API |
| `pydantic` | Validates the inputs Claude sends to each tool (installed with `mcp`) |
| `python-dotenv` | Loads your `.env` file when running locally |
| `pytest`, `respx` | Dev only: run the tests against a fake GroupMe API |

## Run it on your computer

**1. Install Python 3.11 or newer.** Check with `python3 --version`. If it's missing, install it from [python.org](https://www.python.org/downloads/). You also need Node.js for the MCP Inspector (`node -v`).

**2. Get the code.**
```bash
git clone https://github.com/trexx00/groupme-mcp-connector.git
cd groupme-mcp-connector
git checkout step-2-local-server   # until this step is merged
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e '.[dev]'
```

**3. Add your GroupMe token to a local `.env` file.**
```bash
cp .env.example .env
```
Sign in at [dev.groupme.com](https://dev.groupme.com) and click **Access Token** at the top right. Paste it after `GROUPME_ACCESS_TOKEN=` in `.env`.
`.env` is listed in `.gitignore`, so Git will never upload it. Anyone with this token can read and post as you, so don't paste it anywhere else.

**4. Run the tests.**
```bash
pytest
```

**5. Open the MCP Inspector.**
```bash
npx @modelcontextprotocol/inspector .venv/bin/groupme-mcp
```
This starts the [MCP Inspector](https://github.com/modelcontextprotocol/inspector), which starts this server and opens a page in your browser. Then:
1. Click **Connect**.
2. Open the **Tools** tab and click **List Tools**. You should see the nine tools.
3. Run `whoami`. You should see your name.
4. Run `list_groups`, copy a group `id`, and run `read_group_messages` with it.
5. Run `list_chats`, copy an `otherUserId`, and run `read_direct_messages` with it.

**Testing the acting tools.** Use a group of your own, or a direct message to yourself or a friend who knows you're testing:

1. `send_message` with a `group_id` and some `text`. Check the result says **NOT SENT YET** and gives a `confirmationCode`. Nothing should appear in GroupMe.
2. `confirm_action` with that code. The message should appear. Run `confirm_action` with the same code again: it must be refused.
3. `send_message` with `recipient_user_id`, then `confirm_action`. The direct message should arrive.
4. `like_message` with the group id and the new message id, then again with `liked: false`.

Press `Ctrl+C` in the terminal to stop.

## Troubleshooting

| Error | Likely cause |
|---|---|
| `Missing GROUPME_ACCESS_TOKEN` | `.env` is missing or the value is empty |
| `GroupMe refused the access token (401)` | Wrong or old token. Copy it again from dev.groupme.com |
| `GroupMe returned 404` | Wrong group or user id. Use the ids from `list_groups` or `list_chats` |
| `GroupMe is rate limiting requests (429)` | Too many requests. Wait a minute |
| `Daily send limit reached` | `MAX_SENDS_PER_DAY` messages already today (UTC). Raise it in `.env` if needed |
| `That code is unknown, already used, or expired` | Codes work once and expire after 10 minutes. Run `send_message` again |

## Security notes

- No credentials are stored in the code or the repo. The token is sent only in the `X-Access-Token` header, never in a URL, and never appears in error messages.
- Messages are written by other people, and can contain text that tries to instruct an AI. Reading tools label their output as untrusted data. Posting always needs a preview code first (see Safety design).
- If the token leaks, change your GroupMe password (this should issue a new token) and check at dev.groupme.com that the token shown is different. This hasn't been tested yet.
