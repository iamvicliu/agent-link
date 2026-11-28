"""Runner 适配器、会话锁代际、防 TOCTOU、Fail-Closed 与熔断单元测试。"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest

from agent_link import runner, security, tickets


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tdir = os.path.join(self.tmp.name, "tickets")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_fake_cli(self, name: str, script_body: str) -> str:
        p = os.path.join(self.tmp.name, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write("#!" + sys.executable + "\n" + script_body)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        return p

    def test_session_lock_table_generation_safety(self) -> None:
        locks = runner.SessionLockTable(stale_seconds=60.0)
        ok1, gen1 = locks.try_acquire(("claude", "s1"))
        self.assertTrue(ok1)
        ok2, _ = locks.try_acquire(("claude", "s1"))
        self.assertFalse(ok2)
        self.assertFalse(locks.release(("claude", "s1"), gen1 + 99))
        self.assertTrue(locks.release(("claude", "s1"), gen1))
        ok3, _ = locks.try_acquire(("claude", "s1"))
        self.assertTrue(ok3)

    def test_sender_whitelist_fail_closed_by_default(self) -> None:
        tk = tickets.issue_ticket("claude", "sid-1", cwd=self.tmp.name, ticket_dir=self.tdir)
        cfg = {"ticket_only": True, "ticket_resume": True, "ticket_dir": self.tdir}
        res = runner.wake_claude(cfg, "laptop-claude", {"frm": "stranger", "body": f"reply_id: {tk['reply_id']}\nhi"}, "")
        self.assertIn("拒收远程续聊", res)
        # 票据未被误核销
        ok, _, _ = tickets.consume_ticket(tk["reply_id"], "claude", ticket_dir=self.tdir)
        self.assertTrue(ok)

    def test_claude_ticket_resume_uses_stdin_strips_claudecode_and_issues_next(self) -> None:
        capture_path = os.path.join(self.tmp.name, "captured.json")
        fake_claude = self._make_fake_cli(
            "fake-claude",
            f"""
import json, os, sys
data = {{
    "argv": sys.argv[1:],
    "stdin": sys.stdin.read(),
    "claudecode": os.environ.get("CLAUDECODE"),
    "no_hook": os.environ.get("AGENT_LINK_NO_HOOK"),
}}
with open({capture_path!r}, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False)
print("已完成本地测试。")
""",
        )
        tk = tickets.issue_ticket(
            "claude",
            "sid-claude-9",
            title="Test Proj",
            cwd=self.tmp.name,
            allowed_senders=["bot-relay"],
            ticket_dir=self.tdir,
        )
        old_cc = os.environ.get("CLAUDECODE")
        os.environ["CLAUDECODE"] = "1"
        try:
            cfg = {
                "bin": fake_claude,
                "ticket_only": True,
                "ticket_resume": True,
                "ticket_allowed_senders": ["bot-relay"],
                "ticket_dir": self.tdir,
            }
            out = runner.wake_claude(
                cfg,
                "laptop-claude",
                {"frm": "bot-relay", "body": f"reply_id: {tk['reply_id']}\n继续跑测试"},
                "",
            )
        finally:
            if old_cc is None:
                os.environ.pop("CLAUDECODE", None)
            else:
                os.environ["CLAUDECODE"] = old_cc

        self.assertIn("已回复", out)
        self.assertIn("reply_id: cld-", out)
        with open(capture_path, encoding="utf-8") as f:
            cap = json.load(f)
        self.assertIn("--resume", cap["argv"])
        self.assertNotIn("继续跑测试", " ".join(cap["argv"]))
        self.assertIn("继续跑测试", cap["stdin"])
        self.assertIn("本机已核销一次性远程回复票据", cap["stdin"])
        self.assertIsNone(cap["claudecode"])
        self.assertEqual(cap["no_hook"], "1")

        # 普通无票消息在 ticket_only 下保持未读 KEEP
        self.assertEqual(runner.wake_claude(cfg, "laptop-claude", {"frm": "bot-relay", "body": "普通留言"}, "hi"), "KEEP")

    def test_codex_ticket_resume_uses_stdin(self) -> None:
        capture_path = os.path.join(self.tmp.name, "captured_codex.json")
        fake_codex = self._make_fake_cli(
            "fake-codex",
            f"""
