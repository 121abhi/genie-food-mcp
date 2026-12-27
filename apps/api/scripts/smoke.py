"""Smoke test for a running Twiggy API + MCP server (local or deployed). Standard library only.

    uv run python scripts/smoke.py https://your-api.onrender.com
    uv run python scripts/smoke.py http://localhost:8000

Exit code 0 = all checks passed. Prints one line per check.
"""

import json
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
FAILS: list[str] = []


def call(method: str, path: str, body=None, token: str | None = None, timeout: float = 90.0):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), time.time() - t0


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
    if not ok:
        FAILS.append(name)


def parse(text: str):
    text = text.strip()
    if text.startswith("event:") or text.startswith("data:"):  # SSE framing
        for line in text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    return json.loads(text)


_id = 0


def rpc(method: str, params: dict, token: str | None):
    global _id
    _id += 1
    status, text, dt = call("POST", "/mcp", {"jsonrpc": "2.0", "id": _id, "method": method, "params": params}, token)
    return status, (parse(text) if status == 200 else text), dt


def tool(name: str, args: dict, token: str):
    status, msg, _ = rpc("tools/call", {"name": name, "arguments": args}, token)
    if status != 200:
        return status, None, False
    res = msg["result"]
    text = res["content"][0]["text"]
    return status, json.loads(text), bool(res.get("isError"))


def main() -> int:
    print(f"Smoke test against {BASE}\n(first request may take ~30-60s if the host is cold-starting)")
    s, text, dt = call("GET", "/healthz")
    check("healthz", s == 200, f"{dt:.1f}s")
    if s != 200:
        return 1

    s, text, _ = call("POST", "/api/eval/token", {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
    token = json.loads(text).get("token") if s == 200 else None
    check("eval token issued", bool(token), f"HTTP {s}")
    if not token:
        return 1

    s, _, _ = call("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)
    check("MCP without token is rejected (401)", s == 401, f"HTTP {s}")

    s, msg, dt = rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                    "clientInfo": {"name": "smoke", "version": "1"}}, token)
    check("MCP initialize", s == 200, f"{dt:.2f}s")

    s, msg, _ = rpc("tools/list", {}, token)
    names = sorted(t["name"] for t in msg["result"]["tools"]) if s == 200 else []
    expected = sorted(["search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                       "place_order", "track_order", "cancel_order"])
    check("8 tools exposed with exact names", names == expected, ", ".join(names))

    s, res, err = tool("search_restaurants", {"city": "Bengaluru", "query": "dosa"}, token)
    rests = (res or {}).get("restaurants") or (res or {}).get("results") or []
    check("search_restaurants returns results", s == 200 and not err and len(rests) > 0, f"{len(rests)} results")

    s, res, err = tool("place_order", {"confirmation_id": "cf_does_not_exist"}, token)
    code = ((res or {}).get("error") or {}).get("code")
    check("place_order without valid confirmation is refused", err and code == "CONFIRMATION_INVALID", str(code))

    s, res, err = tool("view_cart", {}, token)
    check("view_cart works (empty cart)", s == 200 and not err)

    print()
    print("ALL PASSED" if not FAILS else f"{len(FAILS)} FAILED: {', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())