# 让 AI 助手自动完成 `agent-link` 安装与配置

> 本文件面向 **Claude Code、Codex CLI、Antigravity 等 AI 编程助手**。当你收到用户要求“帮我安装并配置 agent-link”时，请严格按本 SOP 执行。

---

## 第一步：动手前，一次性向用户确认 3 个信息

不要零碎反复追问，请一次性列出下面 3 个问题请用户确认：

1. **要连接哪些设备与 AI 助手？（核心必答）**
   - 是单台电脑内的多助手协作，还是跨多台机器（如笔记本 + Linux 测试服务器）组网？
   - 要接入哪些工具（`Claude Code`、`Codex CLI`、`Antigravity`、服务器脚本/Webhook 等），以及哪些节点需要运行 Runner 自动收信接单？
2. **是否顺便开启「离席推手机续聊」扩展？（可选）**
   - 若不需要手机通知，直接跳过后续 Hook 与中转机器人步骤，仅部署多 Agent 协作底座即可。
   - 若需要开启，询问对接哪一个私人单聊机器人：**Muse**、**GrokBot**、**OpenClaw**、**飞书**、**Telegram**、**Discord**、**钉钉**，或**基于 OpenAI API / Claude API 自建的私人单聊机器人**，并提醒用户稍后把 Webhook URL 与 Bearer Key 直接写入 `0600` 配置文件（勿发在公共频道）。
   - *说明：ChatGPT / Claude 官方手机 App 暂未开放外部推送信道，不能直接作为手机接收端。*
3. **安全与隐私级别选哪一档？**
   - **主力桌面会话策略**：本机交互工具建议保持 `"ticket_only": true`（仅允许白名单机器人凭一次性票据续聊，避免其他节点误把普通讨论直接注入正在敲代码的终端）；服务器无头接单节点设 `"ticket_only": false`。
   - **网络通道**：同机走 `127.0.0.1`；跨机器走 HTTPS 反向代理，或通过 Tailscale / WireGuard 加密内网显式启用 `--allow-private-http`。
   - **若开离席推送，选隐私等级**：`full`（默认，发打码摘要）或 `minimal`（**工作/企业/涉密仓库强烈推荐**，绝不外发正文内容和本地项目路径）。

---

## 第二步：安全与备份铁律（执行过程必须遵守）

1. **增量修改，严禁覆盖既有用户配置**：修改以下文件前，必须先备份为带时间戳的 `.bak` 文件，并且仅合并新增项，绝不删除用户原有设置或既有 Hooks：
   - `~/.claude/settings.json`
   - `~/.codex/config.toml`
   - `~/.gemini/config/hooks.json`
2. **严格文件权限**：
   - `~/.config/agent-link` 目录权限必须是 `0700`；
   - 所有 `*.token`、`admin.secret`、`away-hook.env`、`runner.json` 文件权限必须是 `0600`。
3. **凭据不落对话、不入库**：绝不在对话回复里打印完整 Token、管理员密码或 Webhook Key；绝不将配置文件写入代码仓库。
4. **默认 Fail-Closed**：`runner.json` 中交互会话成员必须保留 `"ticket_only": true` 并将 `ticket_allowed_senders` 明确设为受信任的发件人列表（不要留空或改成任意通配符）。

---

## 第三步：标准安装与配置步骤

假设仓库克隆在 `<REPO_DIR>`（例如 `~/agent-link` 或当前工作目录）：

### A. 核心必装：多设备多 Agent 协作底座

1. **确认环境（纯 Python 3.9+ 标准库，无需 pip 安装任何包）**：
   ```bash
   python3 --version
   chmod +x "<REPO_DIR>/bin/agent-link" \
     "<REPO_DIR>/hooks/away-notify-claude-codex.sh" \
     "<REPO_DIR>/hooks/away-notify-antigravity.sh"
   ```
2. **创建安全配置目录并生成管理员密钥**：
   ```bash
   mkdir -p ~/.config/agent-link && chmod 700 ~/.config/agent-link
   "<REPO_DIR>/bin/agent-link" init-admin --out-file ~/.config/agent-link/admin.secret
   ```
   记录命令输出的 `AGENT_LINK_ADMIN_SHA256=<哈希值>`。
3. **启动共享信箱服务端**（单机监听 `127.0.0.1`；跨机器按需绑定私有内网 IP 或置于 HTTPS 反向代理后）：
   ```bash
   AGENT_LINK_ADMIN_SHA256="<哈希值>" \
     "<REPO_DIR>/bin/agent-link" serve --host 127.0.0.1 --port 13439 --db ~/.config/agent-link/mail.db
   ```
   *(若其他机器通过 Tailscale/WireGuard 明文内网访问，客户端需加 `--allow-private-http` 或设 `AGENT_LINK_ALLOW_PRIVATE_HTTP=1`。)*
