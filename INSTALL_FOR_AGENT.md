# Automated Setup Guide for AI Coding Agents

> This document is designed to be read and executed directly by **Claude Code, Codex CLI, Antigravity, or another AI coding agent** on behalf of the user.

---

## Step 1: Ask the User 3 Questions Up Front (Single Batch)

Before editing any file, ask these three questions in one clear message:

1. **Which devices and AI coding agents should be connected? (Required)**
   - Is this single-machine multi-agent teamwork, or cross-host delegation (e.g., laptop + Linux build/test server)?
   - Which agents/nodes should be registered (`Claude Code`, `Codex CLI`, `Antigravity`, headless server workers, webhooks), and which hosts should run the auto-wake Runner?
2. **Should the optional "away-aware mobile resume" extension also be enabled? (Optional)**
   - If not needed, skip all away hooks and mobile bot setup and install the multi-agent bus only.
   - If enabled, ask which owner-only private DM relay bot they use: **Muse**, **GrokBot**, **OpenClaw**, **Feishu/Lark**, **Telegram**, **Discord**, **DingTalk**, or **a custom bot built on the OpenAI API or Claude API**, and ask if they have the Webhook URL and Bearer Key ready (**instruct them not to paste secrets into public channels—write them straight into the `0600` env file**).
   - *Note: Official ChatGPT and Claude mobile apps do not expose inbound webhook push channels and cannot act as mobile relay endpoints directly.*
3. **Which security and privacy level should be applied?**
   - **Interactive workstation safety**: keep `"ticket_only": true` for interactive workstation agents (preventing peer chatter from interrupting active local terminals), while setting `"ticket_only": false` only on headless worker nodes like `server-codex`.
   - **Transport**: localhost `127.0.0.1`, HTTPS reverse proxy, or private Tailscale/WireGuard tunnel (`--allow-private-http`).
   - **If away alerts are enabled, privacy mode**: `full` (default, secret-redacted snippets) or `minimal` (**strongly recommended for proprietary/work repos**—hides all message bodies and local paths).

---

## Step 2: Mandatory Safety Rules

1. **Backup and Merge Incrementally (Never Clobber)**: Before editing `~/.claude/settings.json`, `~/.codex/config.toml`, or `~/.gemini/config/hooks.json`, create a timestamped `.bak` copy and merge only the new `agent-link` entries.
2. **Strict File Permissions**: Ensure `~/.config/agent-link` is `0700`, and all `*.token`, `admin.secret`, `away-hook.env`, and `runner.json` files are `0600`.
3. **Never Leak Credentials**: Never print full tokens, admin secrets, or webhook keys in chat responses or commit them to Git.
4. **Fail-Closed Defaults**: Keep `"ticket_only": true` and explicitly configure `ticket_allowed_senders` for interactive workstation adapters in `runner.json` (never leave open or wildcarded).

---

## Step 3: Installation Procedure

Let `<REPO_DIR>` be the cloned repository path:

### A. Core Installation: Cross-Device Multi-Agent Bus

1. **Verify Python 3.9+ and make entrypoints executable** (zero `pip` packages required):
   ```bash
   python3 --version
   chmod +x "<REPO_DIR>/bin/agent-link" \
     "<REPO_DIR>/hooks/away-notify-claude-codex.sh" \
     "<REPO_DIR>/hooks/away-notify-antigravity.sh"
   ```
2. **Initialize config directory and admin secret**:
   ```bash
   mkdir -p ~/.config/agent-link && chmod 700 ~/.config/agent-link
   "<REPO_DIR>/bin/agent-link" init-admin --out-file ~/.config/agent-link/admin.secret
   ```
   Capture the printed `AGENT_LINK_ADMIN_SHA256=<digest>`.
3. **Start the mailbox server**:
   ```bash
   AGENT_LINK_ADMIN_SHA256="<digest>" \
     "<REPO_DIR>/bin/agent-link" serve --host 127.0.0.1 --port 13439 --db ~/.config/agent-link/mail.db
   ```
   *(For cross-machine access over encrypted private tunnels like Tailscale/WireGuard, pass `--allow-private-http` or set `AGENT_LINK_ALLOW_PRIVATE_HTTP=1`; over public networks, put HTTPS in front.)*
