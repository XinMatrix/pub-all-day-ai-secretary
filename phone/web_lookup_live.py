"""Opt-in real-network smoke for ``web_answer.lookup`` (S8 real-world check).

Runs the *production* lookup path (DeepSeek search + chat summarizer + evidence
validation) on a few public, non-personal queries.  Requires:
  * ``--key-file`` pointing to a local file containing the API key (never commit);
  * network access to api.deepseek.com.
It prints only a JSON summary per query (kind / timings / lengths / counters),
never the answer text or sources.  No private archive/memory is touched.

This script is NOT part of the unit test suite (it costs tokens and needs the
network).  Run it manually when you want a real S8 smoke:

    python -B -X utf8 phone/web_lookup_live.py --key-file <private key file>
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import sys
import time
from pathlib import Path

QUERIES = ("长城有多长", "中国首都是哪里", "杭州西湖在哪里", "RTX 5070 价格", "今天 杭州 天气")


def counts(usage):
    if not isinstance(usage, dict):
        return (0, 0, 0, 0)
    return (
        int(usage.get("prompt_tokens") or 0),
        int(usage.get("completion_tokens") or 0),
        int(usage.get("prompt_cache_hit_tokens") or 0),
        int(usage.get("prompt_cache_miss_tokens") or 0),
    )


def classify(text):
    if "未通过核对" in text:
        return "unverified"
    if "没找到" in text:
        return "unknown"
    if "超时" in text:
        return "timeout"
    if "没搜到" in text:
        return "no_results"
    if "连不上" in text or "安全连接" in text:
        return "network_error"
    return "answered"


async def run(key, queries, *, deep=False, link=None):
    import aiohttp
    import web_answer as web

    rows = []
    targets = []
    for query in queries:
        targets.append(("web", web.Plan("web", query, deep=deep), query))
    if link:
        targets.append(("link", web.Plan("link", link), link))
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=80, connect=8)) as client:
        for mode, intent, query in targets:
            started = time.time()
            totals = collections.Counter()
            try:
                reply = await asyncio.wait_for(
                    web.lookup(client, key, intent, lambda *a: None, counts, totals), 70
                )
                text = reply.get("text", "")
                rows.append({
                    "query": query,
                    "mode": mode,
                    "deep": deep if mode == "web" else False,
                    "kind": classify(text),
                    "ms": int((time.time() - started) * 1000),
                    "text_len": len(text),
                    "sources_len": len(reply.get("sources", "")),
                    "web_search": totals.get("web_search", 0),
                    "web_fetch": totals.get("web_fetch", 0),
                })
            except Exception as exc:  # noqa: BLE001
                rows.append({"query": query, "mode": mode, "kind": "exception:" + type(exc).__name__,
                             "ms": int((time.time() - started) * 1000)})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--queries", nargs="*", default=list(QUERIES))
    parser.add_argument("--deep", action="store_true", help="deep search mode (expands up to two pages)")
    parser.add_argument("--link", help="also read one public https link (link mode)")
    args = parser.parse_args(argv)
    key = args.key_file.read_text(encoding="utf-8-sig").strip()
    if not key:
        print("empty key file")
        return 2
    rows = asyncio.run(run(key, args.queries, deep=args.deep, link=args.link))
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    kinds = collections.Counter(r["kind"] for r in rows)
    # "unknown" / "unverified" / "no_results" are honest abstentions, not a
    # failure of the smoke; only exceptions/timeouts/network errors are.
    bad = sum(v for k, v in kinds.items() if k.startswith("exception:") or k in ("timeout", "network_error"))
    print("summary", dict(kinds), "answered", kinds.get("answered", 0), "of", len(rows), "failures", bad)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
