"""A tiny stand-in for ``npx mcp-remote <url>``: speaks newline-delimited JSON-RPC on stdin/stdout.

Tools (called through tools/call):
  echo    -> {"ok": true, "pid": <this process>, "n": <calls so far>, "args": <arguments>}
  market  -> {"data": {"mode": <mode>, "instruments": [...]}}      (shape the Kite helpers parse)
  sleep   -> sleeps arguments["sec"] seconds, then answers like echo
  crash   -> exits at once without answering
  error   -> answers with a JSON-RPC error
  noise   -> prints a notification and a non-JSON line first, then answers like echo
  badjson -> answers with content text that is not JSON
Environment: FAKE_START_DELAY (seconds to wait before reading, emulating a slow npx start).
"""
import json
import os
import sys
import time

time.sleep(float(os.getenv("FAKE_START_DELAY", "0") or 0))
count = 0


def reply(rid, payload):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": payload}]}}) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    method, rid = msg.get("method"), msg.get("id")
    if method == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "fake"}}}) + "\n")
        sys.stdout.flush()
    elif method == "tools/call":
        count += 1
        tool, args = msg["params"]["name"], msg["params"].get("arguments", {})
        if tool == "crash":
            os._exit(3)
        if tool == "error":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "boom"}}) + "\n")
            sys.stdout.flush()
            continue
        if tool == "noise":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "hi"}}) + "\n")
            sys.stdout.write("this is not json\n")
            sys.stdout.flush()
        if tool == "sleep":
            time.sleep(float(args.get("sec", 1)))
        if tool == "badjson":
            reply(rid, "<<not json>>")
            continue
        if tool == "market":
            reply(rid, json.dumps({"data": {"mode": args.get("mode"), "instruments": args.get("instruments", [])}}))
            continue
        reply(rid, json.dumps({"ok": True, "pid": os.getpid(), "n": count, "args": args}))
