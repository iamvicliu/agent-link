"""安全与脱敏模块单元测试。"""
from __future__ import annotations

import threading
import urllib.error
import urllib.request
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent_link import security


class _RedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", "http://127.0.0.1:9999/secret")
        self.end_headers()

    def log_message(self, fmt, *args):
        return


class SecurityTests(unittest.TestCase):
    def test_strip_invisible_controls(self) -> None:
        s = "hello\u200b\u202e\ufeff world\n第二行"
        self.assertEqual(security.strip_invisible_controls(s), "hello world\n第二行")

    def test_redact_secrets(self) -> None:
        sample = "\n".join([
            "openai=" + "sk" + "-proj-abcdefghijklmnopqrstuvwxyz1234",
            "gh=" + "ghp" + "_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
            "aws=" + "AKIA" + "IOSFODNN7EXAMPLE",
            "hdr=Authorization: Bearer super_secret_token_987654321",
            "-----BEGIN RSA " + "PRIVATE KEY-----\nabc\n-----END RSA " + "PRIVATE KEY-----",
        ])
        out = security.redact_secrets(sample)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz1234", out)
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", out)
        self.assertNotIn("IOSFODNN7EXAMPLE", out)
        self.assertNotIn("super_secret_token_987654321", out)
        self.assertNotIn("RSA PRIVATE", out)

    def test_validate_outbound_url_transport_rules(self) -> None:
        self.assertEqual(security.validate_outbound_url("https://example.com/hook"), "https://example.com/hook")
        self.assertEqual(security.validate_outbound_url("http://127.0.0.1:13439"), "http://127.0.0.1:13439")
        with self.assertRaises(ValueError):
            security.validate_outbound_url("http://sub.example.com/hook")
        with self.assertRaises(ValueError):
            security.validate_outbound_url("https://" + "169.254.169.254/latest/meta-data")
        self.assertEqual(
            security.validate_outbound_url("http://" + "100.64.0.5:13439", allow_private_http=True, allow_private_ips=True),
            "http://" + "100.64.0.5:13439",
        )

    def test_no_redirect_handler_blocks_302(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = "http://127.0.0.1:" + str(srv.server_port) + "/go"
            opener = security.build_safe_opener()
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(urllib.request.Request(url, method="GET"), timeout=3)
            self.assertEqual(ctx.exception.code, 302)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
