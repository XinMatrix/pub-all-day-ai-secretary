"""S11: run the read-only archive MCP server inside the official MCP Python SDK client.

This is a real host-side integration check (initialize / list_tools / call_tool)
using the official ``mcp`` SDK's stdio client, not the hand-written client in
``test_mcp_archive.py``.  The server process is the repository's
``mcp_archive.py`` pointed at a caller-supplied dataset and owner.

The SDK is NOT vendored: install it in a private directory (for the local run:
``F:\\Android\\Secretary80-Lab\\mcpdeps``) and put it on PYTHONPATH.  No network
is used by the SDK stdio client; the dataset may be synthetic or an explicit
private export.

Usage:
    python -B -X utf8 phone/mcp_host_check.py --dataset <json> --owner <owner> [--query <text>]
Prints only counts/statuses, never record text.  Exit 0 when all checks pass.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


async def run(dataset, owner, query, audit=None):
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError:
        print("mcp SDK not installed (set PYTHONPATH to a private deps dir)")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = str(HERE) + os.pathsep + env.get("PYTHONPATH", "")
    args = ["-B", "-X", "utf8", str(HERE / "mcp_archive.py"), "--dataset", str(dataset), "--owner", owner]
    if audit:
        args += ["--audit", str(audit)]
    params = StdioServerParameters(command=sys.executable, args=args, env=env)
    report = {"initialize": False, "tools": [], "search_count": None, "read_ok": False, "foreign_refused": False}
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            report["initialize"] = bool(getattr(init, "server_info", None))
            tools = await session.list_tools()
            report["tools"] = sorted(t.name for t in tools.tools)
            if set(report["tools"]) != {"search_archive", "read_source", "describe_scope"}:
                raise AssertionError(f"unexpected tools: {report['tools']}")
            result = await session.call_tool("search_archive", {"query": query})
            payload = json.loads(result.content[0].text)
            report["search_count"] = payload.get("count")
            if payload.get("count"):
                rid = payload["hits"][0]["id"]
                read = await session.call_tool("read_source", {"id": rid})
                body = json.loads(read.content[0].text)
                report["read_ok"] = body.get("id") == rid and bool(body.get("recordText"))
                report["record_chars"] = len(body.get("recordText", ""))
                report["source_chars"] = len((body.get("source") or {}).get("text", ""))
            foreign = await session.call_tool("read_source", {"id": "memory-" + "b" * 32})
            report["foreign_refused"] = bool(foreign.is_error)
            scope = await session.call_tool("describe_scope", {})
            report["describe_scope_ok"] = not scope.is_error
    ok = report["initialize"] and report["foreign_refused"] and report["describe_scope_ok"]
    if report["search_count"]:
        ok = ok and report["read_ok"]
    report["ok"] = ok
    print(json.dumps(report, ensure_ascii=False))
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--query", default="火锅")
    parser.add_argument("--audit", type=Path, help="可选：服务端工具调用审计 JSONL 路径")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.dataset, args.owner, args.query, args.audit)))


if __name__ == "__main__":
    main()