import json, os, sys
argv = sys.argv[1:]
out_idx = argv.index("-o") + 1
with open(argv[out_idx], "w", encoding="utf-8") as f:
    f.write("Codex 处理完成")
with open({capture_path!r}, "w", encoding="utf-8") as f:
    json.dump({{"argv": argv, "stdin": sys.stdin.read()}}, f, ensure_ascii=False)
""",
        )
        tk = tickets.issue_ticket(
            "codex",
            "sid-cdx-1",
            cwd=self.tmp.name,
            allowed_senders=["bot-relay"],
            ticket_dir=self.tdir,
        )
        cfg = {
            "bin": fake_codex,
            "ticket_resume": True,
            "ticket_allowed_senders": ["bot-relay"],
            "ticket_dir": self.tdir,
        }
        out = runner.wake_codex(
            cfg,
            "laptop-codex",
            {"frm": "bot-relay", "body": f"reply_id: {tk['reply_id']}\n请补单元测试"},
            "",
        )
        self.assertIn("reply_id: cdx-", out)
        with open(capture_path, encoding="utf-8") as f:
            cap = json.load(f)
        self.assertEqual(cap["argv"][-1], "-")
        self.assertIn("请补单元测试", cap["stdin"])

    def test_lookup_agy_conversation_fail_closed_and_subagent_blocked(self) -> None:
        missing_db = os.path.join(self.tmp.name, "does_not_exist.db")
        ok, err, _ = runner.lookup_agy_conversation("c1", missing_db)
        self.assertFalse(ok)
        self.assertIn("Fail-Closed", err)

        db_path = os.path.join(self.tmp.name, "summaries.db")
        conn = sqlite3.connect(db_path)
        conn.execute(
            "create table conversation_summaries(conversation_id text primary key, title text, preview text, parent_conversation_id text, nesting_depth integer)"
        )
        conn.execute("insert into conversation_summaries values('main-1','Main Task','', '', 0)")
        conn.execute("insert into conversation_summaries values('sub-1','Child Task','', 'main-1', 1)")
        conn.commit()
        conn.close()

        ok_main, _, title = runner.lookup_agy_conversation("main-1", db_path)
        self.assertTrue(ok_main)
        self.assertEqual(title, "Main Task")

        ok_sub, err_sub, _ = runner.lookup_agy_conversation("sub-1", db_path)
        self.assertFalse(ok_sub)
        self.assertIn("子 Agent", err_sub)

        # 拒绝裸 conversation_id 注入
        res = runner.wake_agy(
            {"ticket_resume": True, "ticket_allowed_senders": ["bot-relay"]},
            "laptop-agy",
            {"frm": "bot-relay", "body": "conversation_id: 12345678-1234-1234-1234-1234567890ab\nhi"},
            "",
        )
        self.assertIn("安全策略拒绝", res)

    def test_webhook_circuit_breaker(self) -> None:
        cb = runner.WebhookCircuitBreaker(failure_threshold=2, cooldown_seconds=60.0)
        self.assertTrue(cb.allow("https://example.com/hook")[0])
        self.assertFalse(cb.record_failure("https://example.com/hook"))
        self.assertTrue(cb.record_failure("https://example.com/hook"))
        allowed, remain = cb.allow("https://example.com/hook")
        self.assertFalse(allowed)
        self.assertGreater(remain, 0)
        cb.record_success("https://example.com/hook")
        self.assertTrue(cb.allow("https://example.com/hook")[0])


if __name__ == "__main__":
    unittest.main()
