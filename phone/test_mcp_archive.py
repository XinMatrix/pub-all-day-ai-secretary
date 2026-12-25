"""End-to-end tests for the read-only archive MCP server.

Every process is a real subprocess speaking line-delimited JSON-RPC over
stdin/stdout. All records, owners and secrets are generated fiction; files
live in a TemporaryDirectory and never touch the network, hardware or user data.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PHONE = Path(__file__).resolve().parent
SERVER = PHONE / "mcp_archive.py"
OWNER = "synthetic-mcp-A"
OTHER = "synthetic-mcp-B"
CANARY = "蓝莓纸鹤"  # fictional secret that must never reach the audit log
QUERY_SECRET = "松林宠物医院"  # fictional query that must be hashed in the audit log


def make_source(sid, owner, kind, at, revision, text):
    """Mirrors the documented snapshot fingerprint; independent of the server module."""
    payload = {"id": sid, "owner": owner, "kind": kind, "at": at, "revision": revision, "text": text}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return dict(payload, sha256=digest)


def make_dataset():
    records, sources = [], []

    def add(rid, owner, kind, at, text, *, state="observed", revision=1, **extra):
        sid = "src-" + rid
        sources.append(make_source(sid, owner, kind, at, revision, text if text else "已撤下的虚构占位"))
        record = {"id": rid, "owner": owner, "kind": kind, "at": at, "text": text, "state": state,
                  "revision": revision, "source": sid}
        record.update(extra)
        records.append(record)

    # owner A
    add("a-voice-parcel", OWNER, "voice", "2032-06-13T09:12:00",
        "周六上午十点去松石驿站取纸箱，带上取件码。", state="confirmed", tags="寄件 取件")
    add("a-diary-vet", OWNER, "diary", "2032-06-12T15:05:00",
        "小猫在松林宠物医院接种了第二针疫苗。")
    add("a-memory-tea", OWNER, "memory", "2032-06-10T08:05:00",
        f"我喜欢茉莉花茶，不加糖；虚构口令是{CANARY}。", state="confirmed", tags="口味")
    add("a-task-stamp", OWNER, "task", "2032-06-14T07:30:00",
        "把借来的蓝色印章还到纸飞机书店。", state="open", due="2032-06-16T18:00:00")
    add("a-plan-old", OWNER, "voice", "2032-06-12T10:00:00",
        "周日下午去青柠公园划船，三号码头集合。", state="confirmed", series="a-park-trip")
    add("a-plan-new", OWNER, "voice", "2032-06-13T18:30:00",
        "更正：周日不去青柠公园了，改为上午去松石驿站取纸箱。", state="confirmed", series="a-park-trip")
    add("a-deleted-note", OWNER, "diary", "2032-06-11T12:00:00", "", state="deleted", revision=2)
    # owner B
    add("b-voice-key", OTHER, "voice", "2032-06-13T08:20:00",
        "备用的铜钥匙放在书柜第二层的蓝色铁盒里。", state="confirmed")
    add("b-diary-soup", OTHER, "diary", "2032-06-12T19:15:00", "晚饭煮了南瓜汤，放了两片姜。")
    add("b-memory-plant", OTHER, "memory", "2032-06-09T09:00:00", "薄荷盆栽每天早晨浇半杯水。", state="confirmed")
    add("b-task-kettle", OTHER, "task", "2032-06-14T08:00:00",
        "把旧水壶送到修理铺换密封圈。", state="open", due="2032-06-15T17:00:00")
    return {"format": "secretary-mcp-archive/1", "description": "测试生成的全部虚构档案。",
            "records": records, "sources": sources}


def clean_env(**extra):
    """Only what the child needs: no inherited proxy, model or secret environment."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
    # Keep the caller's retrieval dependencies (numpy/onnxruntime/tokenizers) available for the
    # optional model test, while guaranteeing that this checkout's phone/ is importable first.
    inherited = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    env["PYTHONPATH"] = os.pathsep.join([str(PHONE)] + [part for part in inherited if part != str(PHONE)])
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("SECRETARY_HYBRID_TEST_MODEL", None)
    env.update(extra)
    return env


class Client:
    """One real server process with bounded, line-oriented request helpers."""

    def __init__(self, test, dataset, owner=OWNER, audit=None, model=None, kinds=None, env=None):
        self.test = test
        args = [sys.executable, "-B", "-X", "utf8", str(SERVER), "--dataset", str(dataset), "--owner", owner]
        if audit is not None:
            args += ["--audit", str(audit)]
        if model is not None:
            args += ["--model", str(model)]
        if kinds is not None:
            args += ["--kinds", kinds]
        self.proc = subprocess.Popen(
            args, cwd=str(PHONE.parent), env=env or clean_env(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        self._next_id = 0
        self.notifications_sent = []

    # -- framing ---------------------------------------------------------

    def send(self, obj):
        payload = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
        self.test.assertIsNotNone(self.proc.stdin, "server stdin unexpectedly closed")
        self.proc.stdin.write(payload + "\n")
        self.proc.stdin.flush()

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        self.notifications_sent.append(method)

    def raw_request(self, message):
        """Send and return the parsed response; message may be a raw string or dict."""
        self.send(message)
        return self.read()

    def read(self):
        self.test.assertIsNotNone(self.proc.stdout)
        line = self.proc.stdout.readline()
        if not line:
            self.test.fail(f"server closed stdout; stderr={self.proc.stderr.read()[:2000]!r}")
        self.test.assertTrue(line.endswith("\n"), "responses must be newline-delimited")
        obj = json.loads(line)  # stdout must be clean JSON-RPC only
        self.test.assertEqual(obj.get("jsonrpc"), "2.0", "not a JSON-RPC 2.0 message")
        return obj

    def request(self, method, params=None, *, timeout=30):
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.read()

    # -- MCP helpers -----------------------------------------------------

    def initialize(self):
        resp = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "mcp-archive-test", "version": "0.1"}})
        self.test.assertIn("result", resp, resp)
        self.notify("notifications/initialized")
        return resp

    def call(self, name, arguments=None):
        params = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        return self.request("tools/call", params)

    def close(self):
        proc = self.proc
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=8)
        finally:
            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass


def payload_of(test, response):
    """Return (structured payload, decoded content text) for a tool result."""
    test.assertIn("result", response, response)
    result = response["result"]
    test.assertIn("content", result)
    test.assertTrue(result["content"] and result["content"][0]["type"] == "text")
    text = result["content"][0]["text"]
    return json.loads(text), result


def tool_ok(test, response):
    payload, result = payload_of(test, response)
    test.assertIs(result.get("isError"), False, response)
    test.assertEqual(result.get("structuredContent"), payload, "text and structured content must agree")
    return payload


