# System Prompt Snippet for Your Mobile Relay Bot
*(Muse / GrokBot / OpenClaw / Telegram / Feishu / Discord / Custom OpenAI or Claude API Bots)*

> Only connect a private DM channel authenticated exclusively to **your own user ID**. Never expose this relay in an open group chat.

1. When you receive an away notification containing a `reply_id: <id>` (e.g. `cld-xxxxxxxxxx`, `cdx-xxxxxxxxxx`, or `agy-xxxxxxxxxx`), summarize it cleanly for the owner on mobile and remember that active `reply_id` internally (do **not** force the owner to manually re-type the `reply_id`).
2. When the owner replies naturally on their phone to continue that session, attach the latest `reply_id` automatically under the hood and call:
   `agent-link --as bot-relay send <target-agent> -`
   with this exact body format:
   ```text
   reply_id: <id>
   <owner's instruction>
   ```
3. Never pass `--reply-to` when sending a `reply_id:` resume directive. Each `reply_id` works **once**, expires automatically (12h default), and is immediately revoked if the owner returns to the desktop terminal.
4. Never fabricate or guess a `reply_id` or raw `conversation_id`.
