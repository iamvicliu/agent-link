"""SQLite 信箱持久化存储：完全动态成员管理，无硬编码身份，禁用无限制群发。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from .security import strip_invisible_controls

MAX_HOPS = int(os.environ.get("AGENT_LINK_MAX_HOPS", "4"))
MAX_BODY = 200_000
DAILY_REPLY_CAP = int(os.environ.get("AGENT_LINK_DAILY_REPLY_CAP", "40"))
TZ_OFFSET_HOURS = float(os.environ.get("AGENT_LINK_TZ_OFFSET", "0"))

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RESERVED_BROADCAST_NAMES = {"all", "@all", "*", "everyone", "broadcast"}
ANNOUNCE_TAG = "[agent-link 新伙伴]"


def fmt_time(ts: float, tz_offset_hours: Optional[float] = None) -> str:
    offset = TZ_OFFSET_HOURS if tz_offset_hours is None else tz_offset_hours
    return time.strftime("%m-%d %H:%M", time.gmtime(ts + offset * 3600))


class Store:
    """线程安全的 SQLite 信箱后端（使用 Condition + monotonic 等待）。"""

    def __init__(self, path: str, static_members: Optional[Dict[str, Dict[str, Any]]] = None):
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.cv = threading.Condition()
        self.static_members: Dict[str, Dict[str, Any]] = dict(static_members or {})
        self.db.executescript(
            """
            create table if not exists msg(
              id integer primary key, ts real, frm text, rcpt text, body text,
              thread integer, reply_to integer, hops integer, acked real,
              deadline real, note text
            );
            create index if not exists i_rcpt on msg(rcpt, acked);
            create table if not exists seen(agent text primary key, ts real);
            create index if not exists i_pair on msg(frm, rcpt, ts);
            create table if not exists member(
              name text primary key, desc text, aliases text, tokhash text, ts real
            );
            create index if not exists i_reply on msg(reply_to);
            """
        )
        self.db.commit()

    def close(self) -> None:
        with self.cv:
            self.db.close()

    def members(self) -> Dict[str, Dict[str, Any]]:
        """返回动态注册成员字典：{name: {desc, aliases, tokhash}}。"""
        with self.cv:
            rows = self.db.execute("select * from member").fetchall()
        return {
            r["name"]: {
                "desc": r["desc"],
                "aliases": json.loads(r["aliases"] or "[]"),
                "tokhash": r["tokhash"],
            }
            for r in rows
        }

    def all_roster(self) -> Dict[str, Dict[str, Any]]:
        """合并静态配置与动态数据库成员。"""
        out = {
            k: {
                "desc": v.get("desc", ""),
                "aliases": list(v.get("aliases") or []),
                "tokhash": v.get("tokhash", ""),
            }
            for k, v in self.static_members.items()
        }
        out.update(self.members())
        return out

    def resolve(self, name: str, *, check_known: bool = True) -> str:
        raw = str(name or "").strip()
        lowered = raw.lower()
        if not lowered or lowered in RESERVED_BROADCAST_NAMES:
            raise ValueError(f"不允许的收件人名称 {name!r}（为防消息风暴，禁止广播地址）")
        roster = self.all_roster()
        alias_map: Dict[str, str] = {}
        for m_name, info in roster.items():
            alias_map[m_name.lower()] = m_name
            for al in info.get("aliases") or []:
                alias_map[str(al).strip().lower()] = m_name
        resolved = alias_map.get(lowered, lowered)
        if check_known and resolved not in roster:
            known = ", ".join(sorted(roster)) or "暂无已注册成员"
            raise ValueError(f"未知收件人 {name!r}，当前可选：{known}")
        return resolved

    def register_member(
        self,
        name: str,
        desc: str,
        aliases: Optional[List[str]] = None,
    ) -> str:
        """登记新成员并返回仅此一次的明文 token（库内只落盘 SHA-256）。"""
        norm_name = str(name or "").strip().lower()
        if not NAME_RE.match(norm_name) or norm_name in RESERVED_BROADCAST_NAMES:
            raise ValueError("成员名需为小写字母/数字与连字符组合（如 laptop-claude），且不能使用保留广播词")
        clean_desc = strip_invisible_controls(str(desc or "")).strip()
        if not clean_desc:
            raise ValueError("必须提供一句话简介 desc")
        clean_aliases = [
            strip_invisible_controls(str(x)).strip().lower()
            for x in (aliases or [])
            if str(x).strip()
        ]
        for al in clean_aliases:
            if al in RESERVED_BROADCAST_NAMES or not NAME_RE.match(al):
                raise ValueError(f"别名 {al!r} 格式不合法")

        with self.cv:
            roster = self.all_roster()
            taken = {n.lower() for n in roster} | {
                str(a).lower() for m in roster.values() for a in m.get("aliases") or []
            }
            for candidate in [norm_name] + clean_aliases:
                if candidate in taken:
                    raise ValueError(f"{candidate!r} 已被占用")
            tok = "al_" + secrets.token_urlsafe(32)
            tokhash = hashlib.sha256(tok.encode("utf-8")).hexdigest()
            self.db.execute(
                "insert into member(name, desc, aliases, tokhash, ts) values(?,?,?,?,?)",
                (norm_name, clean_desc, json.dumps(clean_aliases, ensure_ascii=False), tokhash, time.time()),
            )
            self.db.commit()
            return tok

    @staticmethod
    def _day_start() -> float:
        offset_secs = TZ_OFFSET_HOURS * 3600
        t = time.time() + offset_secs
        return t - t % 86400 - offset_secs

    def _reply_used(self, frm: str, rcpt: str) -> int:
        return int(
            self.db.execute(
                "select count(*) from msg where frm=? and rcpt=? and reply_to is not null and ts>=?",
                (frm, rcpt, self._day_start()),
            ).fetchone()[0]
        )

    def budget(self, frm: str, rcpt: str) -> Dict[str, Any]:
        with self.cv:
            used = self._reply_used(frm, rcpt)
        return {"used": used, "cap": DAILY_REPLY_CAP, "exceeded": used >= DAILY_REPLY_CAP}

    def track(self, me: str, mid: Optional[int] = None) -> List[Dict[str, Any]]:
        with self.cv:
            if mid:
                rows = self.db.execute("select * from msg where id=? and frm=?", (mid, me)).fetchall()
            else:
                rows = self.db.execute(
                    "select * from msg where frm=? order by id desc limit 20", (me,)
                ).fetchall()
            out, now = [], time.time()
            for r in rows:
                rep = self.db.execute(
                    "select id from msg where reply_to=? and frm=? and body not like '[agent-link 自动通知]%' "
                    "order by id limit 1",
                    (r["id"], r["rcpt"]),
                ).fetchone()
                late = r["deadline"] is not None and now > r["deadline"]
                if rep:
                    st = "已回复"
                elif r["note"]:
                    st = r["note"]
                elif r["acked"] is None:
                    st = "超时：对方一直没取信" if late else "待对方取信"
                else:
                    st = "超时：已取信但没回复" if late else "已取信，等待回复"
                out.append(
                    {
                        "id": r["id"],
                        "to": r["rcpt"],
                        "ts": r["ts"],
                        "acked": r["acked"],
                        "deadline": r["deadline"],
                        "reply_id": rep["id"] if rep else None,
                        "status": st,
                        "preview": r["body"][:40],
                    }
                )
        return out

    def send(
        self,
        frm: str,
        rcpt: str,
        body: str,
        reply_to: Optional[int] = None,
        expect_reply: Optional[int] = None,
    ) -> Dict[str, Any]:
        clean_body = strip_invisible_controls(body).strip()
        if not clean_body or len(clean_body) > MAX_BODY:
            raise ValueError("正文为空或超过单封信长度上限")
        with self.cv:
            if reply_to and self._reply_used(frm, rcpt) >= DAILY_REPLY_CAP:
                raise ValueError(
                    f"{frm}→{rcpt} 今天回信已达上限 {DAILY_REPLY_CAP} 封，请停止自动往返并交给用户判断"
                )
            thread, hops = None, 0
            if reply_to:
                r = self.db.execute("select thread, hops from msg where id=?", (reply_to,)).fetchone()
                if r is None:
                    raise ValueError(f"reply_to #{reply_to} 不存在")
                thread, hops = r["thread"], r["hops"] + 1
            now = time.time()
            cur = self.db.execute(
                "insert into msg(ts, frm, rcpt, body, thread, reply_to, hops, deadline) values(?,?,?,?,?,?,?,?)",
                (
                    now,
                    frm,
                    rcpt,
                    clean_body,
                    thread,
                    reply_to,
                    hops,
                    now + expect_reply if expect_reply else None,
                ),
            )
            mid = cur.lastrowid
            if thread is None:
                thread = mid
                self.db.execute("update msg set thread=? where id=?", (mid, mid))
            self.db.commit()
            self.cv.notify_all()
            return {"id": mid, "thread": thread, "hops": hops}

    def inbox(self, agent: str, wait: float = 0) -> List[Dict[str, Any]]:
        # 使用单调时钟计算阻塞截止点，避免系统休眠或校时跳变影响等待
        wait_secs = max(0.0, min(float(wait or 0), 55.0))
        deadline = time.monotonic() + wait_secs
        with self.cv:
            self.db.execute("insert or replace into seen values(?,?)", (agent, time.time()))
            self.db.commit()
            while True:
                rows = self.db.execute(
                    "select * from msg where rcpt=? and acked is null order by id", (agent,)
                ).fetchall()
                left = deadline - time.monotonic()
                if rows or left <= 0:
                    return [dict(r) for r in rows]
                self.cv.wait(left)

    def ack(self, agent: str, ids: List[int], note: Optional[str] = None) -> int:
        if not ids:
            return 0
        with self.cv:
            q = ",".join("?" * len(ids))
            clean_note = strip_invisible_controls(note)[:200] if note else None
            cur = self.db.execute(
                f"update msg set acked=?, note=? where rcpt=? and acked is null and id in ({q})",
                (time.time(), clean_note, agent, *ids),
            )
            self.db.commit()
            return cur.rowcount

    def thread(self, agent: str, tid: int) -> List[Dict[str, Any]]:
        with self.cv:
            rows = self.db.execute("select * from msg where thread=? order by id", (tid,)).fetchall()
        items = [dict(r) for r in rows]
        if not any(agent in (r["frm"], r["rcpt"]) for r in items):
            return []
        return items

    def agents(self) -> List[Dict[str, Any]]:
        with self.cv:
            seen = {r["agent"]: r["ts"] for r in self.db.execute("select * from seen")}
            pend = {
                r["rcpt"]: r["n"]
                for r in self.db.execute("select rcpt, count(*) n from msg where acked is null group by rcpt")
            }
        roster = self.all_roster()
        return [
            {
                "name": name,
                "desc": info["desc"],
                "aliases": info["aliases"],
                "last_seen": seen.get(name),
                "pending": pend.get(name, 0),
            }
            for name, info in roster.items()
        ]
