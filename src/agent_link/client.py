"""agent-link 客户端：读取本机配置与 Token，执行 HTTPS/私网传输安全校验并禁重定向。"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Optional

from .security import build_safe_opener, validate_outbound_url

DEFAULT_CONF_DIR = os.path.expanduser(os.environ.get("AGENT_LINK_HOME", "~/.config/agent-link"))
DEFAULT_URL = "http://127.0.0.1:13439"


def resolve_conf_dir(conf_dir: Optional[str] = None) -> str:
    return os.path.expanduser(conf_dir or os.environ.get("AGENT_LINK_HOME") or DEFAULT_CONF_DIR)


class Client:
    def __init__(
        self,
        as_agent: Optional[str] = None,
        url: Optional[str] = None,
        token: Optional[str] = None,
        *,
        conf_dir: Optional[str] = None,
        allow_private_http: Optional[bool] = None,
        require_token: bool = True,
    ):
        self.conf_dir = resolve_conf_dir(conf_dir)
        raw_url = url or os.environ.get("AGENT_LINK_URL") or self._conf("url") or DEFAULT_URL
        if allow_private_http is None:
            env_flag = os.environ.get("AGENT_LINK_ALLOW_PRIVATE_HTTP", "").strip().lower()
            conf_flag = bool(self._conf("allow_private_http"))
            allow_private_http = env_flag in ("1", "true", "yes") or conf_flag
        self.allow_private_http = bool(allow_private_http)
        self.url = validate_outbound_url(
            raw_url,
            allow_private_http=self.allow_private_http,
            allow_private_ips=self.allow_private_http,
        ).rstrip("/")
        self.opener = build_safe_opener()
        self.token = token if token is not None else (os.environ.get("AGENT_LINK_TOKEN") or self._token(as_agent))
        if require_token and not self.token:
            raise SystemExit(f"找不到 token：请设置 AGENT_LINK_TOKEN，或将凭证写入 {self.conf_dir}/<agent>.token")

    def _conf(self, key: str) -> Any:
        p = os.path.join(self.conf_dir, "config.json")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f).get(key)
        return None

    def _token(self, agent: Optional[str]) -> Optional[str]:
        agent = agent or os.environ.get("AGENT_LINK_AS") or self._conf("default_agent")
        if not agent:
            return None
        name = str(agent).strip().lower()
        p = os.path.join(self.conf_dir, f"{name}.token")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
        return None

    def call(
        self,
        method: str,
        path: str,
        data: Optional[Dict[str, Any]] = None,
        timeout: float = 70,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(
            self.url + path,
            method=method,
            data=json.dumps(data, ensure_ascii=False).encode("utf-8") if data is not None else None,
            headers=headers,
        )
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", errors="replace") if e.fp else str(e.reason)
            raise RuntimeError(f"HTTP {e.code}: {msg}") from None

    def send(
        self,
        to: str,
        body: str,
        reply_to: Optional[int] = None,
        expect_reply: Optional[int] = None,
    ) -> Dict[str, Any]:
        d: Dict[str, Any] = {"to": to, "body": body, "reply_to": reply_to}
        if expect_reply:
            d["expect_reply"] = expect_reply
        return self.call("POST", "/send", d)

    def budget(self, peer: str) -> Dict[str, Any]:
        q = urllib.parse.quote(peer, safe="")
        return self.call("GET", f"/budget?peer={q}")

    def track(self, mid: Optional[int] = None) -> List[Dict[str, Any]]:
        return self.call("GET", "/track" + (f"?id={mid}" if mid else ""))["items"]

    def inbox(self, wait: float = 0) -> Dict[str, Any]:
        return self.call("GET", f"/inbox?wait={wait}", timeout=wait + 15)

    def ack(self, ids: Iterable[int], note: Optional[str] = None) -> Dict[str, Any]:
        d: Dict[str, Any] = {"ids": list(ids)}
        if note:
            d["note"] = note
        return self.call("POST", "/ack", d)

    def thread(self, tid: int) -> List[Dict[str, Any]]:
        return self.call("GET", f"/thread?id={tid}")["messages"]

    def agents(self) -> Dict[str, Any]:
        return self.call("GET", "/agents")

    def add_member_admin(
        self,
        name: str,
        desc: str,
        aliases: Optional[List[str]],
        admin_secret: str,
    ) -> Dict[str, Any]:
        return self.call(
            "POST",
            "/admin/add-member",
            {"name": name, "desc": desc, "aliases": aliases or []},
            timeout=20,
            extra_headers={"X-Admin": admin_secret},
        )