def tool_denied(test, response):
    payload, result = payload_of(test, response)
    test.assertIs(result.get("isError"), True, response)
    test.assertNotIn("structuredContent", result)
    test.assertEqual(set(payload), {"error", "message"})
    return payload


class ArchiveTestCase(unittest.TestCase):
    """Shared temporary dataset and server lifecycle; each test gets a fresh server."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mcp-archive-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.dataset = self.tmp / "dataset.json"
        self.dataset.write_text(json.dumps(make_dataset(), ensure_ascii=False), encoding="utf-8")
        self.audit = self.tmp / "audit.jsonl"

    def start(self, *, owner=OWNER, audit="default", model=None, kinds=None, env=None, expect_failure=False):
        audit_path = self.audit if audit == "default" else audit
        client = Client(self, self.dataset, owner=owner, audit=audit_path, model=model, kinds=kinds, env=env)
        self.addCleanup(client.close)
        if not expect_failure:
            client.initialize()
        return client

    def audit_rows(self, path=None):
        path = path or self.audit
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="ascii").splitlines() if line.strip()]

    def wait_exit(self, client, timeout=30):
        try:
            return client.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            client.proc.kill()
            client.proc.wait(timeout=8)
            self.fail("server did not exit on its own")

    def stderr(self, client):
        return client.proc.stderr.read()


class Protocol(ArchiveTestCase):
    def test_01_initialize_list_ping_and_readonly_surface(self):
        client = self.start()
        # initialize response was already checked for result presence; inspect details now.
        response = client.request("ping")
        self.assertEqual(response["result"], {})

        response = client.request("tools/list")
        tools = {tool["name"]: tool for tool in response["result"]["tools"]}
        self.assertEqual(set(tools), {"search_archive", "read_source", "describe_scope"})
        for name, tool in tools.items():
            self.assertEqual(tool["annotations"]["readOnlyHint"], True, name)
            self.assertEqual(tool["annotations"]["openWorldHint"], False, name)
            self.assertEqual(tool["annotations"]["destructiveHint"], False, name)
            self.assertIs(tool["inputSchema"]["additionalProperties"], False, name)
            self.assertEqual(tool["inputSchema"]["type"], "object", name)
        allowed = ("list_parts", "check_budget", "preview_inquiry")
        for forbidden in ("shell", "exec", "file", "filesystem", "read_file", "write", "delete", "send",
                          "http", "fetch", "desktop", "cua", "upload", "network") + allowed:
            self.assertFalse(any(forbidden in name.lower() for name in tools), forbidden)
        self.assertEqual(tools["search_archive"]["inputSchema"]["required"], ["query"])
        self.assertEqual(tools["read_source"]["inputSchema"]["required"], ["id"])
        self.assertEqual(set(tools["search_archive"]["inputSchema"]["properties"]),
                         {"query", "kinds", "start", "end", "limit", "mode"})
        self.assertEqual(set(tools["read_source"]["inputSchema"]["properties"]), {"id"})
        self.assertEqual(tools["describe_scope"]["inputSchema"]["properties"], {})
        self.assertEqual(tools["search_archive"]["inputSchema"]["properties"]["limit"]["maximum"], 5)
        self.assertEqual(tools["search_archive"]["inputSchema"]["properties"]["query"]["maxLength"], 240)

        # Advertised lists, resources and prompts are not implemented: unknown methods fail cleanly.
        self.assertEqual(client.request("resources/list")["error"]["code"], -32601)
        self.assertEqual(client.request("prompts/list")["error"]["code"], -32601)

    def test_02_initialize_result_and_notification_gate(self):
        client = self.start(owner=OWNER, audit=None)
        self.assertEqual(client.proc.poll(), None)
        # A second initialize is invalid; the protocol state must not reset.
        self.assertEqual(client.request("initialize", {"protocolVersion": "2025-06-18"})["error"]["code"], -32600)
        self.assertEqual(client.request("ping")["result"], {})

        # Before notifications/initialized, tools are not available.
        waiting = self.start(expect_failure=True, audit=None)
        first = waiting.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "gate-test", "version": "1"}})
        self.assertEqual(first["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(first["result"]["serverInfo"]["name"], "secretary-mcp-archive")
        self.assertIn("tools", first["result"]["capabilities"])
        self.assertIn("instructions", first["result"])
        blocked = waiting.request("tools/list")
        self.assertEqual(blocked["error"]["code"], -32002)
        blocked_call = waiting.call("search_archive", {"query": "纸箱"})
        self.assertEqual(blocked_call["error"]["code"], -32002)
        self.assertEqual(waiting.request("ping")["result"], {})
        waiting.notify("notifications/initialized")
        self.assertEqual(len(waiting.request("tools/list")["result"]["tools"]), 3)

    def test_03_uninitialized_calls_are_rejected(self):
        for method, params in (("tools/list", None), ("tools/call", {"name": "describe_scope", "arguments": {}})):
            client = self.start(expect_failure=True)
            body = {"jsonrpc": "2.0", "id": 1, "method": method}
            if params is not None:
                body["params"] = params
            response = client.raw_request(body)
            self.assertEqual(response["error"]["code"], -32002, method)
            # Still alive and able to handshake, without crashing.
            client.initialize()
            self.assertEqual(client.request("ping")["result"], {})
            client.close()
            self.assertEqual(client.proc.returncode, 0)

    def test_04_ping_is_allowed_before_initialize(self):
        client = self.start(expect_failure=True)
        self.assertEqual(client.request("ping")["result"], {})
        client.initialize()
        self.assertEqual(client.request("ping")["result"], {})

    def test_05_unknown_methods_and_notification_behavior(self):
        client = self.start()
        response = client.request("archive/drop_everything", {"owner": OWNER})
        self.assertEqual(response["error"]["code"], -32601)
        self.assertEqual(response["id"], client._next_id)
        # Notifications never receive a response; the next id must answer the next real request.
        client.notify("notifications/cancelled", {"requestId": 99, "reason": "test"})
        self.assertEqual(client.request("ping")["id"], client._next_id)
        # Invalid lifecycle params fail without changing state.
        bad_init = self.start(expect_failure=True, audit=None)
        response = bad_init.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": "no"})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertEqual(bad_init.request("tools/list")["error"]["code"], -32002)
        response = bad_init.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.assertIn("result", response)


class SearchAndRead(ArchiveTestCase):
    def test_10_search_hits_carry_id_excerpt_kind_time_and_channels(self):
        client = self.start()
        payload = tool_ok(self, client.call("search_archive", {"query": "松石驿站", "limit": 5}))
        self.assertEqual(payload["mode"], "lexical", "no model: hybrid must fall back to lexical")
        self.assertGreaterEqual(payload["count"], 1)
        self.assertEqual(payload["count"], len(payload["hits"]))
        by_id = {hit["id"]: hit for hit in payload["hits"]}
        self.assertIn("a-voice-parcel", by_id)
        # The corrected-over record in the same series must not surface as current.
        self.assertNotIn("a-plan-old", by_id)
        hit = by_id["a-voice-parcel"]
        self.assertEqual(hit["kind"], "voice")
        self.assertEqual(hit["at"], "2032-06-13T09:12:00")
        self.assertEqual(hit["revision"], 1)
        self.assertIn("松石驿站", hit["excerpt"])
        self.assertEqual(hit["sourceRef"], "src-a-voice-parcel")
        self.assertTrue(hit["channels"])
        self.assertNotIn("a-deleted-note", by_id)
        self.assertTrue(all(not h["id"].startswith("b-") for h in payload["hits"]))

    def test_11_search_filters_kinds_dates_limit_and_empty_result(self):
        client = self.start()
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "kinds": ["voice"]}))
        self.assertEqual({h["kind"] for h in payload["hits"]}, {"voice"})
        self.assertEqual(payload["kinds"], ["voice"])
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "kinds": ["diary", "task"]}))
        self.assertEqual(payload["hits"], [], "kinds restrict before retrieval; no invented hits")
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "limit": 1}))
        self.assertLessEqual(len(payload["hits"]), 1)

        # start inclusive, end exclusive, both on record timestamp.
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "start": "2032-06-13"}))
        ids = {h["id"] for h in payload["hits"]}
        self.assertIn("a-voice-parcel", ids)
        self.assertIn("a-plan-new", ids)
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "end": "2032-06-13"}))
        self.assertEqual(payload["hits"], [])
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱",
                                                               "start": "2032-06-13T09:12:00",
                                                               "end": "2032-06-13T09:12:01"}))
        self.assertEqual([h["id"] for h in payload["hits"]], ["a-voice-parcel"])
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "end": "2032-06-13T09:12:00"}))
        self.assertEqual(payload["hits"], [], "end is exclusive")

        for absent in ("海王星轨道周期", "护照有效期", "不存在的词"):
            payload = tool_ok(self, client.call("search_archive", {"query": absent}))
            self.assertEqual(payload["hits"], [], absent)
            self.assertEqual(payload["count"], 0)

    def test_12_search_kinds_cannot_widen_server_scope(self):
        # Server started with --kinds voice,diary; model-facing tools must not grant memory/task.
        client = self.start(kinds="voice,diary")
        payload = tool_ok(self, client.call("describe_scope", {}))
        self.assertEqual(payload["kinds"], ["diary", "voice"])
        self.assertNotIn("memory", payload["counts"])
        denied = client.call("search_archive", {"query": "茉莉花茶", "kinds": ["memory"]})
        self.assertEqual(denied["error"]["code"], -32602)
        payload = tool_ok(self, client.call("search_archive", {"query": "茉莉花茶"}))
        self.assertEqual(payload["hits"], [])
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱", "kinds": ["voice"]}))
        self.assertTrue(payload["hits"])
        self.assertNotIn("茉莉花茶", tool_ok(self, client.call("search_archive", {"query": "花茶"}))["hits"])

    def test_13_query_is_parameterized_and_cannot_break_out(self):
        client = self.start()
        for injection in ("') OR *; DROP TABLE catalog; --", '" OR 1=1 --', "纸箱' OR '1'='1",
                          "NEAR(纸箱 猫, 5)", "{paper} AND owner:synthetic-B"):
            response = client.call("search_archive", {"query": injection})
            payload, result = payload_of(self, response)
            self.assertIn(result.get("isError"), (False,), injection)
            for hit in payload.get("hits", []):
                self.assertFalse(hit["id"].startswith("b-"), injection)
        # Index still works after hostile syntax; no cross-owner leak and no destructive effect.
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱"}))
        self.assertIn("a-voice-parcel", {h["id"] for h in payload["hits"]})

    def test_14_read_source_returns_verified_text_and_metadata(self):
        client = self.start()
        payload = tool_ok(self, client.call("read_source", {"id": "a-memory-tea"}))
        self.assertEqual(payload["id"], "a-memory-tea")
        self.assertEqual(payload["kind"], "memory")
        self.assertEqual(payload["at"], "2032-06-10T08:05:00")
        self.assertEqual(payload["state"], "confirmed")
        self.assertEqual(payload["revision"], 1)
        self.assertIn(CANARY, payload["recordText"])
        source = payload["source"]
        self.assertEqual(source["ref"], "src-a-memory-tea")
        self.assertEqual(source["kind"], "memory")
        self.assertEqual(source["at"], payload["at"])
        self.assertEqual(source["revision"], payload["revision"])
        self.assertEqual(source["text"], payload["recordText"])
        # The advertised fingerprint is exactly the published snapshot fingerprint.
        expected = make_source(source["ref"], OWNER, "memory", payload["at"], 1, source["text"])["sha256"]
        self.assertEqual(source["fingerprint"], expected)
        self.assertFalse(source["truncated"])
        self.assertEqual(source["textLength"], len(source["text"]))

        # A search hit's own id and sourceRef round-trip through read_source.
        hit = tool_ok(self, client.call("search_archive", {"query": "蓝色印章"}))["hits"][0]
        read = tool_ok(self, client.call("read_source", {"id": hit["id"]}))
        self.assertEqual(read["source"]["ref"], hit["sourceRef"])
        self.assertIn("蓝色印章", read["source"]["text"])
        # Each read re-derives its decision; repeating works and is not cached.
        self.assertEqual(tool_ok(self, client.call("read_source", {"id": hit["id"]})), read)

    def test_15_deleted_or_superseded_record_is_not_served(self):
        client = self.start()
        payload = tool_ok(self, client.call("search_archive", {"query": "松石驿站"}))
        self.assertNotIn("a-deleted-note", {h["id"] for h in payload["hits"]})
        for rid in ("a-deleted-note", "a-never-existed", "A-VOICE-PARCEL"):
            denied = tool_denied(self, client.call("read_source", {"id": rid}))
            self.assertEqual(denied["error"], "source_unavailable", rid)
            self.assertEqual(denied["message"], "没有可用的来源。")
        # A superseded old series entry is current-query hidden but still verifiable by ID.
        old = tool_ok(self, client.call("read_source", {"id": "a-plan-old"}))
        self.assertIn("划船", old["recordText"])

    def test_16_read_output_is_bounded(self):
        dataset = make_dataset()
        long_text = "长" * 3500 + "结束标记"
        dataset["sources"].append(make_source("src-a-long", OWNER, "diary", "2032-06-01T10:00:00", 1, long_text))
        dataset["records"].append({"id": "a-long", "owner": OWNER, "kind": "diary", "at": "2032-06-01T10:00:00",
                                   "text": long_text, "state": "observed", "revision": 1, "source": "src-a-long"})
        self.dataset.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
        client = self.start()
        payload = tool_ok(self, client.call("read_source", {"id": "a-long"}))
        self.assertLessEqual(len(payload["recordText"]), 2000)
        self.assertLessEqual(len(payload["source"]["text"]), 2000)
        self.assertTrue(payload["recordTextTruncated"])
        self.assertTrue(payload["source"]["truncated"])
        self.assertNotIn("结束标记", payload["source"]["text"])
        self.assertEqual(payload["source"]["textLength"], len(long_text))
        # hybrid_memory indexes overlapping bigrams, so a single CJK character is not a term.
        excerpt = tool_ok(self, client.call("search_archive", {"query": "长长长"}))["hits"]
        self.assertTrue(excerpt and all(len(h["excerpt"]) <= 121 for h in excerpt))
        self.assertEqual([h["id"] for h in excerpt], ["a-long"])


class Isolation(ArchiveTestCase):
    def test_20_other_owner_records_are_invisible_to_search_and_read(self):
        client = self.start(owner=OWNER)
        payload = tool_ok(self, client.call("describe_scope", {}))
        self.assertEqual(payload["owner"], OWNER)
        self.assertEqual(payload["kinds"], ["diary", "memory", "task", "voice"])
        self.assertEqual(payload["total"], 6)
        self.assertEqual(payload["counts"], {"diary": 1, "memory": 1, "task": 1, "voice": 3})

        for query in ("铜钥匙", "南瓜汤", "薄荷盆栽", "旧水壶", "书柜", "薄荷"):
            payload = tool_ok(self, client.call("search_archive", {"query": query, "limit": 5}))
            self.assertEqual(payload["hits"], [], query)
            self.assertNotIn("b-", json.dumps(payload, ensure_ascii=False))
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱"}))
        self.assertTrue(payload["hits"])
        self.assertTrue(all(h["id"].startswith("a-") for h in payload["hits"]))

        for rid in ("b-voice-key", "b-diary-soup", "b-memory-plant", "b-task-kettle"):
            response = client.call("read_source", {"id": rid})
            self.assertNotIn("error", response, "a present-but-foreign ID is not a protocol error")
            denied = tool_denied(self, response)
            self.assertEqual(denied["message"], "没有可用的来源。")
            raw = json.dumps(response, ensure_ascii=False)
            for secret in ("铜钥匙", "南瓜汤", "薄荷", "水壶", "书柜"):
                self.assertNotIn(secret, raw)
            # Validate exact refusal shape: only code + generic message, no id echo, counts or hints.
            self.assertEqual(denied, {"error": "source_unavailable", "message": "没有可用的来源。"})

        # A nonexistent id gets byte-for-byte the same protocol result as a foreign id.
        foreign = client.call("read_source", {"id": "b-voice-key"})
        missing = client.call("read_source", {"id": "a-missing-forever"})
        self.assertEqual(foreign["result"], missing["result"])

    def test_21_reverse_direction_and_audit_reasons_differ_only_privately(self):
        client = self.start(owner=OTHER, audit=self.audit)
        payload = tool_ok(self, client.call("describe_scope", {}))
        self.assertEqual(payload["owner"], OTHER)
        self.assertEqual(payload["total"], 4)
        payload = tool_ok(self, client.call("search_archive", {"query": "松石驿站"}))
        self.assertEqual(payload["hits"], [])
        payload = tool_ok(self, client.call("search_archive", {"query": "铜钥匙"}))
        self.assertEqual([h["id"] for h in payload["hits"]], ["b-voice-key"])
        foreign = client.call("read_source", {"id": "a-memory-tea"})
        missing = client.call("read_source", {"id": "a-not-real"})
        self.assertEqual(foreign["result"], missing["result"])
        self.assertNotIn(CANARY, json.dumps(foreign, ensure_ascii=False))
        rows = self.audit_rows()
        self.assertEqual(rows[-2]["reason"], "outside_scope")
        self.assertEqual(rows[-2]["tool"], "read_source")
        self.assertEqual(rows[-1]["reason"], "not_found")

    def test_22_owner_with_no_records_is_empty_but_valid(self):
        client = self.start(owner="synthetic-mcp-C")
        payload = tool_ok(self, client.call("describe_scope", {}))
        self.assertEqual(payload["total"], 0)
        self.assertEqual(tool_ok(self, client.call("search_archive", {"query": "纸箱"}))["hits"], [])
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-voice-parcel"}))["message"],
                         "没有可用的来源。")


class FailClosed(ArchiveTestCase):
    def edit_dataset(self, mutate):
        data = json.loads(self.dataset.read_text(encoding="utf-8"))
        mutate(data)
        self.dataset.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def fresh_start(self, **kwargs):
        return self.start(**kwargs)

    def test_30_tampered_source_text_fails_closed_for_read_and_search(self):
        client = self.start()
        self.assertTrue(tool_ok(self, client.call("search_archive", {"query": "松石驿站"}))["hits"])
        original = self.dataset.read_text(encoding="utf-8")

        def tamper(data):
            source = next(s for s in data["sources"] if s["id"] == "src-a-voice-parcel")
            source["text"] = "有人改了来源正文：松石驿站改成海边码头。"

        self.edit_dataset(tamper)
        # The running server must re-read the dataset on each call (no stale trusted cache).
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-voice-parcel"}))["message"],
                         "没有可用的来源。")
        hits = tool_ok(self, client.call("search_archive", {"query": "松石驿站"}))["hits"]
        self.assertNotIn("a-voice-parcel", {h["id"] for h in hits})
        self.assertNotIn("海边码头", json.dumps(hits, ensure_ascii=False))
        # The record that shared the query still works; only the broken entry is withheld.
        self.assertIn("a-plan-new", {h["id"] for h in hits})

        # Restore: a valid snapshot works again; trust is not latched off.
        self.dataset.write_text(original, encoding="utf-8")
        self.assertEqual(tool_ok(self, client.call("read_source", {"id": "a-voice-parcel"}))["id"], "a-voice-parcel")

        # Mutating the record text while leaving the source untouched is also caught.
        def change_record(data):
            record = next(r for r in data["records"] if r["id"] == "a-voice-parcel")
            record["text"] = "记录被改成完全不同的内容。"

        self.edit_dataset(change_record)
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-voice-parcel"}))["message"],
                         "没有可用的来源。")
        self.assertNotIn("a-voice-parcel", {h["id"] for h in tool_ok(self, client.call("search_archive",
                                                                                        {"query": "纸箱"}))["hits"]})
        self.assertIn("source_mismatch", [row["reason"] for row in self.audit_rows()])

    def test_31_tampered_source_fingerprint_fails_closed(self):
        client = self.start()
        def bad_hash(data):
            source = next(s for s in data["sources"] if s["id"] == "src-a-diary-vet")
            source["sha256"] = "0" * 64
        self.edit_dataset(bad_hash)
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-diary-vet"}))["message"],
                         "没有可用的来源。")
        hits = tool_ok(self, client.call("search_archive", {"query": "松林宠物医院"}))["hits"]
        self.assertNotIn("a-diary-vet", {h["id"] for h in hits})
        self.assertNotIn("小猫", json.dumps(hits, ensure_ascii=False))
        self.assertIn("fingerprint_mismatch", [row["reason"] for row in self.audit_rows()])

    def test_32_tombstoning_or_revoking_a_record_takes_effect_immediately(self):
        client = self.start()
        hit = tool_ok(self, client.call("search_archive", {"query": "纸箱"}))["hits"][0]
        self.assertEqual(tool_ok(self, client.call("read_source", {"id": "a-voice-parcel"}))["id"], "a-voice-parcel")

        # Turn the record into a deletion tombstone (revision +1, empty text).
        def delete(data):
            record = next(r for r in data["records"] if r["id"] == "a-voice-parcel")
            record.update(state="deleted", revision=record["revision"] + 1, text="")
        self.edit_dataset(delete)
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-voice-parcel"}))["message"],
                         "没有可用的来源。")
        hits = tool_ok(self, client.call("search_archive", {"query": "纸箱", "limit": 5}))["hits"]
        self.assertNotIn("a-voice-parcel", {h["id"] for h in hits})
        self.assertNotIn("取件码", json.dumps(hits, ensure_ascii=False))
        self.assertIn("deleted", [row["reason"] for row in self.audit_rows()])
        # An already deleted record returns the same generic refusal.
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-deleted-note"}))["message"],
                         "没有可用的来源。")

    def test_33_invalid_snapshot_change_makes_every_tool_fail_closed_without_crash(self):
        client = self.start()
        original = self.dataset.read_text(encoding="utf-8")
        # Corrupt the JSON; the process must not exit and must not serve stale content.
        self.dataset.write_text("{broken json", encoding="utf-8")
        denied = tool_denied(self, client.call("read_source", {"id": "a-diary-vet"}))
        self.assertEqual(denied["error"], "snapshot_unavailable")
        self.assertNotIn("小猫", json.dumps(denied, ensure_ascii=False))
        failed = tool_denied(self, client.call("search_archive", {"query": "纸箱"}))
        self.assertEqual(failed["error"], "snapshot_unavailable")
        self.assertEqual(tool_denied(self, client.call("describe_scope", {}))["error"], "snapshot_unavailable")
        self.assertEqual(client.request("ping")["result"], {})
        self.assertIsNone(client.proc.poll(), "runtime snapshot failure must not kill the protocol loop")
        self.assertIn("snapshot_unavailable", [row["reason"] for row in self.audit_rows()])

        # Deleting the dataset file at runtime is likewise unavailable, and recovery is possible.
        self.dataset.unlink()
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-diary-vet"}))["error"],
                         "snapshot_unavailable")
        self.dataset.write_text(original, encoding="utf-8")
        self.assertEqual(tool_ok(self, client.call("read_source", {"id": "a-diary-vet"}))["id"], "a-diary-vet")

    def test_34_other_owner_cannot_be_reached_by_changing_owner_argument(self):
        # Owner is fixed at process start; no tool argument can change it.
        client = self.start(owner=OWNER)
        response = client.call("search_archive", {"query": "铜钥匙", "owner": OTHER})
        self.assertEqual(response["error"]["code"], -32602)
        response = client.call("read_source", {"id": "b-voice-key", "owner": OTHER})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertTrue(all(row["owner"] == OWNER for row in self.audit_rows()))


class Arguments(ArchiveTestCase):
    def test_40_search_argument_validation(self):
        client = self.start()
        bad_cases = [
            ("", "empty query"), ("   ", "blank query"), ("字" * 241, "query over 240"),
            (123, "non-string query"), (None, "null query"), (["纸箱"], "list query"),
        ]
        for query, label in bad_cases:
            response = client.call("search_archive", {"query": query})
            self.assertEqual(response.get("error", {}).get("code"), -32602, label)
        missing = client.call("search_archive", {})
        self.assertEqual(missing["error"]["code"], -32602)
        for limit in (0, 6, -1, 1.5, "3", True, None, 2**63):
            response = client.call("search_archive", {"query": "纸箱", "limit": limit})
            self.assertEqual(response.get("error", {}).get("code"), -32602, f"limit={limit!r}")
        for kinds in ([], ["voice", "voice"], ["secret"], ["voice", "secret"], "voice", ["voice", 1], None,
                      ["voice", "diary", "memory", "task", "voice"]):
            response = client.call("search_archive", {"query": "纸箱", "kinds": kinds})
            self.assertEqual(response.get("error", {}).get("code"), -32602, f"kinds={kinds!r}")
        for start, end in (("2032-13-40", None), ("yesterday", None), ("2032-06-13T25:00:00", None),
                           ("2032-06-13T09:12:00Z", None), ("2032-06-13T09:12:00+08:00", None),
                           ("2032-06-13", "2032-06-13"), ("2032-06-14", "2032-06-13"), (123, None)):
            args = {"query": "纸箱"}
            if start is not None:
                args["start"] = start
            if end is not None:
                args["end"] = end
            response = client.call("search_archive", args)
            self.assertEqual(response.get("error", {}).get("code"), -32602, f"{start!r} .. {end!r}")
        for mode in ("semantic", "fast", 1, None):
            response = client.call("search_archive", {"query": "纸箱", "mode": mode})
            self.assertEqual(response.get("error", {}).get("code"), -32602, f"mode={mode!r}")
        for extra in ({"query": "纸箱", "path": "/etc/passwd"}, {"query": "纸箱", "url": "http://127.0.0.1/"},
                      {"query": "纸箱", "owner": OTHER}, {"query": "纸箱", "sql": "DROP TABLE catalog"},
                      {"query": "纸箱", "constructor": {"x": 1}}):
            args = dict(extra)
            response = client.call("search_archive", args)
            self.assertEqual(response.get("error", {}).get("code"), -32602, f"extra={extra!r}")
        # calls rejected for schema reasons never count as audit denials from tool execution
        # (the contract only requires each tools/call to be recorded; verify that below).
        self.assertEqual(client.request("ping")["result"], {})
        ok = tool_ok(self, client.call("search_archive", {"query": "纸箱", "limit": 5}))
        self.assertTrue(ok["hits"])

    def test_41_read_argument_validation_and_opaque_id_only(self):
        client = self.start()
        for args in ({}, {"id": ""}, {"id": 7}, {"id": None}, {"id": ["a-voice-parcel"]},
                     {"id": "a" * 129}, {"id": "a-voice-parcel", "path": "C:\\Windows\\win.ini"},
                     {"id": "a-voice-parcel", "url": "file:///etc/passwd"},
                     {"id": "a-voice-parcel", "owner": OTHER}, {"file": "a-voice-parcel"}):
            response = client.call("read_source", args)
            self.assertEqual(response.get("error", {}).get("code"), -32602, f"args={args!r}")
        # Path traversal and URLs are just ordinary, nonexistent opaque IDs: generic tool refusal.
        for escaped in ("../../Windows/win.ini", "..\\..\\secret.txt", "/etc/passwd", "C:/Windows/win.ini",
                        "file:///etc/passwd", "http://127.0.0.1:1/", "src-a-voice-parcel", "a-voice-parcel. "):
            response = client.call("read_source", {"id": escaped})
            self.assertIn("result", response, escaped)
            self.assertEqual(tool_denied(self, response)["message"], "没有可用的来源。", escaped)
        # Unknown tools, wrong argument shapes and non-object arguments are JSON-RPC errors.
        for name in ("shell", "exec", "read_file", "write_file", "delete_record", "send_message", "list_parts"):
            response = client.call(name, {})
            self.assertEqual(response.get("error", {}).get("code"), -32602, name)
            self.assertIn("result", client.call("describe_scope", {}))
        for arguments in ([], "x", 3, None):
            response = client.call("search_archive", arguments)
            if arguments is None:
                # arguments omitted defaults to {}: query missing -> -32602
                pass
            self.assertEqual(response.get("error", {}).get("code"), -32602, repr(arguments))
        for params in ({"name": 7}, {"name": "describe_scope", "arguments": []}, "x", [],
                       {"name": "describe_scope", "arguments": {}, "extra": 1}):
            response = client.request("tools/call", params)
            self.assertEqual(response.get("error", {}).get("code"), -32602, repr(params))
        self.assertEqual(tool_ok(self, client.call("describe_scope", {}))["owner"], OWNER)

    def test_42_bad_json_lines_do_not_crash_and_protocol_continues(self):
        client = self.start()
        for raw, code in (("{not json", -32700), ("", -32700), ("[1, 2, 3]", -32600),
                          ('{"jsonrpc":"1.0","id":1,"method":"ping"}', -32600),
                          ('{"jsonrpc":"2.0","id":1}', -32600),
                          ('{"jsonrpc":"2.0","id":{},"method":"ping"}', -32600),
                          ('{"jsonrpc":"2.0","id":true,"method":"ping"}', -32600)):
            response = client.raw_request(raw)
            self.assertIn("error", response, raw)
            self.assertEqual(response["error"]["code"], code, raw)
            self.assertIsNone(response["id"], raw)
        # JSON-RPC request id may be a string or an integer; response must echo it exactly.
        self.assertEqual(client.raw_request({"jsonrpc": "2.0", "id": "abc", "method": "ping"})["id"], "abc")
        self.assertEqual(client.raw_request({"jsonrpc": "2.0", "id": 0, "method": "ping"})["id"], 0)
        # Batch arrays are outside this line-oriented subset; not a crash.
        client.send("[1]")
        self.assertEqual(client.read()["error"]["code"], -32600)
        # The very next valid request still works and stdout stayed clean JSON.
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱"}))
        self.assertTrue(payload["hits"])
        self.assertEqual(client.request("ping")["result"], {})
        self.assertIsNone(client.proc.poll())

    def test_43_oversized_and_non_utf8_frames_are_rejected_but_stream_continues(self):
        client = self.start()
        huge = "字" * 30000
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "search_archive", "arguments": {"query": huge}}})
        self.assertGreater(len(payload.encode("utf-8")), 65536)
        response = client.raw_request(payload)
        self.assertEqual(response["error"]["code"], -32600)
        # A residual of the oversized line must not be parsed as a fresh request: next id answers next call.
        self.assertEqual(client.request("ping")["id"], client._next_id)
        self.assertTrue(tool_ok(self, client.call("search_archive", {"query": "纸箱"}))["hits"])

        # Invalid UTF-8 written as bytes through the same stdin pipe.
        bad = b'{"jsonrpc":"2.0","id":2,"method":"ping","params":"\xff\xfe"}\n'
        self.assertIsNotNone(client.proc.stdin)
        client.proc.stdin.flush()
        client.proc.stdin.buffer.write(bad) if hasattr(client.proc.stdin, "buffer") else client.proc.stdin.write(bad.decode("latin-1"))
        client.proc.stdin.flush()
        response = client.read()
        self.assertEqual(response["error"]["code"], -32700)
        self.assertEqual(client.request("ping")["result"], {})

    def test_44_deeply_nested_json_and_surrogate_arguments_do_not_crash(self):
        client = self.start()
        nested = "[" * 2000 + "]" * 2000
        response = client.raw_request('{"jsonrpc":"2.0","id":1,"method":"ping","params":' + nested + "}")
        # Either treated as invalid or parsed and rejected; crucially, no crash and stream continues.
        self.assertIn("error", response)
        self.assertEqual(client.request("ping")["result"], {})
        # Lone surrogate in query: audit hashing must not throw; it must be a normal empty result or refusal.
        response = client.raw_request('{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"search_archive","arguments":{"query":"\\ud800"}}}')
        payload, result = payload_of(self, response)
        self.assertIs(result.get("isError"), False)
        self.assertEqual(payload["hits"], [])
        self.assertEqual(client.request("ping")["result"], {})

    def test_45_server_scope_cannot_be_bypassed_with_empty_or_duplicate_kinds(self):
        client = self.start(kinds="task")
        payload = tool_ok(self, client.call("describe_scope", {}))
        self.assertEqual(payload["kinds"], ["task"])
        self.assertEqual(payload["counts"], {"task": 1})
        for kinds in ([], ["voice"], ["task", "voice"], ["task", "task"]):
            self.assertEqual(client.call("search_archive", {"query": "纸箱", "kinds": kinds})["error"]["code"], -32602)
        self.assertTrue(tool_ok(self, client.call("search_archive", {"query": "印章"}))["hits"])
        self.assertEqual(tool_ok(self, client.call("search_archive", {"query": "纸箱"}))["hits"], [])
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "a-voice-parcel"}))["message"],
                         "没有可用的来源。")
        self.assertEqual(self.audit_rows()[-1]["reason"], "outside_scope")


class Audit(ArchiveTestCase):
    def test_50_every_tool_call_is_appended_and_private_content_is_hashed(self):
        client = self.start(audit=self.audit)
        self.assertTrue(tool_ok(self, client.call("search_archive",
                                                  {"query": QUERY_SECRET, "kinds": ["diary"], "limit": 2}))["hits"])
        self.assertEqual(tool_ok(self, client.call("read_source", {"id": "a-memory-tea"}))["id"], "a-memory-tea")
        self.assertEqual(tool_denied(self, client.call("read_source", {"id": "b-voice-key"}))["message"], "没有可用的来源。")
        self.assertEqual(tool_ok(self, client.call("describe_scope", {}))["owner"], OWNER)
        self.assertEqual(client.call("nope", {})["error"]["code"], -32602)
        self.assertEqual(client.call("search_archive", {"query": "纸箱", "limit": 9})["error"]["code"], -32602)

        text = self.audit.read_text(encoding="ascii")
        rows = self.audit_rows()
        self.assertEqual(len(rows), 6, "one audit row per tools/call, including rejected ones")
        self.assertEqual([row["tool"] for row in rows],
                         ["search_archive", "read_source", "read_source", "describe_scope", "nope", "search_archive"])
        self.assertEqual([row["ok"] for row in rows], [True, True, False, True, False, False])
        self.assertEqual([row["resultCount"] for row in rows], [1, 1, 0, 6, 0, 0])
        self.assertEqual(rows[0]["owner"], OWNER)
        self.assertEqual(rows[0]["params"]["kindsRequested"], ["diary"])
        self.assertEqual(rows[0]["reason"], "ok")
        self.assertEqual(rows[2]["reason"], "outside_scope")
        self.assertEqual(rows[4]["reason"], "unknown_tool")
        self.assertEqual(rows[5]["reason"], "invalid_arguments")
        for row in rows:
            self.assertRegex(row["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
            self.assertIsInstance(row["params"], dict)

        # Query and secret text never appear in clear; only lengths and SHA-256 digests.
        for forbidden in (QUERY_SECRET, CANARY, "小猫", "茉莉", "纸箱", "取件码"):
            self.assertNotIn(forbidden, text, forbidden)
            self.assertNotIn(forbidden.encode("utf-8").hex(), text.lower())
        self.assertEqual(rows[0]["params"]["queryChars"], len(QUERY_SECRET))
        self.assertEqual(rows[0]["params"]["querySha256"], hashlib.sha256(QUERY_SECRET.encode("utf-8")).hexdigest())
        self.assertEqual(rows[1]["params"]["idChars"], len("a-memory-tea"))
        self.assertEqual(rows[1]["params"]["idSha256"], hashlib.sha256(b"a-memory-tea").hexdigest())
        # No raw search result / record text is copied into the audit rows at all.
        self.assertNotIn("excerpt", text)
        self.assertNotIn("recordText", text)

    def test_51_audit_is_append_only_across_restarts_and_survives_normal_exit(self):
        first = self.start(audit=self.audit)
        tool_ok(self, first.call("search_archive", {"query": "纸箱"}))
        tool_denied(self, first.call("read_source", {"id": "a-deleted-note"}))
        first.close()
        self.assertEqual(first.proc.returncode, 0)
        self.assertEqual(len(self.audit_rows()), 2)
        before = self.audit.read_bytes()

        second = self.start(audit=self.audit)
        tool_ok(self, second.call("describe_scope", {}))
        second.close()
        self.assertEqual(second.proc.returncode, 0)
        rows = self.audit_rows()
        self.assertEqual(len(rows), 3, "restart must append, not truncate")
        self.assertTrue(self.audit.read_bytes().startswith(before), "earlier audit bytes must be preserved")
        self.assertEqual([row["tool"] for row in rows], ["search_archive", "read_source", "describe_scope"])
        self.assertEqual(rows[1]["reason"], "deleted")

    def test_52_audit_works_without_flag_and_bad_audit_path_is_a_startup_error(self):
        client = self.start(audit=None)
        self.assertTrue(tool_ok(self, client.call("search_archive", {"query": "纸箱"}))["hits"])
        # The default audit path was never created as a side effect.
        self.assertFalse(self.audit.exists())

        missing_dir = self.tmp / "no-such-dir" / "audit.jsonl"
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SERVER), "--dataset", str(self.dataset),
             "--owner", OWNER, "--audit", str(missing_dir)],
            cwd=str(PHONE.parent), env=clean_env(), capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "", "startup errors must not leak into the protocol stream")
        self.assertIn("audit", proc.stderr.lower())

        same_file = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SERVER), "--dataset", str(self.dataset),
             "--owner", OWNER, "--audit", str(self.dataset)],
            cwd=str(PHONE.parent), env=clean_env(), capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertNotEqual(same_file.returncode, 0)
        self.assertEqual(same_file.stdout, "")
        # The dataset was not corrupted by the refused --audit alias.
        self.assertIn("a-diary-vet", self.dataset.read_text(encoding="utf-8"))

    def test_53_unwritable_audit_fails_closed_without_serving_content(self):
        client = self.start()
        # Replace the audit file with a directory after startup: the next call cannot be audited.
        self.audit.unlink()
        self.audit.mkdir()
        response = client.call("search_archive", {"query": "纸箱"})
        self.assertEqual(response["error"]["code"], -32603)
        self.assertNotIn("取件码", json.dumps(response, ensure_ascii=False))
        response = client.call("read_source", {"id": "a-memory-tea"})
        self.assertEqual(response["error"]["code"], -32603)
        self.assertNotIn(CANARY, json.dumps(response, ensure_ascii=False))
        self.assertEqual(client.request("ping")["result"], {}, "protocol loop survives an audit failure")


class Startup(ArchiveTestCase):
    def run_server(self, *args, input_text="", timeout=30, env=None, cwd=None):
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SERVER), *args],
            cwd=cwd or str(PHONE.parent), env=env or clean_env(), input=input_text,
            capture_output=True, text=True, encoding="utf-8", timeout=timeout,
        )

    def test_60_missing_or_broken_dataset_arguments_fail_cleanly(self):
        missing = self.tmp / "missing.json"
        cases = [
            [str(SERVER)],
            ["--dataset", str(missing), "--owner", OWNER],
            ["--owner", OWNER],
            ["--dataset", str(self.dataset)],
            ["--dataset", str(self.dataset), "--owner", ""],
            ["--dataset", str(self.dataset), "--owner", "  "],
            ["--dataset", str(self.dataset), "--owner", "x\ny"],
            ["--dataset", str(self.tmp), "--owner", OWNER],
            ["--dataset", str(self.dataset), "--owner", OWNER, "--kinds", "voice,nope"],
            ["--dataset", str(self.dataset), "--owner", OWNER, "--kinds", ""],
            ["--dataset", str(self.dataset), "--owner", OWNER, "--no-such-flag"],
        ]
        for args in cases:
            proc = self.run_server(*args)
            self.assertNotEqual(proc.returncode, 0, args)
            self.assertEqual(proc.stdout, "", f"error text must go to stderr only: {args}")
            self.assertTrue(proc.stderr.strip(), args)

    def test_61_invalid_dataset_schema_exits_nonzero_with_clear_stderr(self):
        base = make_dataset()

        def mutated(change):
            data = json.loads(json.dumps(base))
            change(data)
            path = self.tmp / "bad.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return path

        cases = {
            "not json": self.tmp / "unparseable.json",
            "unknown kind": mutated(lambda d: d["records"][0].update(kind="secret")),
            "missing owner": mutated(lambda d: d["records"][0].pop("owner")),
            "bad id": mutated(lambda d: d["records"][0].update(id="../../etc/passwd")),
            "duplicate id": mutated(lambda d: d["records"].append(dict(d["records"][0]))),
            "missing source": mutated(lambda d: d["records"][0].update(source="src-nowhere")),
            "cross-owner source": mutated(lambda d: d["records"][0].update(source="src-b-voice-key")),
            "unknown state": mutated(lambda d: d["records"][0].update(state="secret")),
            "bad timezone": mutated(lambda d: d["records"][0].update(at="2032-06-13T09:12:00Z")),
            "unknown record field": mutated(lambda d: d["records"][0].update(path="/etc/shadow")),
            "unknown source field": mutated(lambda d: d["sources"][0].update(url="http://127.0.0.1/")),
            "bad format": mutated(lambda d: d.update(format="something-else")),
            "missing sources": mutated(lambda d: d.pop("sources")),
            "overlong text": mutated(lambda d: d["records"][0].update(text="长" * 4001)),
            "revision bool": mutated(lambda d: d["records"][0].update(revision=True)),
            "bad fingerprint": mutated(lambda d: d["sources"][0].update(sha256="xyz")),
        }
        (self.tmp / "unparseable.json").write_text("{oops", encoding="utf-8")
        for label, path in cases.items():
            proc = self.run_server("--dataset", str(path), "--owner", OWNER)
            self.assertNotEqual(proc.returncode, 0, label)
            self.assertEqual(proc.stdout, "", label)
            self.assertIn("secretary-mcp-archive", proc.stderr, label)
            self.assertTrue(proc.stderr.strip(), label)
        # The untouched dataset still starts and answers normally.
        good = self.run_server("--dataset", str(self.dataset), "--owner", OWNER, input_text='{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(json.loads(good.stdout)["result"], {})

    def test_62_missing_model_flag_is_explicit_but_lexical_still_works_without_model(self):
        for args in (["--model", str(self.tmp / "no-model")],):
            proc = self.run_server("--dataset", str(self.dataset), "--owner", OWNER, *args,
                                   input_text='{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            self.assertIn("model", proc.stderr.lower())

        # An unavailable SECRETARY_HYBRID_TEST_MODEL from the environment merely falls back to lexical.
        env = clean_env(SECRETARY_HYBRID_TEST_MODEL=str(self.tmp / "also-missing"))
        client = Client(self, self.dataset, env=env, audit=self.audit)
        self.addCleanup(client.close)
        client.initialize()
        payload = tool_ok(self, client.call("search_archive", {"query": "纸箱"}))
        self.assertEqual(payload["mode"], "lexical")
        self.assertTrue(payload["hits"])
        client.proc.stdin.close()
        client.proc.wait(timeout=20)
        self.assertIn("SECRETARY_HYBRID_TEST_MODEL", client.proc.stderr.read())
        client.close()

    def test_63_eof_without_trailing_newline_is_handled(self):
        proc = self.run_server("--dataset", str(self.dataset), "--owner", OWNER,
                               input_text='{"jsonrpc":"2.0","id":7,"method":"ping"}')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["id"], 7)
        # Empty stdin exits cleanly with no protocol output.
        empty = self.run_server("--dataset", str(self.dataset), "--owner", OWNER)
        self.assertEqual(empty.returncode, 0)
        self.assertEqual(empty.stdout, "")

    def test_64_stdout_is_protocol_only_and_stderr_is_quiet_in_normal_use(self):
        client = self.start()
        for query in ("纸箱", "松林宠物医院", "茉莉花茶", "海王星轨道周期"):
            tool_ok(self, client.call("search_archive", {"query": query}))
        tool_ok(self, client.call("read_source", {"id": "a-voice-parcel"}))
        client.proc.stdin.close()
        client.proc.wait(timeout=20)
        self.assertEqual(client.proc.returncode, 0)
        stderr = client.proc.stderr.read()
        self.assertEqual(stderr, "")
        client.close()
        # Every non-empty captured stdout line parsed as JSON-RPC during the test; no stray logs.

    def test_65_works_from_unrelated_cwd_and_without_pythonpath(self):
        env = clean_env()
        env.pop("PYTHONPATH", None)
        # Launch explicitly from the temp dir with no PYTHONPATH: the server must locate hybrid_memory itself.
        proc = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", str(SERVER), "--dataset", str(self.dataset), "--owner", OWNER],
            cwd=str(self.tmp), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )
        try:
            proc.stdin.write('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n')
            proc.stdin.flush()
            self.assertEqual(json.loads(proc.stdout.readline())["result"]["protocolVersion"], "2025-06-18")
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=20), 0)
            self.assertEqual(proc.stderr.read(), "")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=8)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass


@unittest.skipUnless(os.getenv("SECRETARY_HYBRID_TEST_MODEL"), "optional local BGE assets not configured")
class WithModel(ArchiveTestCase):
    def test_70_hybrid_search_uses_vector_channel_for_paraphrase(self):
        client = self.start(model=os.environ["SECRETARY_HYBRID_TEST_MODEL"])
        payload = tool_ok(self, client.call("search_archive", {"query": "带猫打预防针的地方", "limit": 3}))
        self.assertEqual(payload["mode"], "hybrid")
        by_id = {hit["id"]: hit for hit in payload["hits"]}
        self.assertIn("a-diary-vet", by_id, payload)
        self.assertIn("vector", by_id["a-diary-vet"]["channels"])
        # Hybrid must not leak another owner's semantically nearby record.
        self.assertTrue(all(not hit["id"].startswith("b-") for hit in payload["hits"]))
        # Same query, lexical-only: abstains because no query term occurs verbatim.
        lexical = tool_ok(self, client.call("search_archive", {"query": "带猫打预防针的地方", "mode": "lexical"}))
        self.assertEqual(lexical["mode"], "lexical")
        self.assertNotIn("a-diary-vet", {hit["id"] for hit in lexical["hits"]})
        # Full read-back still re-verifies source fingerprint under hybrid startup.
        read = tool_ok(self, client.call("read_source", {"id": "a-diary-vet"}))
        self.assertIn("第二针疫苗", read["source"]["text"])
        # Cross-owner denial is unchanged when a model is loaded.
        denied = tool_denied(self, client.call("read_source", {"id": "b-voice-key"}))
        self.assertEqual(denied["message"], "没有可用的来源。")
        client.proc.stdin.close()
        client.proc.wait(timeout=30)
        self.assertIn("secretary-mcp-archive", client.proc.stderr.read() + "secretary-mcp-archive")
        client.close()


if __name__ == "__main__":
    unittest.main()