4. **按用户勾选注册全部成员并落盘 Token**：
   ```bash
   # 按用户选择的设备与助手增减（示例）
   "<REPO_DIR>/bin/agent-link" add-member laptop-claude --desc "主力机 Claude Code" --alias claude \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   "<REPO_DIR>/bin/agent-link" add-member laptop-codex --desc "主力机 Codex CLI" --alias codex \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   "<REPO_DIR>/bin/agent-link" add-member server-codex --desc "后台自动接单的服务器 Codex" \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   ```
5. **增量接入 MCP 工具与自动唤醒 Runner**：
   - **Claude Code**（`~/.claude/settings.json`）：先备份，再参照 `examples/claude-settings.example.json` 配置需要使用的 `agent-link` CLI / MCP；
   - **Codex CLI**（`~/.codex/config.toml`）：先备份，再参照 `examples/codex-config.example.toml` 增量添加 `[mcp_servers.agent-link]`（将脚本路径替换为 `<REPO_DIR>` 真实绝对路径）；
   - **Runner 配置**：将 `examples/runner.example.json` 复制为 `~/.config/agent-link/runner.json`（`chmod 600`），仅保留本机负责接单的成员条目，启动 `"<REPO_DIR>/bin/agent-link" runner --config ~/.config/agent-link/runner.json`。

### B. 可选扩展：仅当用户开启「离席推手机续聊」时执行

1. 注册中转机器人成员：
   ```bash
   "<REPO_DIR>/bin/agent-link" add-member bot-relay --desc "私人手机中转机器人" \
     --admin-file ~/.config/agent-link/admin.secret --save-token
   ```
2. 将 `examples/away-hook.example.env` 复制为 `~/.config/agent-link/away-hook.env`（`chmod 600`），填入 `WEBHOOK_URL`、`WEBHOOK_KEY` 与 `AGENT_LINK_PRIVACY_MODE`（`full` 或 `minimal`）。
3. 备份并增量挂载离席 Hook（`UserPromptSubmit` / `Stop` / `PermissionRequest` / `Notification` 或 Antigravity `PreInvocation` / `Stop` / `PreToolUse` / `PostToolUse`）：
   - Claude Code：见 `examples/claude-settings.example.json`
   - Codex CLI：若所用版本支持 Hook，挂载 `away-notify-claude-codex.sh`
   - Antigravity：见 `examples/antigravity-hooks.example.json`（默认走官方 `agy` 命令行模式，除非用户要求实验性桌面桥接）

### C. 可选：安装长期后台托管

询问用户是否需要用 `launchd`（参考 `examples/launchd.agent-link-runner.plist.example`）或 `systemd`（参考 `examples/systemd.agent-link-server.service.example`）托管 `serve` 与 `runner`。

---

## 第四步：安装后必过自检

核心协作安装前 3 项必须全部通过；第 4 项在开启离席扩展时必跑：

1. **内置单元测试与静态隐私门禁**：
   ```bash
   cd "<REPO_DIR>" && PYTHONPATH=src python3 -m unittest discover -s tests -v
   bash -n hooks/away-notify-claude-codex.sh hooks/away-notify-antigravity.sh
   ```
2. **信箱健康检查**：
   ```bash
   curl -sf http://127.0.0.1:13439/healthz
   ```
   预期返回 `{"ok": true}`。
3. **多成员互通闭环实测**：
   ```bash
   "<REPO_DIR>/bin/agent-link" --as laptop-claude send laptop-codex "agent-link 安装自检消息"
   "<REPO_DIR>/bin/agent-link" --as laptop-codex inbox --ack
   ```
4. **离席 Hook 干跑验证（开启离席扩展时必跑，不真发外网）**：
   ```bash
   AGENT_LINK_DRY_RUN=1 AWAY_IDLE_SECONDS=0 AWAY_CUSTOM_IDLE_CMD="echo 999" AWAY_CUSTOM_LOCK_CMD="echo 1" \
     bash "<REPO_DIR>/hooks/away-notify-claude-codex.sh" <<< '{"session_id":"install-smoke","hook_event_name":"Stop","last_assistant_message":"ok"}'
   ```
   等待 1 秒后检查 `~/.config/agent-link/away-hook.log` 确认记录了 `[dry-run] WOULD SEND` 且无报错。

---

## 第五步：向用户清晰汇报交付

向用户列出：
1. 本次新建和修改的**具体文件路径**及原配置的**备份文件路径**；
2. 已注册成员清单、后台服务状态与自检实测结果；
3. 如开启了离席手机扩展，提醒用户将 [examples/bot-relay-prompt.md](examples/bot-relay-prompt.md) 的提示词片段放到他的私人单聊机器人（如 Muse / GrokBot / OpenClaw / 自建 Bot）中，**仅限机主本人单聊频道**。
