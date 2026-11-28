#!/bin/bash
# Antigravity 离席感知推送钩子（遵循官方 Hooks 契约，Bash 3.2 兼容，零敏感词残留）。
# 注册事件：PreInvocation / Stop / PreToolUse(ask_question) / PostToolUse(ask_question)。

umask 077
[ "${AGENT_LINK_NO_HOOK:-0}" = "1" ] && exit 0

IDLE_TH="${AWAY_IDLE_SECONDS:-180}"
LOCK_POLL="${AWAY_LOCK_POLL_SECONDS:-10}"
PRIVACY_MODE="${AGENT_LINK_PRIVACY_MODE:-full}"

ENV_FILE="${AGENT_LINK_HOOK_ENV:-$HOME/.config/agent-link/away-hook.env}"
LOG_FILE="${AGENT_LINK_AGY_HOOK_LOG:-$HOME/.config/agent-link/away-hook-agy.log}"
STATE_DIR="${AGENT_LINK_AGY_STATE_DIR:-$HOME/.config/agent-link/hook-state-agy}"
OUTBOX_DIR="${AGENT_LINK_OUTBOX_DIR:-$HOME/.config/agent-link/outbox}"
SUMMARIES_DB="${AGY_SUMMARIES_DB:-$HOME/.gemini/antigravity/conversation_summaries.db}"
TICKET_DIR="${AGENT_LINK_TICKET_DIR:-$HOME/.config/agent-link/reply-tickets}"
DRY_RUN="${AGENT_LINK_DRY_RUN:-0}"

_SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
_REPO_BIN="$(cd "$_SCRIPT_DIR/.." && pwd)/bin/agent-link"
AGENT_LINK_BIN="${AGENT_LINK_BIN:-$_REPO_BIN}"

log() {
  mkdir -p "$(dirname "$LOG_FILE")"
  echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >>"$LOG_FILE"
}

idle_secs() {
  if [ -n "${AWAY_CUSTOM_IDLE_CMD:-}" ]; then
    sh -c "$AWAY_CUSTOM_IDLE_CMD" 2>/dev/null | awk '{print int($1); exit}'
    return
  fi
  if command -v ioreg >/dev/null 2>&1; then
    ioreg -c IOHIDSystem 2>/dev/null | awk '/HIDIdleTime/{print int($NF/1000000000); exit}'
    return
  fi
  if command -v xprintidle >/dev/null 2>&1; then
    xprintidle 2>/dev/null | awk '{print int($1/1000); exit}'
    return
  fi
  echo "0"
}

is_locked() {
  if [ -n "${AWAY_CUSTOM_LOCK_CMD:-}" ]; then
    sh -c "$AWAY_CUSTOM_LOCK_CMD" 2>/dev/null | awk '{print ($1 == "1" ? "1" : "0"); exit}'
    return
  fi
  if command -v ioreg >/dev/null 2>&1; then
    if ioreg -l -w0 2>/dev/null | grep -q 'CGSSessionScreenIsLocked"=Yes'; then echo 1; else echo 0; fi
    return
  fi
  echo "0"
}

load_env() {
  if [ -n "${WEBHOOK_URL:-}" ] && [ -n "${WEBHOOK_KEY:-}" ]; then
    URL="$WEBHOOK_URL"
    KEY="$WEBHOOK_KEY"
    return 0
  fi
  [ -f "$ENV_FILE" ] || return 1
  URL=$(grep '^WEBHOOK_URL=' "$ENV_FILE" | head -1 | cut -d= -f2-)
  KEY=$(grep '^WEBHOOK_KEY=' "$ENV_FILE" | head -1 | cut -d= -f2-)
  [ -n "$URL" ] && [ -n "$KEY" ]
}

send_now() {
  printf 'header = "Authorization: Bearer %s"\nheader = "Content-Type: application/json"\n' "$KEY" \
    | curl -K - -sS --max-time 10 -o /dev/null -w '%{http_code}' -X POST "$URL" --data-binary "$1" 2>>"$LOG_FILE"
}

