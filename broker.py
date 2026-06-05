#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# broker.py - persistent gdb-mcp broker (works with gef OR pwndbg, auto-detected).
#             Run this ONCE in a terminal before opening Claude Code, and leave it
#             running:
#
#       python3 broker.py
#
# It owns the stable MCP endpoint that Claude Code connects to, so Claude
# connects a single time and never needs to reconnect, no matter how often you
# restart gdb. Each gdb session attaches/detaches by sourcing mcp.py.
#
#       Claude Code ──HTTP :9779──> broker  <── always running
#                                      ▲ :9780
#                         gdb + gef ───┘   (source mcp.py to attach)
#
# Register with Claude Code once:
#       claude mcp add --transport http gdb http://127.0.0.1:9779/mcp
#
# Tools exposed: execute(command), context(panes?), help(query?).
#
# Environment (must match mcp.py):
#       GDB_MCP_HOST         (default 127.0.0.1)   - bind address; keep it local
#       GDB_MCP_PORT         (default 9779)         - HTTP port Claude connects to
#       GDB_MCP_BACKEND_PORT (default PORT+1)       - gdb <-> broker channel
#       GDB_MCP_TIMEOUT      (default 300)          - per-command timeout, seconds
#       GDB_MCP_KEEP_COLOR   (default 0)            - 1 to keep ANSI colors

import json
import os
import re
import socket
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get("GDB_MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("GDB_MCP_PORT", "9779"))
BACKEND_PORT = int(os.environ.get("GDB_MCP_BACKEND_PORT", str(PORT + 1)))
TIMEOUT = float(os.environ.get("GDB_MCP_TIMEOUT", "300"))
KEEP_COLOR = os.environ.get("GDB_MCP_KEEP_COLOR", "0") == "1"
# Cap one command's result so a huge dump (slub-dump -vv, kvmmap, big telescope)
# can't flood the agent's context window.
MAX_OUTPUT = int(os.environ.get("GDB_MCP_MAX_OUTPUT", "100000"))

SERVER_NAME = "gdb-mcp"
SERVER_VERSION = "0.4.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Cross-cutting guidance injected into the model's system prompt by the client
# (Claude Code supports the MCP `instructions` field). It tells the agent how to
# work the session and which command to reach for by goal. It does NOT repeat the
# per-tool schemas; the `help` tool is the authoritative, live source of detail.
INSTRUCTIONS = """\
You are driving a LIVE GDB session for binary exploitation / reverse engineering. A human shares this exact session and may be typing too; your commands and theirs run in the same gdb. A debugger extension is loaded -- usually gef (the bata24 fork, strong for Linux kernel pwn) or pwndbg -- and `execute` runs ANY of its commands.

Tools: execute(command) runs ANY gdb/extension command and returns its text output (your main tool); context(panes?) shows the context view (both gef and pwndbg have `context`); help(query?) with no query lists the loaded extension's full command catalog, with a query gives one command's exact syntax. help is authoritative -- consult it to discover commands or confirm flags before execute, since command names differ between gef and pwndbg.

Workflow: when the inferior stops, call context first to orient. Run ONE command at a time and read its output before the next. continue/run block until the target stops again and hold gdb until then, so prefer `tbreak <where>` before continue rather than a bare continue/run, so you are guaranteed to regain control. If a call returns "No gdb session is attached", the human must run `source mcp.py` in their gdb.

Common commands (confirm exact names with help for the loaded extension):
- Orient: context / registers (regs) / telescope <addr> / x/<n>x <addr>
- Memory: vmmap / search-pattern (pwndbg: search) <value> / xinfo <addr>
- Userland glibc heap: heap / bins / tcache  (gef: heap chunks, heap bins, tcachebins)

If gef (bata24) is loaded -- Linux kernel exploitation routing:
- Kernel base/symbols (kASLR): kbase / kversion / ksymaddr-remote <name|addr> / ksymaddr-remote-apply
- Paging/phys (qemu-system/KGDB): kvmmap / pagewalk / v2p / p2v / xp <paddr> / page,virt2page,page2virt
- Allocators (slab/buddy): slub-dump / slab-dump / slub-tiny-dump / slab-contains <addr> / buddy-dump / vmalloc-dump
- Recon: kcurrent / kmagic / kchecksec / kconfig / syscall-table-view / sysreg / msr

Output is captured with the pager disabled and truncated if very large -- narrow the command (smaller count/range) if you hit a truncation note.
"""


def log(msg):
    print("[{}] {}".format(SERVER_NAME, msg), flush=True)


# --------------------------------------------------------------------------- #
# MCP tools and the gdb command each maps to
# --------------------------------------------------------------------------- #

TOOLS = [
    {
        "name": "execute",
        "description": (
            "Run any gdb command, or any command of the loaded extension (gef or "
            "pwndbg), in the live GDB session and return its text output. Every "
            "feature (slub-dump, kbase, vmmap, telescope, search-pattern, heap, "
            "x/, info ...) is reachable here. Call `help` first if unsure of a "
            "command's name or options (names differ between gef and pwndbg)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The full gef/gdb command line, e.g. "
                                   "'slub-dump kmalloc-256 -v' or 'x/16gx $rsp'.",
                },
            },
            "required": ["command"],
        },
    },
    {
        "name": "context",
        "description": (
            "Show the extension's context view (registers, stack, code, ...) for "
            "the current stop. Works with gef and pwndbg."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "panes": {
                    "type": "string",
                    "description": "Optional space-separated panes, e.g. 'regs stack'. "
                                   "Pane names differ between gef and pwndbg; run "
                                   "`help context` for the loaded extension to see them "
                                   "(unknown names are rejected by gef but silently "
                                   "skipped by pwndbg). Empty = full context.",
                },
            },
        },
    },
    {
        "name": "help",
        "description": (
            "Discover the loaded extension's capabilities (gef or pwndbg). With a "
            "query: that command's exact syntax, options and examples "
            "(`help <query>`) -- prefer this. With no query: the entire command "
            "catalog (large; use only to browse what exists)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional command name, e.g. 'slub-dump'. "
                                   "Empty = list all.",
                },
            },
        },
    },
]


