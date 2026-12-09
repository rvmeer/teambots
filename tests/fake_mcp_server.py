"""A tiny stdio MCP server for tests/test_mcp_client.py. Tools: `echo` (read-only) answers with its text and, when
asked, the value of SECRET_TOKEN from its env; `wipe` (may change things) answers "gewist"; `boom` is an error."""
import json
import os
import sys

TOOLS = [
    {"name": "echo", "description": "Echo some text.", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "secret": {"type": "boolean"}}}},
    {"name": "wipe", "description": "Delete everything.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "boom", "description": "Always fails.", "inputSchema": {"type": "object"}},
]

print("fake server starting, token " + os.environ.get("SECRET_TOKEN", ""), file=sys.stderr, flush=True)
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fake", "version": "1"}}
    elif method == "tools/list":
        if not params.get("cursor"):  # two pages, to test the cursor
            result = {"tools": TOOLS[:1], "nextCursor": "p2"}
        else:
            result = {"tools": TOOLS[1:]}
    elif method == "tools/call":
        name, args = params["name"], params.get("arguments") or {}
        if name == "echo":
            text = args.get("text", "") + (" " + os.environ.get("SECRET_TOKEN", "") if args.get("secret") else "")
            result = {"content": [{"type": "text", "text": text}]}
        elif name == "wipe":
            result = {"content": [{"type": "text", "text": "gewist"}]}
        else:
            result = {"content": [{"type": "text", "text": "kapot"}], "isError": True}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "nee"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
