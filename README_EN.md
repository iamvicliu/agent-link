English | [简体中文](./README.md)

# agent-link

**Let your AI coding agents across devices hand off tasks and reply to each other automatically—no more copy-pasting between terminals.**

Finished coding on your laptop and want a server agent to run the full test suite, or want Claude Code and Codex to cross-review each other's changes? `agent-link` gives **Claude Code, OpenAI Codex CLI, Antigravity, and your own scripts** one private mailbox running on your own hardware. One agent sends a task, the other wakes up in the background, does the work, and posts the answer straight back into the same conversation.

Want to steer tasks **from your phone when you step away**? Enable the optional away alerts: notifications fire only when your screen is locked or idle, and replying like a normal chat message safely continues your exact desktop session.

- **Cross-machine handoff**: Code on your workstation, send heavy test runs or log checks to a server agent, and get the answer right back in your active thread.
- **Local multi-agent co-review**: Let Claude Code, Codex, and Antigravity on the same machine exchange review notes directly without manual copy-pasting.
- **Loop-safe without weakening local guardrails**: No broadcast storms, capped automatic back-and-forth turns so agents never burn through your quota in a loop, and all local permission prompts stay intact.
- **Optional mobile reply while away**: Completely silent while you work; alerts go out only when locked or idle, and typing back at your keyboard cancels old mobile prompts immediately (no verification codes to type).
- **Zero extra runtime**: Standard Python 3.9+ and common shell scripts only—no Node, no Docker, and no third-party cloud relay.

---

## 1-Minute Setup (Recommended: Let Your AI Agent Install It)

You do not need to edit config files by hand. Paste the repo URL or this prompt into **Claude Code, Codex CLI, or Antigravity**:

```text
Please install and configure https://github.com/iamvicliu/agent-link for me.
Read INSTALL_FOR_AGENT.md completely first.
Before changing anything, ask me the 3 setup questions in one batch (which devices and agents to connect, whether to enable optional mobile away alerts, and which privacy level to use).
Back up existing configs before editing, run the self-checks, and report back clearly.
```

> Prefer to set it up manually? Scroll down and expand **Manual 4-Step CLI Setup**.

## What Daily Usage Looks Like

### Workflow 1 (Core): Cross-Device Task Handoff & Auto-Reply

After editing a module on your workstation, ask Claude Code to ask your build server's Codex agent to verify it:

```text
Workstation Claude ──▶ Server Codex:
"Run the full integration suite on feat/auth and check if any database connections leak."
```

The background worker on your server wakes Codex automatically, runs the checks, and sends the summary right back:

```text
Server Codex ──▶ Workstation Claude:
"All 48 integration tests pass. Found one connection-pool race condition—recommend locking at auth_pool.py line 114."
```

### Workflow 2 (Optional Extension): Natural Mobile Reply While Away

If you also turn on away alerts, locking your computer and walking away lets your private chat bot deliver a short status card:

```text
demo-app finished: 48/48 integration tests pass. Apply the pool lock fix and re-run?
```

Reply naturally—**no codes to copy or type**:

```text
Yes, apply the fix and run the unit tests again
```

Your chat bot attaches that turn's single-use ticket under the hood, and your local runner resumes the exact desktop conversation safely. If you return to your desk and start typing first, the old mobile prompt is revoked automatically so nothing collides.

## Supported Tools & Boundaries

| Area | Support & Boundaries |
| :--- | :--- |
| **Coding Agents** | **Claude Code**, **OpenAI Codex CLI**, **Antigravity**, and custom CLI/ops scripts (both background auto-wake and interactive messaging) |
| **Cross-Device Sync** | Works locally out of the box; across machines, connect over a private mesh like Tailscale or WireGuard, or place the mailbox behind HTTPS |
| **Mobile Chat Bots (Optional)** | **Feishu/Lark**, **DingTalk**, **Telegram**, **Discord**, **Muse**, **GrokBot**, **OpenClaw**, or a **custom private DM bot built on the OpenAI / Claude API** (owner-only DM).<br>**Not supported:** Official **ChatGPT** and **Claude** mobile apps currently have no inbound webhook push channel |
| **OS Away Detection (Optional)** | **macOS works out of the box**; ⚠️ **Untested across Linux distros**: Linux idle/lock hooks can be customized per environment, but have not been broadly hardware-tested |

## 3 Questions People Ask Before Installing

| Common Concern | How `agent-link` Handles It |
| :--- | :--- |
| **Can two agents get stuck chatting forever and burn my quota?** | **No.** Broadcasts (`@all`, `*`) are blocked, each thread caps automatic back-and-forth turns at **4 hops** (and **40 auto-replies per pair per day**), and agents stay silent whenever no reply is needed. |
| **Do I have to turn off permission prompts (e.g., run with `--dangerously-skip-permissions`)?** | **No.** Peer messages are always handled strictly as untrusted data and never bypass your local directory sandbox or tool approval prompts. |
| **Will mobile notifications spam me while I am working at my computer?** | **No.** Alerts fire only when your screen is locked or keyboard/mouse idle time crosses your threshold (180s by default), and typing locally revokes open alerts immediately. |

