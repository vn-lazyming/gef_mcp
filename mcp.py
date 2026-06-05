# -*- coding: utf-8 -*-
#
# mcp.py - GDB-side backend for gdb-mcp. Source this inside a gdb session that has
#          gef or pwndbg loaded (it auto-detects which); it attaches the session to
#          the standalone broker so an AI agent (via Claude Code) can run any
#          gef/pwndbg/gdb command, while you keep full interactive control of the
#          same gdb prompt.
#
# Prerequisite: start the broker once, before opening Claude Code:
#
#       python3 broker.py
#
# Then, in each gdb session:
#
#       (gdb) source mcp.py
#
# How it works: a background thread connects to the broker and waits for command
# frames. Each command is run on gdb's MAIN thread via gdb.post_event (the gdb
# Python API is not thread-safe) and its output is captured and sent back. This
# works even while gdb sits idle at the prompt, so you never lose your prompt.
#
# Environment (must match the broker's settings):
#       GDB_MCP_HOST         (default 127.0.0.1)
#       GDB_MCP_PORT         (default 9779)         - only used in the banner text
#       GDB_MCP_BACKEND_PORT (default PORT+1)       - gdb <-> broker channel
#       GDB_MCP_TIMEOUT      (default 300)          - per-command timeout, seconds

import json
import os
import socket
import threading
import time

import gdb

HOST = os.environ.get("GDB_MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("GDB_MCP_PORT", "9779"))
BACKEND_PORT = int(os.environ.get("GDB_MCP_BACKEND_PORT", str(PORT + 1)))
TIMEOUT = float(os.environ.get("GDB_MCP_TIMEOUT", "300"))

# Which gdb extension is loaded: "gef", "pwndbg", or "gdb" (vanilla). Auto-detected
# at source time unless GDB_MCP_PLUGIN forces it. The broker uses this to map the
# `help` tool to the right catalog command.
PLUGIN = os.environ.get("GDB_MCP_PLUGIN", "").strip().lower()

def _run_on_gdb_main(command):
    """Run `command` on gdb's main thread (the gdb Python API must only be touched
    there) and return (output, error). Works even while gdb idles at the prompt.
    Commands arrive one at a time (the broker serializes them), so no lock is
    needed here."""
    done = threading.Event()
    box = {}

    def task():
        # If we already timed out, the inferior was blocking gdb's main thread
        # (e.g. continue/run) and this task only runs now that it finally stopped.
        # Do NOT re-run the command — that would silently resume the inferior and
        # fight the human's Ctrl-C recovery.
        if box.get("cancelled"):
            return
        try:
            out = gdb.execute(command, to_string=True)
            box["output"] = out if out is not None else ""
        except Exception as exc:  # noqa: BLE001 - report anything back to the agent
            box["error"] = "{}: {}".format(type(exc).__name__, exc)
        finally:
            done.set()

    gdb.post_event(task)
    if not done.wait(TIMEOUT):
        box["cancelled"] = True
        return None, "timeout after {:g}s (inferior may still be running)".format(TIMEOUT)
    if "error" in box:
        return None, box["error"]
    return box["output"], None


def _detect_plugin():
    """Return the loaded extension: 'gef', 'pwndbg', or 'gdb'. Runs on the main
    thread at source time."""
    for name in ("gef", "pwndbg"):
        try:
            gdb.execute("help " + name, to_string=True)
            return name
        except gdb.error:
            continue
    return "gdb"


def _setup_capture():
    """Make command output capturable. Runs on the main thread at source time."""
    try:
        gdb.execute("set pagination off", to_string=True)  # universal
    except gdb.error:
        pass
    if PLUGIN == "gef":
        try:
            gdb.execute("gef config gef.always_no_pager 1", to_string=True)
        except gdb.error:
            pass


def _announce(msg):
    """Print a status line on gdb's main thread (thread-safe)."""
    gdb.post_event(lambda: print("[gdb-mcp] {}".format(msg)))


def _send(sock, obj):
    sock.sendall((json.dumps(obj) + "\n").encode("utf-8"))


def _connect():
    """Connect to the broker's backend channel and report which extension is
    loaded (so the broker can map `help` correctly). Return the socket or None."""
    try:
        sock = socket.create_connection((HOST, BACKEND_PORT), timeout=2)
        # timeout=2 only bounds the connect; clear it so the serve-loop read blocks.
        sock.settimeout(None)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        _send(sock, {"plugin": PLUGIN})
        return sock
    except OSError:
        return None


def _serve(sock):
    """Read command frames from the broker, run each on gdb, reply. Returns when
    the broker connection drops."""
    rfile = sock.makefile("rb")
    try:
        for line in rfile:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except ValueError:
                continue
            output, error = _run_on_gdb_main(request.get("cmd", ""))
            reply = {"id": request.get("id")}
            if error is None:
                reply["ok"] = True
                reply["output"] = output
            else:
                reply["ok"] = False
                reply["error"] = error
            try:
                _send(sock, reply)
            except OSError:
                break
    except OSError:
        pass
    finally:
        sock.close()


def _backend_loop():
    """Stay attached to the broker, reconnecting whenever it (re)appears."""
    waiting = False
    while True:
        sock = _connect()
        if sock is None:
            if not waiting:
                _announce("broker not running; start it with `python3 broker.py` "
                          "(will attach automatically once it is up)")
                waiting = True
            time.sleep(3)
            continue
        waiting = False
        _announce("attached to broker - Claude can now drive this gdb")
        _serve(sock)
        _announce("broker connection lost; will re-attach when it is back")


def main():
    global PLUGIN
    if not PLUGIN:
        PLUGIN = _detect_plugin()
    _setup_capture()
    threading.Thread(target=_backend_loop, name="gdb-mcp-backend", daemon=True).start()
    print("[gdb-mcp] backend started, detected plugin: {} "
          "(Claude endpoint: http://{}:{}/mcp)".format(PLUGIN, HOST, PORT))
    print("[gdb-mcp] note: pagination/pager disabled for output capture; "
          "run `set pagination on` if you want paging at your own prompt")


if __name__ == "__main__":
    main()
