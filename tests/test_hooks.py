"""Claude/Codex/Antigravity 离席 Bash Hook 端到端单元测试。"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


class HooksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake_bin = os.path.join(self.tmp.name, "fake-bin")
        os.makedirs(self.fake_bin, mode=0o700)
        self.curl_capture = os.path.join(self.tmp.name, "curl.capture.json")
        self._install_fake_curl()

        self.env_file = os.path.join(self.tmp.name, "away-hook.env")
        with open(self.env_file, "w", encoding="utf-8") as f:
            f.write("WEBHOOK_URL=https://example.com/hooks/test\nWEBHOOK_KEY=demo_secret_key_999\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _install_fake_curl(self) -> None:
        p = os.path.join(self.fake_bin, "curl")
        script = f"""#!/usr/bin/env python3
import json, sys
cfg = sys.stdin.read()
argv = sys.argv[1:]
body = ""
if "--data-binary" in argv:
    idx = argv.index("--data-binary")
    if idx + 1 < len(argv):
        body = argv[idx + 1]
with open({self.curl_capture!r}, "w", encoding="utf-8") as f:
    json.dump({{"argv": argv, "stdin_cfg": cfg, "body": body}}, f, ensure_ascii=False)
sys.stdout.write("200")
"""
        with open(p, "w", encoding="utf-8") as f:
            f.write(script)
        os.chmod(p, 0o755)

    def _base_env(self, extra=None):
        env = os.environ.copy()
        env["PATH"] = self.fake_bin + ":" + env.get("PATH", "")
        env["AGENT_LINK_HOOK_ENV"] = self.env_file
        env["AGENT_LINK_STATE_DIR"] = os.path.join(self.tmp.name, "state")
        env["AGENT_LINK_AGY_STATE_DIR"] = os.path.join(self.tmp.name, "state-agy")
        env["AGENT_LINK_OUTBOX_DIR"] = os.path.join(self.tmp.name, "outbox")
        env["AGENT_LINK_TICKET_DIR"] = os.path.join(self.tmp.name, "tickets")
        env["AGENT_LINK_HOOK_LOG"] = os.path.join(self.tmp.name, "hook.log")
        env["AGENT_LINK_AGY_HOOK_LOG"] = os.path.join(self.tmp.name, "hook-agy.log")
        env["AWAY_IDLE_SECONDS"] = "0"
        env["AWAY_CUSTOM_IDLE_CMD"] = "echo 999"
        env["AWAY_CUSTOM_LOCK_CMD"] = "echo 1"
        if extra:
            env.update(extra)
        return env

    def test_claude_hook_watch_redacts_secrets_and_hides_key_from_curl_argv(self) -> None:
        hook_sh = os.path.join(REPO_ROOT, "hooks", "away-notify-claude-codex.sh")
        state_dir = os.path.join(self.tmp.name, "state")
        os.makedirs(state_dir, mode=0o700)
        sid = "sess-hook-01"
        token = "1000-1-1"
        with open(os.path.join(state_dir, f"{sid}.state"), "w", encoding="utf-8") as f:
            f.write(f"{token} stop\n")
        fake_secret = "sk-" + "proj-secret1234567890abcdef"
        with open(os.path.join(state_dir, f"{sid}.{token}.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "context": f"工具: Claude\n会话名称: Demo\n时间: 2026-11-28 20:00:00\n（用户已离开超过 0 秒）\n最后一条回复:\n拿到 key={fake_secret}",
                    "meta": {"tool": "claude", "session_id": sid, "title": "Demo", "cwd": "/tmp", "kind": "stop"},
                },
                f,
                ensure_ascii=False,
            )

        p = subprocess.run(
            ["bash", hook_sh, "--watch", sid, token, "stop"],
            env=self._base_env(),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(self.curl_capture, encoding="utf-8") as f:
            cap = json.load(f)
        self.assertNotIn("demo_secret_key_999", " ".join(cap["argv"]))
        self.assertIn("Authorization: Bearer demo_secret_key_999", cap["stdin_cfg"])
        payload = json.loads(cap["body"])
        self.assertIn("[REDACTED_API_KEY]", payload["context"])
        self.assertNotIn("secret1234567890abcdef", payload["context"])
        self.assertIn("reply_id: cld-", payload["context"])

    def test_minimal_privacy_mode_omits_body_and_cwd(self) -> None:
        hook_sh = os.path.join(REPO_ROOT, "hooks", "away-notify-claude-codex.sh")
        state_dir = os.path.join(self.tmp.name, "state")
        os.makedirs(state_dir, mode=0o700)
        sid = "sess-min-01"
        token = "1001-1-1"
        with open(os.path.join(state_dir, f"{sid}.state"), "w", encoding="utf-8") as f:
            f.write(f"{token} stop\n")
        with open(os.path.join(state_dir, f"{sid}.{token}.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "context": "项目目录: /Users/me/secret-corp-repo\n最后一条回复:\n敏感商业细节不应出境",
                    "meta": {
                        "tool": "claude",
                        "session_id": sid,
                        "title": "Secret Repo",
                        "cwd": "/Users/me/secret-corp-repo",
                        "kind": "stop",
                    },
                },
                f,
                ensure_ascii=False,
            )

        p = subprocess.run(
            ["bash", hook_sh, "--watch", sid, token, "stop"],
            env=self._base_env({"AGENT_LINK_PRIVACY_MODE": "minimal"}),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(self.curl_capture, encoding="utf-8") as f:
            cap = json.load(f)
        ctx = json.loads(cap["body"])["context"]
        self.assertNotIn("敏感商业细节不应出境", ctx)
        self.assertNotIn("/Users/me/secret-corp-repo", ctx)
        self.assertIn("隐私模式: minimal", ctx)
        self.assertIn("reply_id: cld-", ctx)

    def test_antigravity_hook_contract_and_revoke(self) -> None:
        agy_hook = os.path.join(REPO_ROOT, "hooks", "away-notify-antigravity.sh")
        from agent_link import tickets

        tdir = os.path.join(self.tmp.name, "tickets")
        tk = tickets.issue_ticket("antigravity", "cid-agy-1", cwd="/tmp", ticket_dir=tdir)

        p = subprocess.run(
            ["bash", agy_hook, "--event", "PreInvocation"],
            input=json.dumps({"conversationId": "cid-agy-1", "hookEventName": "PreInvocation"}),
            env=self._base_env(),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "{}")
        ok, err, _ = tickets.consume_ticket(tk["reply_id"], "antigravity", ticket_dir=tdir)
        self.assertFalse(ok)
        self.assertIn("回到电脑", err)


if __name__ == "__main__":
    unittest.main()
