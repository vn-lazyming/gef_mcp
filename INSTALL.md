# gdb-mcp — Install guide

Let an AI agent (Claude Code) drive a live GDB session running **gef or pwndbg**
(auto-detected) while you keep using the same gdb prompt. Strong for Linux kernel
exploitation / CTF pwn when gef (bata24) is loaded.

## Architecture

```
Claude Code ──HTTP :9779──> broker.py (persistent, run once per boot)
                                ▲ :9780
              gdb + gef/pwndbg ─┘   (each gdb session: `source mcp.py` to attach)
```

- `broker.py`: persistent process. Owns the stable MCP endpoint, so Claude connects
  **once** and never has to reconnect even as you restart gdb.
- `mcp.py`: sourced in gdb; auto-detects gef/pwndbg and attaches the session to the broker.

---

## 0. Requirements

| Component | Notes |
|---|---|
| **GDB ≥ 9.2** with Python | `gdb --version`. |
| **Python 3.6+** | For the broker. Standard library only — **nothing to `pip install`**. |
| **gef OR pwndbg** | Loaded in gdb. Auto-detected. (gef: https://github.com/bata24/gef · pwndbg: https://github.com/pwndbg/pwndbg) |
| **Claude Code CLI** | `claude --version` |
| The two tool files | `broker.py`, `mcp.py` |

> The broker runs under your **system python3**; `mcp.py` runs under **gdb's embedded
> python**. They are independent and talk over a local TCP port — versions need not match.

---

## 1. Get the source

**The gdb-mcp tool is just two files: `broker.py` + `mcp.py`.** gef/pwndbg are a separate
prerequisite — whichever you already use, the tool detects it.

```bash
mkdir -p ~/tools/gdb-mcp && cd ~/tools/gdb-mcp
# copy broker.py and mcp.py here
export GDBMCP=~/tools/gdb-mcp
```

---

## 2. Register with Claude Code (ONE TIME)

Use **user scope** (`-s user`) so `gdb` shows up in `/mcp` from **any directory**:

```bash
claude mcp add -s user --transport http gdb http://127.0.0.1:9779/mcp
```

Check: `claude mcp get gdb` → `Scope: User config (available in all your projects)`.

> ❗ If you accidentally register it in local scope it only shows in one directory. Fix:
> `claude mcp remove gdb -s local`, then re-run the `-s user` add above.

---

## 3. Daily use

### 3a. Start the broker (once per boot, leave it running)
```bash
python3 $GDBMCP/broker.py
```
You should see `listening for Claude on http://127.0.0.1:9779/mcp ... waiting for gdb`.

### 3b. Open Claude Code → `/mcp` shows `gdb ✓ Connected`
Correct order: **start the broker BEFORE opening Claude**. If Claude is already open and
you start the broker afterward → open `/mcp`, select `gdb` → **Reconnect**.

### 3c. In each gdb session, attach to the broker
If gef/pwndbg is already loaded, it's a **single line** at the prompt:
```gdb
(gdb) source /path/to/mcp.py
```
The broker prints `gdb attached` and `gdb plugin: gef`/`pwndbg`. Done — the AI can drive
it while you keep typing normally.

> Starting gdb from scratch: `gdb -q <target> -ex "source /path/to/mcp.py"`
> (gdb already loads gef/pwndbg via your `.gdbinit`).

---

## 4. Optional conveniences

**Auto-source mcp.py on every gdb start** — add to `~/.gdbinit` (after gef/pwndbg loads):
```
source /home/USER/tools/gdb-mcp/mcp.py
```

**Auto-start the broker on login** — pick one:
- Add to `~/.bashrc`/`~/.zshrc`:
  ```bash
  pgrep -f "broker.py" >/dev/null || (python3 $GDBMCP/broker.py >/tmp/gdb-mcp-broker.log 2>&1 &)
  ```
- Or a systemd user service (`~/.config/systemd/user/gdb-mcp.service`):
  ```ini
  [Unit]
  Description=gdb-mcp broker
  [Service]
  ExecStart=/usr/bin/python3 %h/tools/gdb-mcp/broker.py
  Restart=always
  [Install]
  WantedBy=default.target
  ```
  ```bash
  systemctl --user enable --now gdb-mcp
  ```

---

## 5. Environment variables (set them BEFORE starting the broker and gdb — keep them in sync)

| Variable | Default | Meaning |
|---|---|---|
| `GDB_MCP_HOST` | `127.0.0.1` | Bind address. **Keep it local** — this is debugger control. |
| `GDB_MCP_PORT` | `9779` | HTTP port Claude connects to. |
| `GDB_MCP_BACKEND_PORT` | `PORT+1` (9780) | gdb ↔ broker channel. |
| `GDB_MCP_TIMEOUT` | `300` | Per-command timeout (seconds). |
| `GDB_MCP_MAX_OUTPUT` | `100000` | Cap one command's output (chars) so a huge dump can't flood the AI's context. |
| `GDB_MCP_KEEP_COLOR` | `0` | `1` keeps ANSI colors. |
| `GDB_MCP_PLUGIN` | *(auto)* | Force `gef`/`pwndbg`/`gdb` instead of auto-detect. |

If you change the port, set the same value for the broker, gdb, and the `claude mcp add` URL.

---

## 6. Quick check without Claude

```bash
# broker running + gdb has sourced mcp.py, then:
curl -s -H Content-Type:application/json -X POST http://127.0.0.1:9779/mcp \
 -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"execute","arguments":{"command":"context regs"}}}' \
 | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["content"][0]["text"])'
```
A register dump means the whole path works.

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `/mcp` doesn't show `gdb` | Registered in local scope → switch to `-s user` (section 2), then quit + reopen Claude (config is read at startup). |
| `gdb` shows but **failed** | Broker not running → `python3 broker.py`, then `/mcp` → Reconnect. |
| Tool returns "No gdb session is attached" | Broker is up but no gdb attached → run `source mcp.py` in gdb. |
| `cannot bind ... 9779/9780` | Another broker / port in use → kill the old one or change `GDB_MCP_PORT`. |
| `continue`/`run` hangs the AI until timeout | Inherent: a blocking command holds gdb's main thread. Set a `tbreak` before continue, or press Ctrl-C in gdb to regain control. |

---

## 30-second summary

```bash
# once per machine:
claude mcp add -s user --transport http gdb http://127.0.0.1:9779/mcp

# once per boot:
python3 broker.py &

# each gdb session (gef or pwndbg loaded):
(gdb) source /path/to/mcp.py
```