deliver() {
  local body="$1" sid="$2" tag="$3" code
  code=$(send_now "$body")
  log "http=${code:-none} $tag session=$sid"
  case "$code" in
    2??) return 0 ;;
  esac
  mkdir -p "$OUTBOX_DIR"
  chmod 700 "$OUTBOX_DIR" 2>/dev/null || true
  local out_file="$OUTBOX_DIR/$(date +%s)-agy-$sid.json"
  printf '%s' "$body" >"$out_file"
  chmod 600 "$out_file" 2>/dev/null || true
  log "queued for retry (session=$sid)"
  return 1
}

read_state() { cat "$STATE_DIR/$1.state" 2>/dev/null; }

watch() {
  local sid="$1" token="$2" kind="$3"
  local bodyfile="$STATE_DIR/$sid.$token.json"
  local cur idle locked waited=0 poll="$LOCK_POLL" step remain status_note
  case "$IDLE_TH" in ''|*[!0-9]*) IDLE_TH=180 ;; esac
  case "$poll" in ''|*[!0-9]*|0) poll=10 ;; esac

  cur=$(read_state "$sid")
  if [ "${cur%% *}" != "$token" ]; then
    log "superseded: new turn or event ($kind, session=$sid)"
    rm -f "$bodyfile"; exit 0
  fi

  locked=$(is_locked)
  if [ "$locked" != 1 ]; then
    while [ "$waited" -lt "$IDLE_TH" ]; do
      remain=$((IDLE_TH - waited))
      step="$poll"
      [ "$remain" -lt "$step" ] && step="$remain"
      sleep "$step"
      waited=$((waited + step))
      cur=$(read_state "$sid")
      if [ "${cur%% *}" != "$token" ]; then
        log "superseded: new turn or event ($kind, session=$sid, waited=${waited}s)"
        rm -f "$bodyfile"; exit 0
      fi
      locked=$(is_locked)
      [ "$locked" = 1 ] && break
    done
  fi

  cur=$(read_state "$sid")
  if [ "${cur%% *}" != "$token" ]; then
    log "superseded: new turn or event ($kind, session=$sid, waited=${waited}s)"
    rm -f "$bodyfile"; exit 0
  fi

  idle=$(idle_secs); idle=${idle:-0}
  if [ "$locked" != 1 ] && [ "$idle" -lt "$IDLE_TH" ]; then
    log "skipped: user present idle=${idle}s ($kind, session=$sid)"
    printf '%s done\n' "$token" >"$STATE_DIR/$sid.state"
    rm -f "$bodyfile"; exit 0
  fi

  cur=$(read_state "$sid")
  [ "${cur%% *}" = "$token" ] || { rm -f "$bodyfile"; exit 0; }
  printf '%s done\n' "$token" >"$STATE_DIR/$sid.state"

  if [ "$locked" = 1 ] && [ "$waited" -eq 0 ]; then
    status_note="（屏幕已锁，立即通知）"
  elif [ "$locked" = 1 ] && [ "$waited" -lt "$IDLE_TH" ]; then
    status_note="（屏幕已锁，等待 ${waited} 秒后通知）"
  else
    status_note="（用户已离开超过 ${IDLE_TH} 秒）"
  fi

  local final_body rid_note=""
  if [ "$DRY_RUN" = 1 ]; then
    final_body=$("$AGENT_LINK_BIN" ticket issue-and-wrap \
      --body-file "$bodyfile" --tool antigravity --session-id "$sid" --ticket-dir "$TICKET_DIR" \
      --privacy-mode "$PRIVACY_MODE" --status-line "$status_note" --dry-run 2>>"$LOG_FILE" || cat "$bodyfile")
    log "[dry-run] WOULD SEND waited=${waited}s idle=${idle}s locked=$locked ($kind, session=$sid)"
  else
    final_body=$("$AGENT_LINK_BIN" ticket issue-and-wrap \
      --body-file "$bodyfile" --tool antigravity --session-id "$sid" --ticket-dir "$TICKET_DIR" \
      --privacy-mode "$PRIVACY_MODE" --status-line "$status_note" 2>>"$LOG_FILE" || cat "$bodyfile")
    rid_note=$(printf '%s' "$final_body" | python3 -c 'import json,re,sys; c=json.load(sys.stdin).get("context",""); m=re.search(r"reply_id:\s*(agy-[a-z0-9]+)", c); print("reply_id="+m.group(1) if m else "")' 2>/dev/null || true)
    load_env && deliver "$final_body" "$sid" "$kind waited=${waited}s idle=${idle}s locked=$locked ${rid_note}"
  fi
  rm -f "$bodyfile"
  exit 0
}

