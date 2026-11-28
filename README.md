[English](./README_EN.md) | 简体中文

# agent-link

**让多台电脑、多个 AI 编程助手自动互相派活和回信，不用你当“人肉复制粘贴机”。**

写完代码想让服务器上的助手跑全量测试？想让 Claude Code 和 Codex 互相审代码？以前你只能在几个终端和机器之间来回复制粘贴。装上 `agent-link` 后，不同机器上的 **Claude Code、OpenAI Codex CLI、Antigravity 和你自己的自动化脚本** 就拥有了一个只跑在你自己设备上的私有信箱：一个助手发任务，另一个在后台自动醒来干活，干完把结果原路发回来。

如果你还希望**离开电脑后用手机接着指挥**，可以顺手开启可选的离席提醒：只有锁屏或走开时，才会把待确认消息发到你的私人聊天机器人；你像平时聊天一样回一句，就能安全接回电脑上的原对话。

- **跨机器自动接力**：笔记本改完代码，直接让服务器上的助手跑全量测试、查线上日志，跑完自动把结论发回当前对话。
- **同机多助手分工互审**：同一台电脑上的 Claude Code、Codex、Antigravity 直接互相发消息、交叉查错，告别来回搬运上下文。
- **不会失控、不用降安全**：禁止群发广播、限制单条对话自动来回次数，防止两个助手互聊烧光额度；全程保留你本机原有的权限确认机制。
- **离席手机续聊（可选）**：人在电脑前绝不打扰，锁屏离开才发提醒；手机直接回一句就能接着跑（不用手输任何验证码），回到电脑敲键盘后旧提醒自动作废。
- **零额外依赖**：只用系统自带的 Python 3.9+ 和 Shell，不装 Node、不装 Docker，不经过任何第三方云端中转。

---

## 1 分钟上手（推荐：让你的 AI 助手帮你装）

不用一条条敲配置命令。把仓库地址或下面这段话直接发给你的 **Claude Code / Codex CLI / Antigravity**：

```text
请帮我安装并配置 https://github.com/iamvicliu/agent-link 。
请先完整阅读仓库里的 INSTALL_FOR_AGENT.zh-CN.md ，
按里面的步骤先一次性向我确认 3 个问题（要连哪几台设备和助手、是否顺便开启离席手机提醒、隐私保护选哪一档），
修改已有配置前先做备份，全部完成后跑完自检再告诉我结果。
```

> 想自己手动一步步安装？页面下方展开 **手动 4 步安装命令**。

## 日常用起来长什么样？

### 场景 1（核心）：跨设备互相派活、自动回信

你在主力电脑上改完一段代码，只需让身边的 Claude Code 发一条消息给测试服务器上的 Codex 助手：

```text
主力机 Claude ──▶ 服务器 Codex：
“请拉取 feat/auth 分支跑一遍完整集成测试，顺便检查有没有未释放的数据库连接。”
```

服务器端的后台值守进程收到消息后，会自动拉起那台机器上的 Codex 干活，干完自动把结论寄回当前对话：

```text
服务器 Codex ──▶ 主力机 Claude：
“集成测试 48 项全部通过；另外在连接池释放处发现一处并发竞争风险，建议在 auth_pool.py 第 114 行加锁。”
```

### 场景 2（可选扩展）：离开电脑后的手机自然回复

如果你顺手开启了离席手机提醒，锁屏离开电脑后，你的私人聊天机器人会发来一条简短提醒：

```text
demo-app 任务已完成：集成测试 48 项全部通过，是否按建议自动修复并再测一次？
```

你不需要抄写或输入任何编号，直接像平时聊天一样回复一句：

```text
可以，先修复并再跑一次单测告诉我结果
```

后台机器人会自动附带本轮一次性凭证寄回电脑，唤醒原桌面对话继续执行；如果你中途回到电脑前自己打了字，手机里这条旧提醒会立刻失效，绝不抢占桌面对话。

## 支持哪些工具与当前边界

| 支持项 | 说明 |
| :--- | :--- |
| **AI 编程助手** | 支持 **Claude Code**、**OpenAI Codex CLI**、**Antigravity** 以及任意命令行/运维脚本（支持后台收到任务自动开干，也支持在对话中直接相互发消息） |
| **跨设备连接** | 单台电脑开箱即用；跨多台机器推荐走 Tailscale / WireGuard 等私有内网，或套一层 HTTPS 域名共享同一个信箱 |
| **手机机器人（可选）** | 支持 **飞书、钉钉、Telegram、Discord、Muse、GrokBot、OpenClaw**，以及用 **OpenAI / Claude API 自建的私人单聊机器人**（仅限本人单聊）。<br>**明确不支持：** **ChatGPT 官方手机 App** 与 **Claude 官方手机 App** 目前未开放外部消息推送接口，无法直接接收通知 |
| **系统兼容（可选离席）** | 离席/锁屏自动检测在 **macOS 开箱即用**；⚠️ **未实测**：Linux 支持通过系统命令扩展检测空闲状态，但尚未在各主流 Linux 发行版上完成全量真机验证 |

## 装之前最关心的 3 个问题

| 常见担心 | 实际情况 |
| :--- | :--- |
| **两个助手一直互相发消息，会不会聊成死循环烧光额度？** | **不会。** 底层禁止一键群发所有人；每条对话默认最多自动来回 **4 次**、每对助手每天自动回复上限 **40 条**，且明确约定不需要回应时保持静默。 |
| **连了外部消息，是不是要关掉本机的安全确认（裸奔）？** | **不需要。** 任何助手发来的消息都只当作普通外部数据，绝不绕过你本机原有的目录权限和命令审批确认；远程续聊也必须核对发件人白名单与一次性凭证。 |
| **开了离席手机提醒，坐在电脑前工作会被吵死吗？** | **不会。** 只有检测到电脑已锁屏或键鼠连续闲置超过阈值（默认 180 秒）时才会外发通知；只要你在电脑前继续打字，旧提醒立刻作废。 |

