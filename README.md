# gef-mcp

Let an AI agent (Claude Code) drive a **live GDB + [bata24/gef](https://github.com/bata24/gef)**
session over [MCP](https://modelcontextprotocol.io) — built for **Linux kernel
exploitation and CTF pwn** — while you keep full interactive control of the *same*
gdb prompt.

You don't lose your prompt: the server runs in a background thread and marshals every
command onto gdb's main thread, so the agent and you share one debugger session.

```
Claude Code ──HTTP :9779──> broker.py  (persistent, run once)
                               ▲ :9780
                  gdb + gef ───┘   (source mcp.py to attach; restart gdb freely)
```

## Why a broker?

The broker is a small persistent process that owns the MCP endpoint Claude connects
to. Because it outlives every gdb session, **Claude connects once and never has to
reconnect**, no matter how often you restart gdb. Each gdb session attaches/detaches
just by sourcing `mcp.py`.

## Tools exposed to the agent

| Tool | What it does |
|------|--------------|
| `execute(command)` | Run **any** gef/gdb command and return its text output. This single tool exposes all of gef (slub-dump, kbase, ksymaddr-remote, pagewalk, vmmap, x/, telescope, search-pattern, …). |
| `context(panes?)` | Show gef's context view (regs/stack/code/…). |
| `help(query?)` | List the gef command catalog, or get one command's exact syntax. |

The server also sends an MCP `instructions` block (a kernel-pwn "goal → command"
routing guide) so the agent knows which command to reach for and when.

## Requirements

- **GDB ≥ 9.2** with Python support
- **Python 3.6+** (the broker uses only the standard library — nothing to `pip install`)
- **[bata24/gef](https://github.com/bata24/gef)** loaded in your gdb (this tool is an
  add-on to gef, not a replacement)
- **[Claude Code](https://claude.com/claude-code)** CLI

## Quick start

```bash
# 1) one-time: register with Claude Code (user scope = visible everywhere)
claude mcp add -s user --transport http gef http://127.0.0.1:9779/mcp

# 2) once per machine boot: start the broker and leave it running
python3 broker.py
```

```gdb
# 3) in your gef session, just source mcp.py at the gdb prompt:
(gdb) source /path/to/mcp.py
```

That's it — open Claude Code → `/mcp` shows `gef` connected. See **[INSTALL.md](INSTALL.md)**
for the full guide, environment variables, auto-start tips, and troubleshooting.

> Starting gdb from scratch (no gef in your `.gdbinit`)? Load both at once:
> `gdb -nx -q <target> -ex "source /path/to/gef.py" -ex "source /path/to/mcp.py"`

## Configuration (environment variables)

| Variable | Default | Meaning |
|----------|---------|---------|
| `GEF_MCP_HOST` | `127.0.0.1` | Bind address. **Keep it local** — this is debugger control. |
| `GEF_MCP_PORT` | `9779` | HTTP port Claude connects to. |
| `GEF_MCP_BACKEND_PORT` | `PORT+1` | gdb ↔ broker channel. |
| `GEF_MCP_TIMEOUT` | `300` | Per-command timeout (seconds). |
| `GEF_MCP_MAX_OUTPUT` | `100000` | Cap one command's output (chars) so a huge dump can't flood the agent's context. |
| `GEF_MCP_KEEP_COLOR` | `0` | `1` keeps ANSI colors in output. |

## How it works (internals)

- Output is captured with `gdb.execute(cmd, to_string=True)` after disabling gef's
  pager, so the agent receives complete, color-free text.
- The gdb Python API is not thread-safe, so the backend marshals every command onto
  gdb's main thread via `gdb.post_event` — which is serviced even while gdb idles at
  the prompt. Commands are serialized (one in-flight).
- Transport is MCP Streamable HTTP with plain JSON responses.

## Security

Binds to `127.0.0.1` only. This grants full debugger control to whoever can reach the
port — do **not** expose it to a network.

## License

[MIT](LICENSE)