if [ "${1:-}" = "--watch" ]; then
  watch "$2" "$3" "$4"
fi

CLI_EVENT=""
if [ "${1:-}" = "--event" ] && [ -n "${2:-}" ]; then
  CLI_EVENT="$2"
fi

INPUT="$(cat)"

OUT_EVENT="$CLI_EVENT"
if [ -z "$OUT_EVENT" ]; then
  case "$INPUT" in
    *'"hookEventName"'*'"Stop"'*) OUT_EVENT="Stop" ;;
    *'"hookEventName"'*'"PreToolUse"'*) OUT_EVENT="PreToolUse" ;;
  esac
fi

# 严格遵循 Antigravity hooks 协议尽早向 stdout 返回合法 JSON
case "$OUT_EVENT" in
  Stop) printf '{"decision":""}\n' ;;
  PreToolUse) printf '{"decision":"ask"}\n' ;;
  *) printf '{}\n' ;;
esac

if [ "$DRY_RUN" != 1 ]; then
  load_env || exit 0
fi

mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR" 2>/dev/null || true
TMPBODY=$(mktemp "$STATE_DIR/tmp.XXXXXX") || exit 0

read -r ACTION SID < <(printf '%s' "$INPUT" | python3 -c '
import json, os, sqlite3, sys
from datetime import datetime

tmpbody = sys.argv[1]
idle_th = sys.argv[2]
cli_event = sys.argv[3]
db_path = sys.argv[4]

try:
    data = json.load(sys.stdin)
except Exception:
    print("ignore unknown")
    sys.exit(0)

raw_cid = str(data.get("conversationId") or data.get("session_id") or "")
sid = "".join(c for c in raw_cid if c.isalnum() or c in "_-") or "unknown"
event = cli_event or data.get("hookEventName") or ""

def cut(s, n):
    s = str(s or "").strip()
    return s if len(s) <= n else "……" + s[-n:]

def query_summary(cid):
    if not cid or not db_path or not os.path.isfile(db_path):
        return "", "", "", 0
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.8)
        cur = conn.cursor()
        cur.execute(
            "SELECT title, preview, parent_conversation_id, nesting_depth "
            "FROM conversation_summaries WHERE conversation_id = ?",
            (cid,),
        )
        row = cur.fetchone()
        conn.close()
        if row:
            return (row[0] or "", row[1] or "", row[2] or "", int(row[3] or 0))
    except Exception:
        pass
    return "", "", "", 0

def extract_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                txt = item.get("text") or item.get("content") or ""
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
        return "\n".join(parts).strip()
    return ""

def read_last_planner_response(tpath):
    if not tpath:
        return ""
    candidates = []
    tdir = os.path.dirname(tpath)
    if tdir:
        full_p = os.path.join(tdir, "transcript_full.jsonl")
        if os.path.isfile(full_p):
            candidates.append(full_p)
    if os.path.isfile(tpath):
        candidates.append(tpath)

    for p in candidates:
        try:
            size = os.path.getsize(p)
            with open(p, "rb") as f:
                if size > 1024 * 1024:
                    f.seek(size - 1024 * 1024)
                    f.readline()
                tail_text = f.read().decode("utf-8", errors="replace")
            for line in reversed(tail_text.splitlines()):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("type") != "PLANNER_RESPONSE":
                    continue
                txt = extract_text(rec.get("content")) or extract_text(rec.get("response"))
                if txt:
                    return txt
        except Exception:
            continue
    return ""

if event == "PreInvocation":
    print("cancel", sid); sys.exit(0)

if event == "PostToolUse":
    tname = str(((data.get("toolCall") or {}).get("name")) or "").lower()
    print("cancel" if tname == "ask_question" else "ignore", sid); sys.exit(0)

if event == "Stop" and data.get("terminationReason") == "USER_CANCELED":
    print("cancel", sid); sys.exit(0)

if event == "Stop" and data.get("fullyIdle") is False:
    print("ignore", sid); sys.exit(0)

if event not in ("Stop", "PreToolUse"):
    print("ignore", sid); sys.exit(0)