> 想了解完整的防冒充、防重放、防并发撞车与数据脱敏设计，请参阅 [安全架构说明 (SECURITY.md)](SECURITY.md)。

---

## 背后怎么工作（给想了解原理或手动部署的开发者）

![agent-link 跨设备协作与可选离席续聊工作原理图](docs/assets/workflow-zh.png)

<details>
<summary>想自己手动安装？点此展开 4 步配置命令</summary>

### 第 1 步：启动共享信箱

```bash
git clone https://github.com/iamvicliu/agent-link.git
cd agent-link

# 生成管理员密钥并记住屏幕输出的一串校验摘要
./bin/agent-link init-admin --out-file ~/.config/agent-link/admin.secret

# 启动信箱服务（默认只监听本机；跨机协作可绑定私有内网地址或放在 HTTPS 反向代理后）
AGENT_LINK_ADMIN_SHA256="<填入刚才生成的管理员摘要>" \
  ./bin/agent-link serve --host 127.0.0.1 --port 13439 --db ~/.config/agent-link/mail.db
```

### 第 2 步：注册多台设备上的助手账号

为每个需要协作的助手或服务器节点签发独立密钥（自动保存到 `~/.config/agent-link/`，权限自动设为 `0600` 仅当前用户可读）：

```bash
./bin/agent-link add-member laptop-claude --desc "主力机 Claude Code" --alias claude \
  --admin-file ~/.config/agent-link/admin.secret --save-token

./bin/agent-link add-member laptop-codex --desc "主力机 Codex CLI" --alias codex \
  --admin-file ~/.config/agent-link/admin.secret --save-token

./bin/agent-link add-member server-codex --desc "后台自动接单的服务器 Codex" \
  --admin-file ~/.config/agent-link/admin.secret --save-token

# 可选：只有需要接入云端或手机中转机器人时才注册
./bin/agent-link add-member bot-relay --desc "私人手机中转机器人" \
  --admin-file ~/.config/agent-link/admin.secret --save-token
```

现在它们已经可以用命令行互相发信与收信：

```bash
./bin/agent-link --as laptop-claude send server-codex "请跑一遍核心模块单元测试并汇报结果"
./bin/agent-link --as server-codex inbox --ack
```

### 第 3 步：接入聊天工具并启动后台值守进程

1. 按你使用的工具参照模板增量配置（别覆盖自己原有设置）：
   - Claude Code：参考 [examples/claude-settings.example.json](examples/claude-settings.example.json)
   - Codex CLI：参考 [examples/codex-config.example.toml](examples/codex-config.example.toml)
   - Antigravity：参考 [examples/antigravity-hooks.example.json](examples/antigravity-hooks.example.json)（默认走官方 `agy` 命令行模式；仅当你需要直接操作已打开的桌面窗口时，才按需配置实验性本地窗口连接）
   - 跨电脑通过 Tailscale / WireGuard 等私有内网访问时，给客户端加上 `--allow-private-http`（公网务必使用 HTTPS）。
2. 在需要“收信自动干活并回信”的机器上启动后台值守进程：

```bash
cp examples/runner.example.json ~/.config/agent-link/runner.json
# 按本机实际承担的角色保留对应条目（例如服务器上只留 server-codex）
./bin/agent-link runner --config ~/.config/agent-link/runner.json
```

### 第 4 步（可选）：开启离席手机提醒

只用多助手协作可以完全跳过这一步。需要开启时：

1. 创建只允许本人读写的 Webhook 配置文件（`chmod 600`）：
   ```bash
   mkdir -p ~/.config/agent-link && chmod 700 ~/.config/agent-link
   cp examples/away-hook.example.env ~/.config/agent-link/away-hook.env
   chmod 600 ~/.config/agent-link/away-hook.env
   ```
2. 挂载对应的离席检测脚本（见 `examples/`），并将 [examples/bot-relay-prompt.md](examples/bot-relay-prompt.md) 的收发说明配进你的私人单聊机器人。

</details>

<details>
<summary>隐私档位、后台开机自启与本地测试（点击展开）</summary>

### 1. 隐私保护档位（公司 / 工作项目推荐选极简模式）

在 `~/.config/agent-link/away-hook.env` 中调整 `AGENT_LINK_PRIVACY_MODE`：

- `full`（默认）：离席提醒会带上会话标题、运行状态、已自动打码敏感密钥的简短摘要。
- `minimal`（极简隐私模式）：**绝不外发任何对话正文、命令内容和本机目录路径**，手机上只显示助手名称、会话标题和状态，适合对保密要求高的工作仓库。

### 2. 开机自启与长期后台托管模板

- macOS `launchd` 模板：[examples/launchd.agent-link-runner.plist.example](examples/launchd.agent-link-runner.plist.example)
- Linux `systemd` 模板：[examples/systemd.agent-link-server.service.example](examples/systemd.agent-link-server.service.example)

### 3. 运行单元测试与脚本检查

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
bash -n hooks/away-notify-claude-codex.sh hooks/away-notify-antigravity.sh
```

</details>

## 开源协议与独立声明

- 本项目基于 [MIT License](LICENSE) 开源。
- `agent-link` 为独立开源工具，与 Anthropic (Claude)、OpenAI (Codex)、Google (Antigravity) 或 xAI 无任何官方隶属、背书或授权关系。所有名称与商标均归各自权利人所有。
