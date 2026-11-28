#!/bin/bash
# Claude Code / Codex 离席感知推送钩子（Bash 3.2 兼容，零敏感词残留）。
# 支持事件：Stop / UserPromptSubmit / PermissionRequest / Notification。
# 特性：
#   - 强制 umask 077（目录 0700 / 文件 0600），防止多用户环境泄露会话摘要。
#   - 仅当锁屏或键鼠空闲达到 AWAY_IDLE_SECONDS 时才签发一次性 reply_id 并推送到 Webhook。
#   - 支持 AGENT_LINK_PRIVACY_MODE=minimal（仅推标题/状态/reply_id，隐藏正文与路径）。
#   - 发送前通过 agent-link ticket issue-and-wrap 自动对敏感密钥打码。

umask 077
[ "${AGENT_LINK_NO_HOOK:-0}" = "1" ] && exit 0

IDLE_TH="${AWAY_IDLE_SECONDS:-180}"
LOCK_POLL="${AWAY_LOCK_POLL_SECONDS:-10}"
ATTN_DEDUP="${AWAY_ATTN_DEDUP_SECONDS:-5}"
PRIVACY_MODE="${AGENT_LINK_PRIVACY_MODE:-full}"

ENV_FILE="${AGENT_LINK_HOOK_ENV:-$HOME/.config/agent-link/away-hook.env}"
LOG_FILE="${AGENT_LINK_HOOK_LOG:-$HOME/.config/agent-link/away-hook.log}"
STATE_DIR="${AGENT_LINK_STATE_DIR:-$HOME/.config/agent-link/hook-state}"
OUTBOX_DIR="${AGENT_LINK_OUTBOX_DIR:-$HOME/.config/agent-link/outbox}"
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
  if command -v loginctl >/dev/null 2>&1 && [ -n "${XDG_SESSION_ID:-}" ]; then
    if [ "$(loginctl show-session "$XDG_SESSION_ID" -p LockedHint --value 2>/dev/null)" = "yes" ]; then
      echo 1
    else
      echo 0
    fi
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
  local out_file="$OUTBOX_DIR/$(date +%s)-$sid.json"
  printf '%s' "$body" >"$out_file"
  chmod 600 "$out_file" 2>/dev/null || true
  log "queued for retry (session=$sid)"
  return 1
}