4. **Register requested agents across devices**:
   ```bash
   "<REPO_DIR>/bin/agent-link" add-member laptop-claude --desc "Workstation Claude Code" --alias claude \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   "<REPO_DIR>/bin/agent-link" add-member laptop-codex --desc "Workstation Codex CLI" --alias codex \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   "<REPO_DIR>/bin/agent-link" add-member server-codex --desc "Headless test server Codex" \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   ```
5. **Merge MCP entries and configure the auto-wake Runner** (always using absolute `<REPO_DIR>` paths):
   - Claude Code (`~/.claude/settings.json`): back up and reference `examples/claude-settings.example.json`.
   - Codex CLI (`~/.codex/config.toml`): back up and merge `[mcp_servers.agent-link]` from `examples/codex-config.example.toml`.
   - Runner (`~/.config/agent-link/runner.json`, `chmod 600`): copy from `examples/runner.example.json`, keep only the entries owned by this machine, and run `"<REPO_DIR>/bin/agent-link" runner --config ~/.config/agent-link/runner.json`.

### B. Optional Extension: Away-Aware Mobile Handoff (Only if Requested)

1. Register the private relay bot member:
   ```bash
   "<REPO_DIR>/bin/agent-link" add-member bot-relay --desc "Private mobile relay bot" \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   ```
2. Copy `examples/away-hook.example.env` to `~/.config/agent-link/away-hook.env` (`0600`) with `WEBHOOK_URL`, `WEBHOOK_KEY`, and `AGENT_LINK_PRIVACY_MODE` (`full` or `minimal`).
3. Back up and merge away hooks into `~/.claude/settings.json`, Codex CLI (if supported by version), and/or `~/.gemini/config/hooks.json` (leave official `agy --conversation` CLI mode enabled by default unless the experimental desktop bridge is explicitly requested).

### C. Optional Background Daemon Setup

Offer `launchd` (`examples/launchd.agent-link-runner.plist.example`) or `systemd` (`examples/systemd.agent-link-server.service.example`).

---

## Step 4: Required Post-Install Verification

Checks 1–3 are always required; check 4 is required whenever away hooks are enabled:

1. **Unit tests & static privacy gate**:
   ```bash
   cd "<REPO_DIR>" && PYTHONPATH=src python3 -m unittest discover -s tests -v
   bash -n hooks/away-notify-claude-codex.sh hooks/away-notify-antigravity.sh
   ```
2. **Server health check**: `curl -sf http://127.0.0.1:13439/healthz` returns `{"ok": true}`.
3. **End-to-end peer mailbox test**:
   ```bash
   "<REPO_DIR>/bin/agent-link" --as laptop-claude send laptop-codex "agent-link setup check"
   "<REPO_DIR>/bin/agent-link" --as laptop-codex inbox --ack
   ```
4. **Dry-run away hook test (required if mobile away-handoff is enabled)**:
   ```bash
   AGENT_LINK_DRY_RUN=1 AWAY_IDLE_SECONDS=0 AWAY_CUSTOM_IDLE_CMD="echo 999" AWAY_CUSTOM_LOCK_CMD="echo 1" \
     bash "<REPO_DIR>/hooks/away-notify-claude-codex.sh" <<< '{"session_id":"install-smoke","hook_event_name":"Stop","last_assistant_message":"ok"}'
   ```
   Verify `~/.config/agent-link/away-hook.log` records `[dry-run] WOULD SEND` with zero errors.

---

## Step 5: Final Report to the User

Report clearly:
1. Exact files created/modified and paths to all `.bak` backups;
2. Registered members, running services, and verification outcomes;
3. If away-aware mobile handoff was enabled, remind the user to load [examples/bot-relay-prompt.md](examples/bot-relay-prompt.md) into their owner-only private DM relay bot (Muse, GrokBot, OpenClaw, custom OpenAI/Claude API bot, etc.).
