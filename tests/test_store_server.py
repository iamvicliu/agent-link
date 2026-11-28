"""Store、HTTP Server 与 stdio MCP Server 端到端单元测试。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import unittest

from agent_link import mcp_server, server, store as store_mod
from agent_link.client import Client


class StoreServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "mail.db")
        self.admin_secret = "adm_test_secret_12345"
        self.admin_sha = hashlib.sha256(self.admin_secret.encode()).hexdigest()

        self.store = store_mod.Store(self.db_path)
        self.tok_a = self.store.register_member("laptop-claude", "Claude Code", ["claude"])
        self.tok_b = self.store.register_member("laptop-codex", "Codex CLI", ["codex"])
        self.tok_c = self.store.register_member("bot-relay", "Mobile Relay Bot", [])

        from http.server import ThreadingHTTPServer

        self.srv = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            server.make_handler(self.store, {}, admin_sha256=self.admin_sha),
        )
        self.srv.daemon_threads = True
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.srv.server_port)

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.store.close()
        self.tmp.cleanup()

    def test_send_inbox_ack_thread_and_privacy_isolation(self) -> None:
        ca = Client(url=self.url, token=self.tok_a, conf_dir=self.tmp.name)
        cb = Client(url=self.url, token=self.tok_b, conf_dir=self.tmp.name)
        cc = Client(url=self.url, token=self.tok_c, conf_dir=self.tmp.name)

        sent = ca.send("codex", "请帮忙审查\u200b这段代码")
        self.assertEqual(sent["id"], 1)

        # 未参与会话的第三方 C 看不到 A<->B 会话
        self.assertEqual(cc.thread(sent["thread"]), [])

        # B 收件箱收到清洗后的消息，并可签收与追踪
        inbox_b = cb.inbox(0)["messages"]
        self.assertEqual(len(inbox_b), 1)
        self.assertEqual(inbox_b[0]["frm"], "laptop-claude")
        self.assertEqual(inbox_b[0]["body"], "请帮忙审查这段代码")
        self.assertEqual(cb.ack([inbox_b[0]["id"]])["acked"], 1)

        rep = cb.send("laptop-claude", "已审查完成", reply_to=inbox_b[0]["id"])
        self.assertEqual(rep["hops"], 1)
        trk = ca.track(sent["id"])
        self.assertEqual(trk[0]["status"], "已回复")

    def test_broadcast_rejected_and_admin_registration(self) -> None:
        ca = Client(url=self.url, token=self.tok_a, conf_dir=self.tmp.name)
        with self.assertRaises(RuntimeError):
            ca.send("all", "hi everyone")

        anon = Client(url=self.url, token="", require_token=False, conf_dir=self.tmp.name)
        with self.assertRaises(RuntimeError):
            anon.add_member_admin("new-bot", "New Bot", [], "wrong-secret")

        created = anon.add_member_admin("new-bot", "New Bot", ["nb"], self.admin_secret)
        self.assertTrue(created["token"].startswith("al_"))

    def test_mcp_stdio_rpc_flow(self) -> None:
        ca = Client(url=self.url, token=self.tok_a, conf_dir=self.tmp.name)
        cb = Client(url=self.url, token=self.tok_b, conf_dir=self.tmp.name)

        def call_tool(name, args):
            if name == "send_message":
                r = ca.send(args["to"], args["body"])
                return f"ok #{r['id']}"
            if name == "check_inbox":
                msgs = cb.inbox(0)["messages"]
                return str(len(msgs))
            return "unknown"

        init = json.loads(
            mcp_server.handle_rpc_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}), call_tool)
        )
        self.assertEqual(init["result"]["serverInfo"]["name"], "agent-link")

        listed = json.loads(
            mcp_server.handle_rpc_line(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}), call_tool)
        )
        tool_names = {t["name"] for t in listed["result"]["tools"]}
        self.assertEqual(tool_names, {"send_message", "track_messages", "check_inbox", "read_thread", "list_agents"})

        sent = json.loads(
            mcp_server.handle_rpc_line(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "send_message", "arguments": {"to": "laptop-codex", "body": "ping"}},
                    }
                ),
                call_tool,
            )
        )
        self.assertIn("ok #", sent["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