# Per-plugin command that lists the whole command catalog (for `help` with no query).
_CATALOG_COMMAND = {"gef": "gef help", "pwndbg": "pwndbg", "gdb": "help"}


def tool_to_command(name, arguments, plugin="gdb"):
    """Map a tool call to a single gdb command line. Return (command, error)."""
    arguments = arguments or {}
    if name == "execute":
        command = (arguments.get("command") or "").strip()
        if not command:
            return None, "'command' is required and must be non-empty."
        return command, None
    if name == "context":
        panes = (arguments.get("panes") or "").strip()
        return ("context " + panes if panes else "context"), None
    if name == "help":
        query = (arguments.get("query") or "").strip()
        # `help <query>` is universal; the no-query catalog command is per-plugin.
        return ("help " + query if query else _CATALOG_COMMAND.get(plugin, "help")), None
    return None, "unknown tool {!r}".format(name)


# --------------------------------------------------------------------------- #
# Backend registry: tracks attached gdb sessions, forwards commands to the
# most-recently-attached one ("latest wins" - you debug one target at a time).
# --------------------------------------------------------------------------- #

class Backend:
    def __init__(self, sock):
        self.sock = sock
        self.wlock = threading.Lock()
        self.plugin = "gdb"  # updated by the gdb-side hello frame ("gef"/"pwndbg")

    def send(self, obj):
        data = (json.dumps(obj) + "\n").encode("utf-8")
        with self.wlock:
            self.sock.sendall(data)


class Registry:
    def __init__(self):
        self._lock = threading.Lock()
        self._backends = []          # newest last
        self._pending = {}           # request id -> {"event", "reply", "backend"}
        self._next_id = 0
        self._call_lock = threading.Lock()  # one in-flight command at a time

    def add(self, sock):
        backend = Backend(sock)
        with self._lock:
            self._backends.append(backend)
            count = len(self._backends)
        log("gdb attached ({} now connected)".format(count))
        threading.Thread(target=self._read_loop, args=(backend,), daemon=True).start()

    def _read_loop(self, backend):
        rfile = backend.sock.makefile("rb")
        try:
            for line in rfile:
                line = line.strip()
                if not line:
                    continue
                try:
                    frame = json.loads(line)
                except ValueError:
                    continue
                if "plugin" in frame:  # hello frame from the gdb side
                    backend.plugin = frame["plugin"] or "gdb"
                    log("gdb plugin: {}".format(backend.plugin))
                    continue
                self._deliver(frame)
        except OSError:
            pass
        finally:
            self._drop(backend)

    def _deliver(self, reply):
        with self._lock:
            entry = self._pending.get(reply.get("id"))
            if entry is not None:
                entry["reply"] = reply
                entry["event"].set()

    def _drop(self, backend):
        with self._lock:
            if backend in self._backends:
                self._backends.remove(backend)
            count = len(self._backends)
            # Fail only this backend's in-flight request, so a stale gdb dropping
            # never aborts the command running on the active gdb.
            for entry in self._pending.values():
                if entry["backend"] is backend and entry["reply"] is None:
                    entry["reply"] = {"ok": False, "error": "gdb detached"}
                    entry["event"].set()
        try:
            backend.sock.close()
        except OSError:
            pass
        log("gdb detached ({} remaining)".format(count))

    def run(self, command):
        """Forward a command to the active gdb. Return (output, error)."""
        with self._call_lock:
            with self._lock:
                backend = self._backends[-1] if self._backends else None
                if backend is None:
                    return None, "NO_BACKEND"
                self._next_id += 1
                rid = self._next_id
                event = threading.Event()
                self._pending[rid] = {"event": event, "reply": None, "backend": backend}
            try:
                backend.send({"id": rid, "cmd": command})
            except OSError as exc:
                with self._lock:
                    self._pending.pop(rid, None)
                return None, "send failed: {}".format(exc)

            got = event.wait(TIMEOUT + 5)
            with self._lock:
                entry = self._pending.pop(rid, {})
            if not got:
                return None, "TIMEOUT"
            reply = entry.get("reply") or {}
            if reply.get("ok"):
                return reply.get("output", ""), None
            return None, reply.get("error", "unknown gdb-side error")

    def current_plugin(self):
        """The active gdb's extension: 'gef', 'pwndbg', or 'gdb'."""
        with self._lock:
            return self._backends[-1].plugin if self._backends else "gdb"


