# gdb-mcp

A lightweight MCP tool that lets an AI agent (Claude Code) interact with your
**currently-open gef or pwndbg session** — run any command and read its output —
while you keep using the same gdb prompt. The extension (gef/pwndbg) is auto-detected.

```
Claude Code ──HTTP──> broker.py ──> gdb + gef/pwndbg   (source mcp.py to attach)
```

**Supported:** [gef](https://github.com/bata24/gef) (bata24 fork) and
[pwndbg](https://github.com/pwndbg/pwndbg), auto-detected. Other GDB extensions
aren't tested yet.

## Quick start

```bash
# 1) one-time
claude mcp add -s user --transport http gdb http://127.0.0.1:9779/mcp

# 2) once per boot — leave it running
python3 broker.py
```
```gdb
# 3) in your gdb session
(gdb) source /path/to/mcp.py
```

Open Claude Code → `/mcp` shows `gdb` connected. Full guide, options and
troubleshooting in **[INSTALL.md](INSTALL.md)**.

## Tools

- `execute(command)` — run any gdb/gef/pwndbg command, return its output
- `context(panes?)` — show the context view
- `help(query?)` — list commands, or one command's syntax

## Requirements

GDB ≥ 9.2 (with Python), Python 3.6+ (stdlib only — nothing to install),
gef **or** pwndbg loaded, and the Claude Code CLI.

Binds to `127.0.0.1` only — this is debugger control; don't expose it to a network.

## License

[MIT](LICENSE)
