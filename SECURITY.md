# Security Architecture & Threat Model

`agent-link` is designed as an asynchronous, cross-device collaboration bus for heterogeneous AI coding agents—with an optional away-aware mobile handoff extension. Its security model prevents identity spoofing, broadcast loops, and unauthorized host execution across peer agents and remote bots, **without requiring you to disable local tool permission prompts**.

---

## 1. Trust Boundaries

```text
+-------------------------------------------------------------------+
| UNTRUSTED / EXTERNAL ZONE                                         |
|  - Peer AI agents on other machines / cloud bots via mailbox      |
|  - Optional mobile chat relays (Telegram / Feishu / Discord etc.) |
|    -> Zero-trust: peer messages are treated strictly as data,     |
|       never implicit user authorization (MAX_HOPS=4, no broadcast)|
+---------------------------------+---------------------------------+
                                  |  Inbound messages pass through:
                                  |  1. Bearer SHA-256 sender check
                                  |     (server-stamped frm, no spoof)
                                  |  2. For interactive desktop resume:
                                  |     - ticket_allowed_senders allowlist
                                  |     - per-session lock (lock_gen)
                                  |     - flock atomic consume_ticket()
                                  |       (10-char ID, cwd/policy hash,
                                  |        transcript mtime/size check)
                                  v
+-------------------------------------------------------------------+
| LOCAL TRUSTED ZONE                                                |
|  - Your workstation & headless worker nodes                       |
|  - Original directory, original sandbox & CLI permission rules    |
+-------------------------------------------------------------------+
```

---

## 2. Six Layers of Defense

1. **One-Time High-Entropy Capability Tickets (`reply_id`)**
   - Issued only when an away/lock notification is actually dispatched (`secrets.choice` from a 31-char unambiguous alphabet, 10 chars, e.g. `cld-xxxxxxxxxx`).
   - Ticket files are stored in a `0700` directory with `0600` atomic writes (`os.replace`) and protected by `fcntl.flock` exclusive locks.
   - A ticket can be consumed **at most once** (under session lock first to avoid TOCTOU races), and automatically expires after 12 hours by default.
   - Raw `conversation_id:` / `session_id:` injection attempts without a valid one-time `reply_id` are explicitly rejected.

2. **Desktop-First Precedence & Local Conflict Prevention**
   - Every time you submit a new prompt at your computer (`UserPromptSubmit` in Claude/Codex, `PreInvocation` in Antigravity), all unused tickets for that session are immediately marked `revoked (user_resumed)`.
   - Issuing a new notification for the same session automatically supersedes older open tickets.
   - Each ticket snapshots the local transcript's `(mtime_ns, size)`. If the local file changed between notification and remote reply, `consume_ticket()` rejects the stale ticket rather than colliding with your active desktop session.

3. **Context Policy Fingerprint**
   - Tickets record a deterministic SHA-256 `policy_fingerprint` binding `(tool, realpath(cwd), permission_mode, allowed_senders)`.
   - If the runner's directory, permission configuration, or allowed sender list changes, old tickets are rejected.

4. **Server-Stamped Identity & Fail-Closed Sender Allowlists**
   - The mailbox server stores only SHA-256 token digests and verifies Bearer tokens in constant time (`hmac.compare_digest`).
   - The `frm` field is stamped server-side from the authenticated token—clients cannot spoof another agent's identity.
   - In the runner, `ticket_allowed_senders` defaults to **empty (fail-closed)**: unless you explicitly list trusted relay agents, remote ticket resumption is refused.
   - For Antigravity session lookup, `lookup_agy_conversation()` also fails closed if `conversation_summaries.db` is missing, unreadable, unknown, or belongs to a sub-agent (`parent_conversation_id` / `nesting_depth > 0`).

5. **Prompt Injection Hygiene, Loop Prevention & `stdin` Isolation**
   - Inbound bodies strip Unicode Format characters (`unicodedata.category == "Cf"`, blocking zero-width and Bidi spoofing) and enforce length caps.
   - Broadcast recipients (`all`, `@all`, `*`, `broadcast`) are rejected at the store layer. Multi-agent auto-replies are bounded by `MAX_HOPS=4` and `DAILY_REPLY_CAP=40`.
   - Remote prompts are passed to `codex` and `claude` strictly via **`stdin`** (never CLI argv), with `CLAUDECODE` stripped and `AGENT_LINK_NO_HOOK=1` injected to stop recursive hooks.
   - Outbound hook/runner logs redact common API keys, Bearer headers, and PEM private keys before emission.

6. **Transport & SSRF Guardrails**
   - Non-loopback URLs require `https://` by default. Plain `http://` over private tunnels (e.g. Tailscale/WireGuard) requires explicit `--allow-private-http` / `AGENT_LINK_ALLOW_PRIVATE_HTTP=1`.
   - Outbound clients and webhooks disable HTTP `3xx` redirects to block SSRF redirect bypasses, block link-local cloud metadata IPs by default, and trip a circuit breaker after consecutive failures.

---

## 3. Critical Boundaries You Must Understand

- **Prompt Verification Header Is a Soft Guardrail, Not an Auth Engine**:
  When a remote reply is resumed, `agent-link` prepends a verification banner reminding the AI to keep actions within the pending turn's scope and refuse destructive deletions, credential exfiltration, or financial actions. **This prompt boundary does not replace OS sandboxes or CLI tool approval engines.**
- **Never Run `--dangerously-skip-permissions` / `--yolo` for Convenience**:
  `agent-link` intentionally preserves your normal local sandbox and permission rules (`ticket_only: true` is recommended for Claude).
- **Private DM Bot Only**:
  Your external mobile bot relay **must** enforce strict owner-only DM authentication (e.g., hardcoded Telegram/Feishu/Discord owner user ID). Never connect an open group chat to `bot-relay`.
- **DLP / Corporate Repositories**:
  In `AGENT_LINK_PRIVACY_MODE=full`, away notifications include the last reply snippet (with common secret patterns redacted). For proprietary or regulated codebases, always set `AGENT_LINK_PRIVACY_MODE=minimal` in `away-hook.env` so only the session title, status, and `reply_id` leave your machine.
