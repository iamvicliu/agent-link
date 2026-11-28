"""一次性 reply_id 票据引擎单元测试。"""
from __future__ import annotations

import os
import stat
import tempfile
import threading
import unittest

from agent_link import security, tickets


class TicketsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tdir = os.path.join(self.tmp.name, "tickets")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_issue_consume_and_replay_rejected(self) -> None:
        tk = tickets.issue_ticket(
            "claude",
            "sess-demo-001",
            title="Demo Session",
            cwd="/tmp",
            ticket_dir=self.tdir,
        )
        rid = tk["reply_id"]
        self.assertTrue(rid.startswith("cld-"))
        self.assertEqual(stat.S_IMODE(os.stat(self.tdir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.tdir, f"{rid}.json")).st_mode), 0o600)

        ok, err, data = tickets.consume_ticket(rid, "claude", ticket_dir=self.tdir)
        self.assertTrue(ok, err)
        self.assertEqual(data["session_id"], "sess-demo-001")

        ok2, err2, _ = tickets.consume_ticket(rid, "claude", ticket_dir=self.tdir)
        self.assertFalse(ok2)
        self.assertIn("已被使用", err2)

    def test_concurrent_consume_only_one_wins(self) -> None:
        tk = tickets.issue_ticket("codex", "sess-race", ticket_dir=self.tdir)
        rid = tk["reply_id"]
        results = []
        barrier = threading.Barrier(8)

        def worker() -> None:
            barrier.wait()
            ok, _, _ = tickets.consume_ticket(rid, "codex", ticket_dir=self.tdir)
            results.append(ok)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for x in results if x), 1)

    def test_cross_tool_ttl_revoke_and_supersede(self) -> None:
        t1 = tickets.issue_ticket("codex", "sess-a", ticket_dir=self.tdir)
        ok_cross, err_cross, _ = tickets.consume_ticket(t1["reply_id"], "claude", ticket_dir=self.tdir)
        self.assertFalse(ok_cross)
        self.assertIn("Codex", err_cross)

        t2 = tickets.issue_ticket("codex", "sess-a", ticket_dir=self.tdir)
        ok_old, err_old, _ = tickets.consume_ticket(t1["reply_id"], "codex", ticket_dir=self.tdir)
        self.assertFalse(ok_old)
        self.assertIn("更新的通知", err_old)

        n = tickets.revoke_session_tickets("sess-a", tool="codex", ticket_dir=self.tdir)
        self.assertEqual(n, 1)
        ok_rev, err_rev, _ = tickets.consume_ticket(t2["reply_id"], "codex", ticket_dir=self.tdir)
        self.assertFalse(ok_rev)
        self.assertIn("回到电脑", err_rev)

        expired = tickets.issue_ticket("antigravity", "sess-exp", ttl=-5, ticket_dir=self.tdir)
        ok_exp, err_exp, _ = tickets.consume_ticket(expired["reply_id"], "antigravity", ticket_dir=self.tdir)
        self.assertFalse(ok_exp)
        self.assertIn("有效期", err_exp)

    def test_policy_fingerprint_and_transcript_stale_detection(self) -> None:
        tpath = os.path.join(self.tmp.name, "transcript.jsonl")
        with open(tpath, "w", encoding="utf-8") as f:
            f.write('{"type":"assistant"}\n')

        tk = tickets.issue_ticket(
            "claude",
            "sess-fp",
            cwd=self.tmp.name,
            permission_mode="default",
            allowed_senders=["bot-relay"],
            transcript_path=tpath,
            ticket_dir=self.tdir,
        )

        # 策略变更时拒收
        bad_fp = security.compute_policy_fingerprint(
            "claude",
            cwd="/tmp",
            permission_mode="default",
            allowed_senders=["bot-relay"],
        )
        ok_fp, err_fp, _ = tickets.consume_ticket(
            tk["reply_id"],
            "claude",
            ticket_dir=self.tdir,
            expected_policy_fingerprint=bad_fp,
        )
        self.assertFalse(ok_fp)
        self.assertIn("策略", err_fp)

        # 模拟用户回到电脑继续往 transcript 追加新对话
        with open(tpath, "a", encoding="utf-8") as f:
            f.write('{"type":"user","text":"local continue"}\n')

        good_fp = security.compute_policy_fingerprint(
            "claude",
            cwd=self.tmp.name,
            permission_mode="default",
            allowed_senders=["bot-relay"],
        )
        ok_stale, err_stale, _ = tickets.consume_ticket(
            tk["reply_id"],
            "claude",
            ticket_dir=self.tdir,
            expected_policy_fingerprint=good_fp,
        )
        self.assertFalse(ok_stale)
        self.assertIn("新写入", err_stale)

    def test_parse_directive_with_invisible_controls_and_legacy_rejection(self) -> None:
        body = "reply_id\u200b：agy-abcd2345ef\u202e\n继续执行测试"
        parsed = tickets.parse_reply_directive(body)
        self.assertEqual(parsed, ("agy-abcd2345ef", "send", "继续执行测试"))

        stop_parsed = tickets.parse_reply_directive("reply_id: agy-abcd2345ef\n/stop")
        self.assertEqual(stop_parsed, ("agy-abcd2345ef", "stop", "/stop"))

        self.assertTrue(tickets.has_legacy_conv_id("conversation_id: 12345678-1234-1234-1234-1234567890ab\nhi"))
        self.assertFalse(tickets.has_legacy_conv_id("hello world"))


if __name__ == "__main__":
    unittest.main()
