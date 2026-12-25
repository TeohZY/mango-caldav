# Installing Mango CalDAV for a personal assistant

Use a private, single-owner environment. Ask before installing or changing a client configuration. No model provider, OpenClaw account or public endpoint is required. The CLI parses Chinese commands, not arbitrary prose. Translate intent into commands as described in [SKILL.md](skills/mango-caldav/SKILL.md).

1. Follow [README](README.md) sections 1–2. Use Python 3.11+ on Linux. Install `.[mcp]` in an isolated venv. Do not start a new calendar service unless the owner asks. Have the owner enter credentials locally. Never request, read, log or commit the password or actual state directory.
2. Configure a local **stdio** MCP client, using absolute paths and the same user, URL, username and state directory as the owner's CLI. This is a generic example, not a universal client config. Merge just the server entry; preserve existing servers. Replace all placeholders. No HTTP port is needed.

```json
{
  "mcpServers": {
    "mango-caldav": {
      "command": "/absolute/path/to/mango-caldav/.venv/bin/mango-caldav-mcp",
      "env": {
        "MANGO_CALDAV_URL": "https://calendar.example.org/alice/personal/",
        "MANGO_CALDAV_USER": "alice",
        "MANGO_PASSWORD_FILE": "/absolute/path/to/private/password"
      }
    }
  }
}
```

3. Restart the client if required. Discover the `calendar` tool and call it with `{"command":"/plan 帮助"}`. This checks the connection, not account access. With owner permission, test `/cal 今天` and `/todo 列表` against a sandbox collection. Do not write sample events to a live calendar. A tool result can contain an error even when the transport succeeded.
4. For skill-aware clients, copy `skills/mango-caldav/` to the client's user skills directory, e.g. `<workspace>/skills/mango-caldav/` for OpenClaw. Skill installation alone does not configure MCP. Scope to the owner's private agent. Without MCP, use a restricted argv wrapper for `mango-caldav` with one command argument, no shell, stdin closed and no TTY. Do not give untrusted agents a general shell.
5. The human must confirm or cancel manually in the CLI. Never simulate a TTY, call internal functions, inspect pending state files or create new proposals to bypass a rejection. Report partial failures explicitly. Do not expose private results in group chats.

For contributors: production commands must go through `cli.run`; keep `server.py` proposal-only. Run tests in an activated virtualenv with `.[mcp,test]` installed. Use ephemeral loopback fixtures, never a personal server.