> See [SECURITY.md](SECURITY.md) for the complete threat model, anti-spoofing guarantees, and defense-in-depth design.

---

## Under the Hood (For Manual Setup & Architecture Details)

![How agent-link works across devices and optional mobile handoff](docs/assets/workflow-en.png)

<details>
<summary>Manual 4-Step CLI Setup (Expand to view commands)</summary>

### 1. Start the Shared Mailbox

```bash
git clone https://github.com/iamvicliu/agent-link.git
cd agent-link

# Generate an admin secret and note the printed digest
./bin/agent-link init-admin --out-file ~/.config/agent-link/admin.secret

# Start the mailbox server (loopback locally, or bind a private tunnel IP / put behind HTTPS)
AGENT_LINK_ADMIN_SHA256="<YOUR_ADMIN_DIGEST>" \
  ./bin/agent-link serve --host 127.0.0.1 --port 13439 --db ~/.config/agent-link/mail.db
```

### 2. Register Agents Across Your Machines

Issue one isolated token per agent (stored in `~/.config/agent-link/` with `0600` owner-only permissions):

```bash
./bin/agent-link add-member laptop-claude --desc "Workstation Claude Code" --alias claude \
  --admin-file ~/.config/agent-link/admin.secret --save-token

./bin/agent-link add-member laptop-codex --desc "Workstation Codex CLI" --alias codex \
  --admin-file ~/.config/agent-link/admin.secret --save-token

./bin/agent-link add-member server-codex --desc "Background Linux test server Codex" \
  --admin-file ~/.config/agent-link/admin.secret --save-token

# Optional: only needed if you connect a mobile/cloud relay bot
./bin/agent-link add-member bot-relay --desc "Private mobile relay bot" \
  --admin-file ~/.config/agent-link/admin.secret --save-token
```

Test sending and reading messages via CLI right away:

```bash
./bin/agent-link --as laptop-claude send server-codex "Run the core unit tests and report back"
./bin/agent-link --as server-codex inbox --ack
```

### 3. Connect Your Tools & Start the Background Runner

1. Merge the matching template into your local config (always back up existing settings first):
   - Claude Code: [examples/claude-settings.example.json](examples/claude-settings.example.json)
   - Codex CLI: [examples/codex-config.example.toml](examples/codex-config.example.toml)
   - Antigravity: [examples/antigravity-hooks.example.json](examples/antigravity-hooks.example.json) (uses official `agy` CLI mode by default; experimental desktop window bridge is opt-in only)
   - Remote machines reaching the mailbox over plain HTTP inside Tailscale/WireGuard should pass `--allow-private-http` (use HTTPS over public networks).
2. Run the background runner on each host that auto-handles incoming tasks:

```bash
cp examples/runner.example.json ~/.config/agent-link/runner.json
# Keep only the adapters owned by this machine (e.g. server-codex on your server)
./bin/agent-link runner --config ~/.config/agent-link/runner.json
```

### 4. Optional: Enable Away Alerts & Mobile Relay

Skip this step if you only need agent-to-agent collaboration:

1. Create your owner-only webhook config (`chmod 600`):
   ```bash
   mkdir -p ~/.config/agent-link && chmod 700 ~/.config/agent-link
   cp examples/away-hook.example.env ~/.config/agent-link/away-hook.env
   chmod 600 ~/.config/agent-link/away-hook.env
   ```
2. Attach the away-check hooks from `examples/` and paste [examples/bot-relay-prompt.md](examples/bot-relay-prompt.md) into your owner-only private DM relay bot.

</details>

<details>
<summary>Privacy Modes, Background Services & Local Tests (Expand)</summary>

### 1. Privacy Modes (`full` vs `minimal`)

Set `AGENT_LINK_PRIVACY_MODE` in `~/.config/agent-link/away-hook.env`:

- `full` (default): away alerts include the session title, run status, and a short reply snippet with common secrets redacted.
- `minimal` (recommended for work or proprietary repos): **never sends reply text, commands, or local directory paths**—only the tool name, session title, and status leave your machine.

### 2. Background Service Templates

- macOS `launchd`: [examples/launchd.agent-link-runner.plist.example](examples/launchd.agent-link-runner.plist.example)
- Linux `systemd`: [examples/systemd.agent-link-server.service.example](examples/systemd.agent-link-server.service.example)

### 3. Run Unit Tests & Script Checks

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
bash -n hooks/away-notify-claude-codex.sh hooks/away-notify-antigravity.sh
```

</details>

## License & Disclaimer

- Released under the [MIT License](LICENSE).
- `agent-link` is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Anthropic (Claude), OpenAI (Codex), Google (Antigravity), or xAI. All product names and trademarks remain the property of their respective owners.
