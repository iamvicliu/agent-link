"""HTTP 信箱服务端：基于 Python 标准库 ThreadingHTTPServer + SQLite + Bearer SHA-256 鉴权。"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

from .security import constant_time_equals
from .store import MAX_BODY, Store


def load_static_tokens(tokens_path: Optional[str]) -> tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
    """加载可选的静态 tokens.json，兼容 {sha256: agent} 或 {sha256: {name, desc, aliases}}。"""
    if not tokens_path or not os.path.isfile(tokens_path):
        return {}, {}
    with open(tokens_path, encoding="utf-8") as f:
        raw = json.load(f)
    token_map: Dict[str, str] = {}
    static_members: Dict[str, Dict[str, Any]] = {}
    for tok_hash, val in (raw or {}).items():
        if isinstance(val, dict):
            name = str(val.get("name") or "").strip().lower()
            if not name:
                continue
            token_map[str(tok_hash)] = name
            static_members[name] = {
                "desc": str(val.get("desc") or name),
                "aliases": list(val.get("aliases") or []),
                "tokhash": str(tok_hash),
            }
        else:
            name = str(val or "").strip().lower()
            if not name:
                continue
            token_map[str(tok_hash)] = name
            static_members.setdefault(name, {"desc": name, "aliases": [], "tokhash": str(tok_hash)})
    return token_map, static_members


def make_handler(store: Store, tokens: Dict[str, str], admin_sha256: Optional[str] = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "agent-link"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        def reply(self, code: int, obj: Any) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def who(self) -> Optional[str]:
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return None
            got_hash = hashlib.sha256(auth[7:].strip().encode("utf-8")).hexdigest()
            matched: Optional[str] = None
            # 全量恒定时间比对，避免 dict 查找或提前返回暴露侧信道
            for expected_hash, agent_name in tokens.items():
                if constant_time_equals(got_hash, expected_hash):
                    matched = agent_name
            for m_name, m_info in store.members().items():
                if constant_time_equals(got_hash, str(m_info.get("tokhash") or "")):
                    matched = m_name
            return matched

        def body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > MAX_BODY * 4:
                raise ValueError("请求体为空或超过允许大小")
            return json.loads(self.rfile.read(n) or b"{}")

        def route(self, method: str) -> None:
            u = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/healthz":
                return self.reply(200, {"ok": True})
            if method == "POST" and u.path == "/admin/add-member":
                want = admin_sha256 if admin_sha256 is not None else os.environ.get("AGENT_LINK_ADMIN_SHA256", "")
                got = hashlib.sha256(self.headers.get("X-Admin", "").encode("utf-8")).hexdigest()
                if not want or not constant_time_equals(want, got):
                    return self.reply(403, {"error": "forbidden"})
                try:
                    d = self.body()
                    tok = store.register_member(
                        d.get("name"),
                        d.get("desc"),
                        d.get("aliases") or [],
                    )
                    return self.reply(200, {"token": tok})
                except (ValueError, KeyError, json.JSONDecodeError) as e:
                    return self.reply(400, {"error": str(e)})

            me = self.who()
            if not me:
                return self.reply(401, {"error": "unauthorized"})
            try:
                if method == "POST" and u.path == "/send":
                    d = self.body()
                    text = str(d.get("body", "")).strip()
                    if not text or len(text) > MAX_BODY:
                        raise ValueError("正文为空或过长")
                    rt = int(d["reply_to"]) if d.get("reply_to") else None
                    er = max(60, min(int(d["expect_reply"]), 7 * 86400)) if d.get("expect_reply") else None
                    rcpt = store.resolve(d.get("to"))
                    # frm 强制取自服务端鉴权结果，防止客户端伪造发件人
                    return self.reply(200, store.send(me, rcpt, text, rt, er))
                if method == "GET" and u.path == "/budget":
                    return self.reply(200, store.budget(me, store.resolve(qs.get("peer", ""))))
                if method == "GET" and u.path == "/track":
                    return self.reply(200, {"items": store.track(me, int(qs["id"]) if qs.get("id") else None)})
                if method == "GET" and u.path == "/inbox":
                    return self.reply(200, {"me": me, "messages": store.inbox(me, float(qs.get("wait", 0)))})
                if method == "POST" and u.path == "/ack":
                    d = self.body()
                    ids = [int(i) for i in d.get("ids", [])]
                    return self.reply(200, {"acked": store.ack(me, ids, d.get("note")) if ids else 0})
                if method == "GET" and u.path == "/thread":
                    return self.reply(200, {"messages": store.thread(me, int(qs["id"]))})
                if method == "GET" and u.path == "/agents":
                    return self.reply(200, {"me": me, "agents": store.agents()})
                return self.reply(404, {"error": "not found"})
            except (ValueError, KeyError, json.JSONDecodeError) as e:
                return self.reply(400, {"error": str(e)})

        def do_GET(self) -> None:
            self.route("GET")

        def do_POST(self) -> None:
            self.route("POST")

    return Handler


def serve(
    db_path: str,
    *,
    host: str = "127.0.0.1",
    port: int = 13439,
    tokens_path: Optional[str] = None,
    admin_sha256: Optional[str] = None,
) -> ThreadingHTTPServer:
    token_map, static_members = load_static_tokens(tokens_path)
    store = Store(db_path, static_members=static_members)
    srv = ThreadingHTTPServer((host, port), make_handler(store, token_map, admin_sha256=admin_sha256))
    srv.daemon_threads = True
    return srv