REGISTRY = Registry()


# --------------------------------------------------------------------------- #
# MCP message handling (JSON-RPC 2.0)
# --------------------------------------------------------------------------- #

def _result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _dispatch_tool(name, arguments):
    """Return (text, is_error) for a tools/call."""
    command, err = tool_to_command(name, arguments, REGISTRY.current_plugin())
    if err is not None:
        return "error: " + err, True

    output, run_err = REGISTRY.run(command)
    if run_err == "NO_BACKEND":
        return ("No gdb session is attached. In a gdb session with gef or pwndbg "
                "loaded, run:  source mcp.py"), True
    if run_err == "TIMEOUT" or (run_err and run_err.startswith("timeout")):
        return ("timeout: `{}` did not finish within {:g}s. If this was continue/run, "
                "the inferior is still running and is holding gdb's main thread, so "
                "further commands will also time out until it stops. To regain control, "
                "ask the human to press Ctrl-C in the shared gdb, then re-orient with "
                "context. Note: the eventual output of this command is not delivered."
                .format(command, TIMEOUT)), True
    if run_err is not None:
        return "error running `{}`: {}".format(command, run_err), True

    text = output if KEEP_COLOR else _ANSI_RE.sub("", output)
    if len(text) > MAX_OUTPUT:
        dropped = len(text) - MAX_OUTPUT
        text = (text[:MAX_OUTPUT]
                + "\n... [output truncated: {} more chars dropped; "
                  "narrow the command to see the rest]".format(dropped))
    return (text if text.strip() else "(command produced no output)"), False


def handle_message(msg):
    """Handle one JSON-RPC message. Return a response dict, or None for
    notifications."""
    if not isinstance(msg, dict):
        return _error(None, -32600, "Invalid Request")

    if "id" not in msg:
        return None  # JSON-RPC notification: never reply, never act

    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        client_ver = params.get("protocolVersion")
        ver = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _result(mid, {
            "protocolVersion": ver,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        return _result(mid, {"tools": TOOLS})
    if method == "tools/call":
        text, is_error = _dispatch_tool(params.get("name"), params.get("arguments"))
        return _result(mid, {"content": [{"type": "text", "text": text}], "isError": is_error})

    return _error(mid, -32601, "Method not found: {}".format(method))


# --------------------------------------------------------------------------- #
# HTTP transport (MCP Streamable HTTP, JSON responses)
# --------------------------------------------------------------------------- #

class McpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "{}/{}".format(SERVER_NAME, SERVER_VERSION)

    def log_message(self, *args, **kwargs):
        return

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_status(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            length = 0
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeDecodeError):
            self._send_json(_error(None, -32700, "Parse error"), status=400)
            return
        if payload is None:
            self._send_status(202)
            return
        response = handle_message(payload)
        if response is None:
            self._send_status(202)
            return
        self._send_json(response)

    def do_GET(self):
        self._send_status(405)  # we do not offer a server-initiated SSE stream

    def do_DELETE(self):
        self._send_status(200)  # acknowledge session termination


# --------------------------------------------------------------------------- #
# Backend channel: accept gdb connections
# --------------------------------------------------------------------------- #

def accept_backends(srv):
    while True:
        sock, _ = srv.accept()
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        REGISTRY.add(sock)


def main():
    # Bind both ports up front on the main thread so a port collision (e.g. a
    # broker already running) fails fast with a clear message instead of letting
    # the backend listener die silently behind a healthy-looking banner.
    try:
        httpd = ThreadingHTTPServer((HOST, PORT), McpHandler)
        backend = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        backend.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        backend.bind((HOST, BACKEND_PORT))
        backend.listen(8)
    except OSError as exc:
        log("cannot bind {}:{}/{} ({}). Is a broker already running?".format(HOST, PORT, BACKEND_PORT, exc))
        return
    httpd.daemon_threads = True

    threading.Thread(target=accept_backends, args=(backend,), daemon=True).start()

    url = "http://{}:{}/mcp".format(HOST, PORT)
    log("listening for Claude on {}  (backend channel :{})".format(url, BACKEND_PORT))
    log("register once:  claude mcp add --transport http gdb {}".format(url))
    log("waiting for gdb (source mcp.py). Ctrl-C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("shutting down.")


if __name__ == "__main__":
    main()
