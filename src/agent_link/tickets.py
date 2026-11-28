"""一次性远程续聊票据（reply_id）引擎，零第三方依赖（Python 3.9+）。

核心安全不变量：
1. 每次仅在真实发送离席通知（或续聊回执）时签发高熵一次性随机票据。
2. 票据强绑定 (tool, session_id, cwd, policy_fingerprint) 与 transcript 快照。
3. 目录权限强制 0700，票据文件原子写入 0600，签发/核销/作废全程加 fcntl.flock 文件锁。
4. 用户回到电脑发起新一轮交互或同类会话产生新通知时，自动作废未使用的旧票。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import secrets
import sys
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Optional, Tuple

from .security import compute_policy_fingerprint, redact_secrets, strip_invisible_controls

DEFAULT_TICKET_DIR = os.path.expanduser(
    os.environ.get("AGENT_LINK_TICKET_DIR", "~/.config/agent-link/reply-tickets")
)
DEFAULT_TTL = int(os.environ.get("AGENT_LINK_TICKET_TTL", "43200"))  # 12 小时
CLEANUP_AGE_SECONDS = 72 * 3600

TOOL_META = {
    "antigravity": {"prefix": "agy", "default_agent": "laptop-agy", "label": "Antigravity"},
    "agy": {"prefix": "agy", "default_agent": "laptop-agy", "label": "Antigravity"},
    "codex": {"prefix": "cdx", "default_agent": "laptop-codex", "label": "Codex"},
    "claude": {"prefix": "cld", "default_agent": "laptop-claude", "label": "Claude"},
}

REPLY_ID_RE = re.compile(r"^(?:agy|cdx|cld)-[a-z0-9]{8,24}$")
REPLY_LINE_RE = re.compile(
    r"^(?:reply_id|ticket_id|ticket)\s*[:：]\s*((?:agy|cdx|cld)-[a-z0-9]{8,24})\s*$",
    re.IGNORECASE,
)
ACTION_LINE_RE = re.compile(r"^(?:action|agy_action)\s*[:：]\s*(send|stop)\s*$", re.IGNORECASE)
LEGACY_CONV_LINE_RE = re.compile(
    r"^(?:conversation_id|session_id|agy_conv|conv_id)\s*[:：]\s*[0-9a-fA-F-]{8,64}\s*$",
    re.IGNORECASE,
)

# 去掉容易看混的 0/o/1/l/i
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def normalize_tool(tool: str) -> str:
    key = str(tool or "").strip().lower()
    if key in ("agy", "antigravity"):
        return "antigravity"
    if key in ("codex", "cdx"):
        return "codex"
    if key in ("claude", "cld"):
        return "claude"
    raise ValueError(f"不支持的工具类型: {tool!r}")


def _resolve_dir(ticket_dir: Optional[str] = None) -> str:
    return os.path.expanduser(ticket_dir or DEFAULT_TICKET_DIR)


@contextmanager
def _locked_dir(ticket_dir: Optional[str] = None):
    tdir = _resolve_dir(ticket_dir)
    os.makedirs(tdir, mode=0o700, exist_ok=True)
    try:
        os.chmod(tdir, 0o700)
    except OSError:
        pass
    lock_path = os.path.join(tdir, ".tickets.lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield tdir
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _write_json_atomic(path: str, obj: Dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    tmp_path = os.path.join(parent, f".tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _read_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def snapshot_transcript(transcript_path: Optional[str]) -> Optional[Dict[str, Any]]:
    """记录签发时刻会话 transcript 的 (mtime_ns, size)，用于核销前检测本机是否已有新对话。"""
    raw = str(transcript_path or "").strip()
    if not raw:
        return None
    expanded = os.path.expanduser(raw)
    try:
        real = os.path.realpath(expanded)
    except OSError:
        real = expanded
    if not os.path.isfile(real):
        return None
    try:
        st = os.stat(real)
        return {"path": real, "mtime_ns": int(st.st_mtime_ns), "size": int(st.st_size)}
    except OSError:
        return None


def _cleanup_old_unlocked(tdir: str, now: int) -> None:
    for name in os.listdir(tdir):
        if not name.endswith(".json") or name.startswith("."):
            continue
        p = os.path.join(tdir, name)
        try:
            st = os.stat(p)
            if now - st.st_mtime > CLEANUP_AGE_SECONDS:
                os.unlink(p)
        except OSError:
            continue


def _revoke_unlocked(
    tdir: str,
    session_id: str,
    tool: Optional[str] = None,
    reason: str = "user_resumed",
    now: Optional[int] = None,
) -> int:
    if not session_id:
        return 0
    now = int(now or time.time())
    norm_tool = normalize_tool(tool) if tool else None
    count = 0
    for name in os.listdir(tdir):
        if not name.endswith(".json") or name.startswith("."):
            continue
        p = os.path.join(tdir, name)
        try:
            data = _read_json(p)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("used") or data.get("revoked"):
            continue
        if str(data.get("session_id") or "") != str(session_id):
            continue
        if norm_tool and str(data.get("tool") or "") != norm_tool:
            continue
        data["revoked"] = True
        data["revoked_reason"] = reason
        data["revoked_at"] = now
        _write_json_atomic(p, data)
        count += 1
    return count


def issue_ticket(
    tool: str,
    session_id: str,
    title: str = "",
    cwd: str = "",
    kind: str = "stop",
    ttl: Optional[int] = None,
    ticket_dir: Optional[str] = None,
    permission_mode: str = "",
    allowed_senders: Optional[Iterable[str]] = None,
    transcript_path: Optional[str] = None,
) -> Dict[str, Any]:
    """签发一张绑定上下文策略指纹与会话文件快照的一次性 reply_id 票据。"""
    norm_tool = normalize_tool(tool)
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id 不能为空")
    ttl_secs = int(ttl if ttl is not None else DEFAULT_TTL)
    prefix = TOOL_META[norm_tool]["prefix"]
    now = int(time.time())
    fp = compute_policy_fingerprint(
        norm_tool,
        cwd=cwd,
        permission_mode=permission_mode,
        allowed_senders=allowed_senders,
    )
    snap = snapshot_transcript(transcript_path)

    with _locked_dir(ticket_dir) as tdir:
        _cleanup_old_unlocked(tdir, now)
        _revoke_unlocked(tdir, sid, tool=norm_tool, reason="superseded_by_new_notification", now=now)
        for _ in range(12):
            rand_part = "".join(secrets.choice(_ALPHABET) for _ in range(10))
            rid = f"{prefix}-{rand_part}"
            p = os.path.join(tdir, f"{rid}.json")
            if not os.path.exists(p):
                break
        else:
            raise RuntimeError("生成唯一 reply_id 失败")
        ticket: Dict[str, Any] = {
            "reply_id": rid,
            "tool": norm_tool,
            "session_id": sid,
            "title": str(title or "").strip(),
            "cwd": str(cwd or "").strip(),
            "kind": str(kind or "stop").strip(),
            "policy_fingerprint": fp,
            "created_at": now,
            "expires_at": now + ttl_secs,
            "used": False,
            "revoked": False,
        }
        if snap is not None:
            ticket["transcript_snapshot"] = snap
        _write_json_atomic(p, ticket)
        return ticket


def peek_ticket(reply_id: str, ticket_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """只读查看票据元数据（用于在加会话锁前定位 session_id，不做核销）。"""
    rid = str(reply_id or "").strip().lower()
    if not REPLY_ID_RE.match(rid):
        return None
    with _locked_dir(ticket_dir) as tdir:
        p = os.path.join(tdir, f"{rid}.json")
        if not os.path.isfile(p):
            return None
        try:
            data = _read_json(p)
        except Exception:
            return None
        return data if isinstance(data, dict) else None


def revoke_session_tickets(
    session_id: str,
    tool: Optional[str] = None,
    reason: str = "user_resumed",
    ticket_dir: Optional[str] = None,
) -> int:
    sid = str(session_id or "").strip()
    if not sid:
        return 0
    with _locked_dir(ticket_dir) as tdir:
        return _revoke_unlocked(tdir, sid, tool=tool, reason=reason, now=int(time.time()))


def consume_ticket(
    reply_id: str,
    expected_tool: str,
    ticket_dir: Optional[str] = None,
    *,
    expected_policy_fingerprint: Optional[str] = None,
    check_transcript: bool = True,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """加锁原子校验并核销一次性票据；成功后绝不可再次使用。"""
    rid = str(reply_id or "").strip().lower()
    if not REPLY_ID_RE.match(rid):
        return False, "reply_id 格式无效", None
    norm_tool = normalize_tool(expected_tool)
    now = int(time.time())

    with _locked_dir(ticket_dir) as tdir:
        p = os.path.join(tdir, f"{rid}.json")
        if not os.path.isfile(p):
            return False, "该 reply_id 不存在或已被清理", None
        try:
            data = _read_json(p)
        except Exception as e:
            return False, f"读取票据失败: {e}", None
        if not isinstance(data, dict):
            return False, "票据内容损坏", None
        if str(data.get("tool") or "") != norm_tool:
            actual_label = TOOL_META.get(str(data.get("tool") or ""), {}).get("label", data.get("tool"))
            expected_label = TOOL_META[norm_tool]["label"]
            return False, f"该 reply_id 属于 {actual_label}，不能用于 {expected_label}", None
        if data.get("revoked"):
            reason = str(data.get("revoked_reason") or "")
            if reason == "user_resumed":
                return False, "用户已回到电脑继续操作，原通知票据已自动作废", None
            if reason == "superseded_by_new_notification":
                return False, "该会话已发出更新的通知，请使用最新 reply_id 回复", None
            if reason == "stale_local_activity":
                return False, "检测到本机该会话已有新写入，原票据已自动失效以防对话冲突", None
            return False, f"该 reply_id 已作废（{reason or 'revoked'}）", None
        if data.get("used"):
            return False, "该 reply_id 已被使用过（单次有效，如需再次操作请等新通知）", None
        if now > int(data.get("expires_at") or 0):
            return False, "该 reply_id 已超过有效期", None

        # 策略指纹校验：防止工作目录/权限级别/允许发件人变更后越权沿用旧票
        if expected_policy_fingerprint and data.get("policy_fingerprint"):
            if str(data["policy_fingerprint"]) != str(expected_policy_fingerprint):
                return False, "会话运行策略（目录、权限或发件人列表）已变化，原票据已拒绝", None

        # 本机会话文件变更兜底检查：防止用户回桌继续对话后，手机误触旧消息注入冲突
        snap = data.get("transcript_snapshot")
        if check_transcript and isinstance(snap, dict) and snap.get("path"):
            tpath = str(snap["path"])
            if os.path.isfile(tpath):
                try:
                    st = os.stat(tpath)
                    if int(st.st_mtime_ns) != int(snap.get("mtime_ns") or 0) or int(st.st_size) != int(snap.get("size") or 0):
                        data["revoked"] = True
                        data["revoked_reason"] = "stale_local_activity"
                        data["revoked_at"] = now
                        _write_json_atomic(p, data)
                        return False, "检测到本机该会话已有新写入，原票据已自动失效以防对话冲突", None
                except OSError:
                    pass

        data["used"] = True
        data["used_at"] = now
        _write_json_atomic(p, data)
        return True, "", data


def parse_reply_directive(body: str) -> Optional[Tuple[str, str, str]]:
    """检查正文前 10 行是否带 reply_id 与可选 action；命中返回 (reply_id, action, reply_text)。"""
    cleaned = strip_invisible_controls(body)
    if not isinstance(cleaned, str) or not cleaned.strip():
        return None
    lines = cleaned.splitlines()
    reply_id = ""
    action = "send"
    drop_idx = set()
    for idx, line in enumerate(lines[:10]):
        stripped = line.strip()
        m_rid = REPLY_LINE_RE.match(stripped)
        if m_rid and not reply_id:
            reply_id = m_rid.group(1).lower()
            drop_idx.add(idx)
            continue
        m_act = ACTION_LINE_RE.match(stripped)
        if m_act:
            action = m_act.group(1).lower()
            drop_idx.add(idx)
    if not reply_id:
        return None
    reply_text = "\n".join(line for i, line in enumerate(lines) if i not in drop_idx).strip()
    if reply_text.lower() == "/stop":
        action = "stop"
    return reply_id, action, reply_text


def has_legacy_conv_id(body: str) -> bool:
    cleaned = strip_invisible_controls(body)
    if not isinstance(cleaned, str) or not cleaned.strip():
        return False
    for line in cleaned.splitlines()[:10]:
        if LEGACY_CONV_LINE_RE.match(line.strip()):
            return True
    return False


def build_reply_hint(reply_id: str, tool: str, agent_name: Optional[str] = None) -> str:
    norm_tool = normalize_tool(tool)
    meta = TOOL_META[norm_tool]
    target_agent = str(agent_name or "").strip() or meta["default_agent"]
    label = meta["label"]
    stop_tip = "（发送 \"/stop\" 可中止；" if norm_tool == "antigravity" else "（"
    return (
        f"reply_id: {reply_id}\n"
        f"[远程续聊] 若用户要针对此消息让 {label} 继续，请调用 agent-link send {target_agent}"
        f"（不要加 --reply-to），正文首行写 \"reply_id: {reply_id}\"，换行写用户指令"
        f"{stop_tip}仅限一次性使用，有效期默认 12 小时，用户回到电脑操作则自动作废）。"
    )


def register_subparser(subparsers) -> None:
    """挂载 `agent-link ticket ...` 子命令供 Hook 脚本无路径硬编码调用。"""
    tp = subparsers.add_parser("ticket", help="一次性远程回复票据（reply_id）管理")
    tsub = tp.add_subparsers(dest="ticket_cmd", required=True)

    pr = tsub.add_parser("revoke", help="作废指定会话的未消费票据")
    pr.add_argument("--session-id", required=True)
    pr.add_argument("--tool", default=None)
    pr.add_argument("--reason", default="user_resumed")
    pr.add_argument("--ticket-dir", default=None)

    pi = tsub.add_parser("issue-and-wrap", help="签发票据并拼装完整 Webhook context JSON")
    pi.add_argument("--body-file", required=True)
    pi.add_argument("--tool", default=None)
    pi.add_argument("--session-id", default=None)
    pi.add_argument("--title", default=None)
    pi.add_argument("--cwd", default=None)
    pi.add_argument("--kind", default=None)
    pi.add_argument("--ttl", type=int, default=None)
    pi.add_argument("--ticket-dir", default=None)
    pi.add_argument("--agent-name", default=None)
    pi.add_argument("--permission-mode", default="")
    pi.add_argument("--allowed-senders", default="")
    pi.add_argument("--transcript-path", default=None)
    pi.add_argument("--privacy-mode", choices=("full", "minimal"), default=None)
    pi.add_argument("--status-line", default=None)
    pi.add_argument("--dry-run", action="store_true")


def run_ticket_cli(args) -> None:
    if args.ticket_cmd == "revoke":
        n = revoke_session_tickets(
            args.session_id,
            tool=args.tool,
            reason=args.reason,
            ticket_dir=args.ticket_dir,
        )
        print(json.dumps({"ok": True, "revoked": n}))
        return

    if args.ticket_cmd == "issue-and-wrap":
        with open(args.body_file, encoding="utf-8") as f:
            payload = json.load(f)
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        tool = args.tool or meta.get("tool") or ""
        sid = args.session_id or meta.get("session_id") or ""
        title = args.title if args.title is not None else meta.get("title", "")
        cwd = args.cwd if args.cwd is not None else meta.get("cwd", "")
        kind = args.kind if args.kind is not None else meta.get("kind", "stop")
        tpath = args.transcript_path if args.transcript_path is not None else meta.get("transcript_path")
        allowed = [x.strip() for x in (args.allowed_senders or "").split(",") if x.strip()]

        norm_tool = normalize_tool(tool)
        if args.dry_run:
            rid = f"{TOOL_META[norm_tool]['prefix']}-dryrun0000"
        else:
            ticket = issue_ticket(
                norm_tool,
                sid,
                title=title,
                cwd=cwd,
                kind=kind,
                ttl=args.ttl,
                ticket_dir=args.ticket_dir,
                permission_mode=args.permission_mode or "",
                allowed_senders=allowed or None,
                transcript_path=tpath,
            )
            rid = ticket["reply_id"]

        privacy = (args.privacy_mode or meta.get("privacy_mode") or "full").strip().lower()
        hint = build_reply_hint(rid, norm_tool, agent_name=args.agent_name or meta.get("agent_name"))
        if privacy == "minimal":
            label = TOOL_META[norm_tool]["label"]
            status_txt = (args.status_line or "").strip() or "（本机已离席或锁屏）"
            safe_title = redact_secrets(strip_invisible_controls(title or "未命名会话"))
            ctx = "\n".join(
                [
                    f"工具: {label}",
                    f"会话名称: {safe_title}",
                    f"状态: {kind or 'stop'} {status_txt}".strip(),
                    "隐私模式: minimal（已隐藏正文摘要与本地路径）",
                ]
            )
        else:
            ctx = redact_secrets(strip_invisible_controls(str(payload.get("context") or "").rstrip()))
            if args.status_line:
                ctx = re.sub(r"（用户已离开超过 \d+ 秒）", lambda _m: args.status_line, ctx, count=1)

        final_ctx = f"{ctx}\n{hint}" if ctx else hint
        print(json.dumps({"context": final_ctx}, ensure_ascii=False))
        return

    raise SystemExit("未知 ticket 子命令")