flush_outbox() {
  [ -d "$OUTBOX_DIR" ] || return 0
  local f code
  find "$OUTBOX_DIR" -name '*.json' -mmin +1440 -print -delete 2>/dev/null | while read -r f; do
    log "dropped stale: $(basename "$f")"
  done
  for f in "$OUTBOX_DIR"/*.json; do
    [ -f "$f" ] || continue
    code=$(send_now "$(cat "$f")")
    case "$code" in
      2??) log "retry ok http=$code $(basename "$f")"; rm -f "$f" ;;
      *) log "retry failed http=${code:-none} $(basename "$f")"; return 0 ;;
    esac
  done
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
  if [ "$locked" = 1 ]; then
    [ "$kind" = attn ] && sleep 1
  else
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
    printf '%s done-%s\n' "$token" "$kind" >"$STATE_DIR/$sid.state"
    rm -f "$bodyfile"; exit 0
  fi

  cur=$(read_state "$sid")
  [ "${cur%% *}" = "$token" ] || { rm -f "$bodyfile"; exit 0; }
  printf '%s done-%s\n' "$token" "$kind" >"$STATE_DIR/$sid.state"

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
      --body-file "$bodyfile" --session-id "$sid" --ticket-dir "$TICKET_DIR" \
      --privacy-mode "$PRIVACY_MODE" --status-line "$status_note" --dry-run 2>>"$LOG_FILE" || cat "$bodyfile")
    log "[dry-run] WOULD SEND waited=${waited}s idle=${idle}s locked=$locked ($kind, session=$sid)"
  else
    final_body=$("$AGENT_LINK_BIN" ticket issue-and-wrap \
      --body-file "$bodyfile" --session-id "$sid" --ticket-dir "$TICKET_DIR" \
      --privacy-mode "$PRIVACY_MODE" --status-line "$status_note" 2>>"$LOG_FILE" || cat "$bodyfile")
    rid_note=$(printf '%s' "$final_body" | python3 -c 'import json,re,sys; c=json.load(sys.stdin).get("context",""); m=re.search(r"reply_id:\s*((?:cdx|cld)-[a-z0-9]+)", c); print("reply_id="+m.group(1) if m else "")' 2>/dev/null || true)
    load_env && deliver "$final_body" "$sid" "$kind waited=${waited}s idle=${idle}s locked=$locked ${rid_note}"
  fi
  rm -f "$bodyfile"
  exit 0
}

if [ "${1:-}" = "--watch" ]; then
  watch "$2" "$3" "$4"
fi

if [ "$DRY_RUN" != 1 ]; then
  load_env || exit 0
  ( flush_outbox ) >/dev/null 2>&1 &
fi

INPUT="$(cat)"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR" 2>/dev/null || true
TMPBODY=$(mktemp "$STATE_DIR/tmp.XXXXXX") || exit 0

read -r ACTION SID < <(printf '%s' "$INPUT" | python3 -c '
import json, os, sys
from datetime import datetime

data = json.load(sys.stdin)
sid = "".join(c for c in str(data.get("session_id", "")) if c.isalnum() or c in "_-") or "unknown"
event = data.get("hook_event_name") or "Stop"
path = str(data.get("transcript_path") or "")

if event == "UserPromptSubmit" or (event == "Stop" and data.get("stop_hook_active")):
    print("cancel", sid); sys.exit(0)
if event == "Notification" and data.get("notification_type") == "idle_prompt":
    print("ignore", sid); sys.exit(0)
if event not in ("Stop", "PermissionRequest", "Notification"):
    print("ignore", sid); sys.exit(0)

def cut(s, n):
    s = str(s or "").strip()
    return s if len(s) <= n else "……" + s[-n:]

if event == "Stop":
    action, kind = "stop", "最后一条回复:"
    last = (data.get("last_assistant_message") or "").strip()
    if not last and path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("type") != "assistant":
                    continue
                content = (rec.get("message") or {}).get("content")
                if isinstance(content, str):
                    texts = [content]
                else:
                    texts = [b.get("text", "") for b in (content or []) if isinstance(b, dict) and b.get("type") == "text"]
                joined = "\n".join(t for t in texts if t.strip())
                if joined.strip():
                    last = joined
    detail = cut(last, 1500)
else:
    action = "attn"
    if event == "PermissionRequest":
        kind = "等待批准权限:"
        ti = data.get("tool_input")
        if isinstance(ti, dict):
            ti = ti.get("description") or ti.get("command") or json.dumps(ti, ensure_ascii=False)
        detail = "工具: %s\n%s" % (data.get("tool_name", ""), cut(ti or "", 300))
    else:
        kind = "等待处理（%s）:" % (data.get("notification_type") or "notification")
        detail = cut(data.get("message", ""), 500)

tool = "Codex" if "/.codex/" in path else "Claude"
name = os.path.basename(str(data.get("cwd", "")).rstrip("/")) or "未命名会话"
now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
text = "\n".join([
    "工具: " + tool,
    "会话名称: " + name,
    "项目目录: " + str(data.get("cwd", "")),
    "session_id: " + str(data.get("session_id", "")),
    "时间: " + now,
    "（用户已离开超过 %s 秒）" % sys.argv[2],
    kind,
    detail,
])
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write(json.dumps({
        "context": text,
        "meta": {
            "tool": tool.lower(),
            "session_id": str(data.get("session_id", "")),
            "title": name,
            "cwd": str(data.get("cwd", "")),
            "kind": action,
            "transcript_path": path,
            "agent_name": os.environ.get("AGENT_LINK_AGENT_" + tool.upper(), ""),
        },
    }, ensure_ascii=False))
print(action, sid)
' "$TMPBODY" "$IDLE_TH" 2>>"$LOG_FILE")

STATE_FILE="$STATE_DIR/$SID.state"
NOW=$(date +%s)
TOKEN="$NOW-$$-$RANDOM"

case "$ACTION" in
  cancel)
    printf '%s cancel\n' "$TOKEN" >"$STATE_FILE"
    "$AGENT_LINK_BIN" ticket revoke --session-id "$SID" --reason user_resumed --ticket-dir "$TICKET_DIR" </dev/null >/dev/null 2>&1 || true
    rm -f "$TMPBODY"; exit 0 ;;
  stop|attn) ;;
  *) rm -f "$TMPBODY"; exit 0 ;;
esac

if [ "$ACTION" = attn ]; then
  read -r OLD_TOKEN OLD_KIND < <(read_state "$SID")
  if { [ "$OLD_KIND" = attn ] || [ "$OLD_KIND" = done-attn ]; } && [ $((NOW - ${OLD_TOKEN%%-*})) -le "$ATTN_DEDUP" ] 2>/dev/null; then
    rm -f "$TMPBODY"; exit 0
  fi
fi

mv "$TMPBODY" "$STATE_DIR/$SID.$TOKEN.json"
chmod 600 "$STATE_DIR/$SID.$TOKEN.json" 2>/dev/null || true
printf '%s %s\n' "$TOKEN" "$ACTION" >"$STATE_FILE"
chmod 600 "$STATE_FILE" 2>/dev/null || true
nohup bash "$0" --watch "$SID" "$TOKEN" "$ACTION" </dev/null >/dev/null 2>&1 &
disown 2>/dev/null || true
exit 0