# 过滤子 Agent 会话，防止子任务通知刷屏或误注入
title, db_preview, parent_id, nesting_depth = query_summary(raw_cid)
if parent_id or nesting_depth > 0:
    print("ignore", sid); sys.exit(0)

tpath = str(data.get("transcriptPath") or "")
if event == "PreToolUse":
    tool_call = data.get("toolCall") or {}
    tname = str(tool_call.get("name") or "").lower()
    if tname != "ask_question":
        print("ignore", sid); sys.exit(0)
    action, kind = "attn", "等待回答问题:"
    args = tool_call.get("args") or {}
    questions = args.get("questions") if isinstance(args, dict) else None
    q_lines = []
    if isinstance(questions, list):
        for idx, q in enumerate(questions, 1):
            if not isinstance(q, dict):
                continue
            qt = str(q.get("question") or "").strip()
            opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
            if qt:
                q_lines.append(f"{idx}. {qt}")
                if opts:
                    q_lines.append("   选项: " + " / ".join(opts))
    detail = cut("\n".join(q_lines) if q_lines else json.dumps(args, ensure_ascii=False), 800)
else:
    action = "stop"
    reason = str(data.get("terminationReason") or "").strip()
    err_msg = str(data.get("error") or "").strip()
    last_msg = read_last_planner_response(tpath)
    if not last_msg and db_preview:
        last_msg = str(db_preview).strip()
    if reason == "ERROR":
        kind = "执行异常终止（ERROR）:"
        detail = (f"错误: {err_msg[:300]}\n{cut(last_msg, 1150)}".strip() if err_msg else cut(last_msg or "执行异常终止", 1500))
    elif reason and reason != "NO_TOOL_CALL":
        kind = f"已停止（{reason}）:"
        detail = cut(last_msg, 1500)
    else:
        kind = "最后一条回复:"
        detail = cut(last_msg, 1500)

cwd = str(data.get("cwd") or "")
if not cwd:
    wpaths = data.get("workspacePaths") or []
    if isinstance(wpaths, list) and wpaths:
        cwd = str(wpaths[0] or "")

name = str(title or "").strip() or os.path.basename(cwd.rstrip("/")) or "未命名会话"
now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
text = "\n".join([
    "工具: Antigravity",
    "会话名称: " + name,
    "项目目录: " + cwd,
    "conversation_id: " + raw_cid,
    "时间: " + now,
    "（用户已离开超过 %s 秒）" % idle_th,
    kind,
    detail,
])
with open(tmpbody, "w", encoding="utf-8") as f:
    f.write(json.dumps({
        "context": text,
        "meta": {
            "tool": "antigravity",
            "session_id": raw_cid,
            "title": name,
            "cwd": cwd,
            "kind": action,
            "transcript_path": tpath,
            "agent_name": os.environ.get("AGENT_LINK_AGENT_AGY", ""),
        },
    }, ensure_ascii=False))
print(action, sid)
' "$TMPBODY" "$IDLE_TH" "$OUT_EVENT" "$SUMMARIES_DB" 2>>"$LOG_FILE")

STATE_FILE="$STATE_DIR/$SID.state"
NOW=$(date +%s)
TOKEN="$NOW-$$-$RANDOM"

case "$ACTION" in
  cancel)
    printf '%s cancel\n' "$TOKEN" >"$STATE_FILE"
    "$AGENT_LINK_BIN" ticket revoke --tool antigravity --session-id "$SID" --reason user_resumed --ticket-dir "$TICKET_DIR" </dev/null >/dev/null 2>&1 || true
    rm -f "$TMPBODY"
    exit 0 ;;
  stop|attn) ;;
  *)
    rm -f "$TMPBODY"
    exit 0 ;;
esac

mv "$TMPBODY" "$STATE_DIR/$SID.$TOKEN.json"
chmod 600 "$STATE_DIR/$SID.$TOKEN.json" 2>/dev/null || true
printf '%s %s\n' "$TOKEN" "$ACTION" >"$STATE_FILE"
chmod 600 "$STATE_FILE" 2>/dev/null || true
nohup bash "$0" --watch "$SID" "$TOKEN" "$ACTION" </dev/null >/dev/null 2>&1 &
disown 2>/dev/null || true
exit 0
