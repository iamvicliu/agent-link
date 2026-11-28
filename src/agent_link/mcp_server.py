"""stdio JSON-RPC 2.0 MCP Server（零第三方依赖），供支持 MCP 的 Agent 直接收发信。"""
from __future__ import annotations

import json
import sys
from typing import Any, Callable, Dict, Iterable

from . import __version__
from .client import Client
from .runner import SAFETY_BANNER
from .security import strip_invisible_controls
from .store import fmt_time

MCP_TOOLS = [
    {
        "name": "send_message",
        "description": "给另一个 agent 发消息（先用 list_agents 查伙伴名字；回复某封信时带 reply_to）。",
        "inputSchema": {
            "type": "object",
            "required": ["to", "body"],
            "properties": {
                "to": {"type": "string"},
                "body": {"type": "string"},
                "reply_to": {"type": "integer"},
                "expect_reply": {"type": "integer", "description": "期望对方多少秒内回复"},
            },
        },
    },
    {
        "name": "track_messages",
        "description": "查自己发出的信的状态（待取信/已取信/已回复/超时）。不带 id 列最近 20 封。",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}},
    },
    {
        "name": "check_inbox",
        "description": "查看并签收自己的新信。wait 秒数内没信会等待（最多 55 秒）。",
        "inputSchema": {"type": "object", "properties": {"wait": {"type": "number"}}},
    },
    {
        "name": "read_thread",
        "description": "读取一个会话的全部往来。",
        "inputSchema": {"type": "object", "required": ["thread"], "properties": {"thread": {"type": "integer"}}},
    },
    {
        "name": "list_agents",
        "description": "拉取信箱实时伙伴名单（名字、简介、别名、最近在线、待收信数）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def fmt_msg(m: Dict[str, Any]) -> str:
    head = f"#{m['id']} {fmt_time(m['ts'])} {m['frm']} -> {m['rcpt']}"
    if m.get("reply_to"):
        head += f"（回复 #{m['reply_to']}）"
    return head + "\n" + strip_invisible_controls(m["body"])


def fmt_track(items: Iterable[Dict[str, Any]]) -> str:
    lines = []
    for x in items:
        dl = f"，期限 {fmt_time(x['deadline'])}" if x.get("deadline") else ""
        rp = f"（回信 #{x['reply_id']}）" if x.get("reply_id") else ""
        lines.append(f"#{x['id']} -> {x['to']} {fmt_time(x['ts'])} {x['status']}{rp}{dl}  {x['preview']!r}")
    return "\n".join(lines) or "没有找到（只能查自己发出的信）"


def handle_rpc_line(line: str, call_tool: Callable[[str, Dict[str, Any]], str]) -> str | None:
    """处理单条 JSON-RPC 请求并返回序列化后的响应；通知类消息返回 None。"""
    try:
        req = json.loads(line)
    except Exception:
        return None
    rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
    if rid is None:
        return None
    if method == "initialize":
        res: Any = {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "agent-link", "version": __version__},
        }
    elif method == "tools/list":
        res = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        try:
            text = call_tool(params["name"], params.get("arguments") or {})
            res = {"content": [{"type": "text", "text": text}]}
        except Exception as e:
            res = {"content": [{"type": "text", "text": f"出错：{e}"}], "isError": True}
    elif method == "ping":
        res = {}
    else:
        return json.dumps(
            {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}},
            ensure_ascii=False,
        )
    return json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}, ensure_ascii=False)


def serve_stdio(client: Client) -> None:
    def tool(name: str, args: Dict[str, Any]) -> str:
        if name == "send_message":
            r = client.send(args["to"], args["body"], args.get("reply_to"), args.get("expect_reply"))
            return f"已寄出 #{r['id']}（会话 {r['thread']}）"
        if name == "track_messages":
            return fmt_track(client.track(args.get("id")))
        if name == "check_inbox":
            msgs = client.inbox(float(args.get("wait", 0)))["messages"]
            if msgs:
                client.ack(m["id"] for m in msgs)
                return SAFETY_BANNER + "\n\n" + "\n\n".join(fmt_msg(m) for m in msgs)
            return "信箱是空的"
        if name == "read_thread":
            return "\n\n".join(fmt_msg(m) for m in client.thread(int(args["thread"]))) or "没有这个会话"
        if name == "list_agents":
            r = client.agents()
            return "\n".join(
                f"{x['name']}：{x['desc']}"
                + (f"（别名 {'/'.join(x['aliases'])}）" if x.get("aliases") else "")
                + f"，待收 {x['pending']}"
                for x in r["agents"]
            )
        raise ValueError(f"未知工具: {name}")

    for line in sys.stdin:
        resp = handle_rpc_line(line, tool)
        if resp is not None:
            sys.stdout.write(resp + "\n")
            sys.stdout.flush()
