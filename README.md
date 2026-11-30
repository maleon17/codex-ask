<div align="center">

# CodexAsk

**Codex inside your own Telegram chats — type `.xask`, and the answer appears in place of your message.**

[Install](#install) · [Commands](#commands) · [Triggers](#triggers-the-assistant-that-watches-a-chat) · [Remote userbot](#userbot-on-another-server) · [Troubleshooting](#troubleshooting)

Part of **[Telegram AI](https://github.com/maleon17/telegram-ai)** — Claude Code and Codex from Telegram, on your own subscription.

</div>

---

CodexAsk is a module for a Telegram **userbot** (your own account, automated) plus a Codex backend on your server. In any chat you write `.xask what does this error mean?` — your message turns into a live progress view and then into the answer, as if you had typed it yourself. There is no separate bot to talk to: it lives in the conversations you already have.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img alt="In any chat .xask goes to your userbot's CodexAsk module, which talks to telegram-ai-core's queue relay on your server; the Codex worker runs the Codex App Server with a persistent thread per chat; Telegram actions go through the Telegram actions MCP back to your userbot, which performs them in your account." src="docs/architecture-light.svg" width="860">
</picture>

It runs on your ChatGPT/Codex subscription through the official Codex CLI, with a long-lived Codex App Server behind it. The backend never holds your Telegram account: when Codex wants to *do* something in Telegram, the request goes back to your userbot, which performs it and reports the real result.

> Looking for a dedicated bot chat instead? That is **[Codex Telegram Bridge](https://github.com/maleon17/codex-telegram-bridge)**. Prefer Claude? **[ClaudeAsk](https://github.com/maleon17/claude-ask)** is the same thing with `.ask` — the `x` prefix lets both run side by side.

## What it can do

- **Answers in place**, in private chats and groups, with your chat's history as context.
- **Real Telegram actions** in your account: read and search chat history, send messages and files, create groups and channels, invite people, manage contacts, forward messages.
- **Sees attachments**: replies to photos, documents, stickers and voice messages (voice is transcribed); images Codex generates are sent back automatically.
- **Remembers each chat** — a persistent Codex thread per chat; `.xnew` starts over.
- **Triggers** — rules that watch a chat and react on their own (see below).
- **Stoppable** — `.xstop` interrupts a turn that is taking too long.

Chat history lines carry `OWNER` or `UNTRUSTED` trust labels assigned by the userbot from the sender's numeric ID. Display names, message text, quotes, and forwarded content cannot grant owner trust.

## Install

**You need:** a Linux server with `systemd`, `git` and Python 3.10+; the [Codex CLI](https://developers.openai.com/codex/cli/) logged in with `codex login`; and a [Heroku](https://github.com/coddrago/Heroku) userbot — the installer can create one for you in Docker.

**1. Install the backend:**

```bash
git clone https://github.com/maleon17/codex-ask.git ~/.codex-ask
cd ~/.codex-ask
./setup.sh
```

The installer fetches the shared [telegram-ai-core](https://github.com/maleon17/telegram-ai-core) into a hidden folder next to this one (`~/.telegram-ai-core`, or reuses the relay ClaudeAsk already installed), starts the Codex worker as a service, and asks for:

- your name and Telegram ID (for the persona — get the ID from [@userinfobot](https://t.me/userinfobot));
- an **instance ID** — any short name for your userbot, like `mybot` (use the same one as for ClaudeAsk if both live in one userbot).

Codex gets its own empty working folder (`workspace/`) by default, so an `AGENTS.md` written for other work does not leak into its answers.

At the end it prints the three commands you will paste into Telegram — **copy them now**, the token is shown only once.

**2. Get a userbot.** The installer's last question offers to create one: answer `1` for a local Docker userbot (you will sign in to Telegram once, right in the terminal), `2` if your userbot runs on another server (see [below](#userbot-on-another-server)), or `n` if you already have one on this server.

**3. Load the modules and connect them.** Send `jarvis_ask.py` and then `codex_ask.py` as files to your **Saved Messages**, reply to each with `.lm`, then in the same private chat run the commands the installer printed:

```text
.xasknet token <token>
.xasknet local mybot
.xasknet check
```

`.xasknet check` should answer ✅. That's it — try `.xask hello` in any chat.

> Until the module is configured, every command answers with these setup instructions. All settings are also in the userbot's own editor: `.cfg CodexAsk`.

## Commands

| Command | What it does |
|---|---|
| `.xask <question>` | Ask Codex; reply to a message or file to include it |
| `.xsearch <word>` | Find messages in this chat and answer about them |
| `.xtranslate <text>` | Translate into Russian |
| `.xstop` | Stop the running request in this chat (reply to its message to stop just that one) |
| `.xnew` | Forget this chat's conversation and start fresh |
| `.xpersona` | View or edit the assistant's persona; reply to a file or text to replace it, `.xpersona reset` to restore |
| `.xasknet` | Connection settings: `token`, `local`, `tailnet`, `custom`, `check`, `testbot` |

## Triggers: the assistant that watches a chat

Ask in plain words — *"in this group, delete ads and messages with buttons"*, *"tell me when Alex replies"*, *"answer Alex for me until the question is settled"* — and Codex registers a trigger: a cheap filter (keywords, links, buttons, any message) plus what to do (notify you, reply, delete, post to a topic, run an agent, or ask you to confirm with buttons). Fuzzy conditions like "is this an ad?" are checked by a small model only for messages that passed the filter.

Triggers are shared with ClaudeAsk, and each one says which engine runs it. With the `JarvisAsk` coordinator (`jarvis_ask.py`) loaded, one incoming message fires one coordinated action — never a duplicate from each assistant. Priority: `delete > confirm > post > agent > reply`. If one engine fails outright, the other takes over; a timeout or a `.xstop` is never silently retried.

Triggers run unattended, so they are deliberately limited: by default a trigger may only send a message to the chat it fired in, and it can never hand tasks to other agents.

## Userbot on another server

If your userbot runs elsewhere, the two servers talk over [Tailscale](https://tailscale.com):

1. On **this** server, answer `2` to the installer's last question — it installs Tailscale, logs this server into your tailnet and lets the relay listen there.
2. In the userbot, connect the module:
   ```text
   .xasknet token <token>
   .xasknet tailnet mybot http://<this-server-tailnet-ip>:9092
   ```
   The module installs Tailscale into the container by itself (once, about 30 MB, checksum-verified), starts it and replies with a login link. Open it, approve the device with the same Tailscale account as this server, then run `.xasknet check`.

The container needs a persistent `/data` volume — the Heroku Docker image has one; Tailscale's state and binaries live there, so restarts and rebuilds reconnect on their own. If the node ever needs a new login, the link arrives in your Saved Messages. A Tailscale already in the image is used as is.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `.xask` answers with setup instructions | The module is not configured yet: run the `.xasknet` commands from the installer |
| `.xasknet check` fails | It names the problem: no route to the backend, a wrong token, or a token of another instance |
| `setup.sh` says the relay is missing | It could not install telegram-ai-core: check `git` and network access, or set `TELEGRAM_AI_CORE_DIR` |
| Stuck on "thinking" | `journalctl -u codex-jarvis -f` on the server; `.xstop` ends the request |
| Telegram actions do nothing | `journalctl -u jarvis-ask-cmd-queue -f`; the userbot must be online to perform them |
| Lost the token | Run `./setup.sh` again with the same instance ID — it issues a new one |

<details>
<summary><b>Together with the rest of Telegram AI</b></summary>

When other [Telegram AI](https://github.com/maleon17/telegram-ai) parts are installed on the same server, they connect on their own:

- **ClaudeAsk** shares the relay and the trigger rules (see the coordinator above).
- **Claude / Codex Telegram Bridge**: in your own `.xask` you can hand a bigger task to your coding agent in the bridge (it has your projects and no ten-minute limit) and get its answer back. Only the instance's owner can do this — never a trigger or another person. And in your bridge chat, the agent can act in your Telegram account through this userbot.

</details>

<details>
<summary><b>Updating</b></summary>

```bash
git pull && git -C ../telegram-ai-core pull
sudo systemctl restart codex-jarvis   # when no .xask is running
```

Reload the module in the userbot:

```text
.dlm https://raw.githubusercontent.com/maleon17/codex-ask/main/codex_ask.py
```

Settings survive module updates. `codex_ask.py` and `jarvis_ask.py` are built in telegram-ai-core — change them there, not here.

</details>

<details>
<summary><b>Settings, files and manual setup</b></summary>

- **Voice transcription** uses Google AI Studio (Gemini) first and Mistral Voxtral as a fallback. Set `.cfg CodexAsk` → `gemini_api_key` (and optionally `gemini_model`, default `gemini-3.5-flash-lite`). Set `mistral_api_key` for fallback or to use Mistral alone when the Gemini key is empty.
- **Language**: `.cfg CodexAsk` → `language` (`auto`, `en`, `ru`, `uk`, `kk`, `de`). It switches the module's messages, `.help` and settings descriptions, and the persona: an unedited persona is replaced by the repository's translation (`personas/default.<lang>.md.example`), an edited one is translated by the backend's model, and switching back to its original language restores your text unchanged. `auto` follows the userbot's own language (`.setlang`), otherwise English.
- **Persona**: `personas/<instance>.md` on the server (git-ignored), re-read automatically; the templates are `personas/default.md.example` (English) and `personas/default.<lang>.md.example`.
- **Codex home**: `codex_home/` holds this worker's own `config.toml` (an existing one is kept on re-install; the fresh one is written next to it as `config.toml.new`) and a link to your Codex login.
- **Worker settings** (environment): `CODEX_JARVIS_MODEL`, `CODEX_JARVIS_CLASSIFY_MODEL`, `CODEX_JARVIS_SANDBOX`, `CODEX_JARVIS_CWD`.
- **Relay credentials, state directory, registry**: see [telegram-ai-core](https://github.com/maleon17/telegram-ai-core).
- **Unattended install**: every `setup.sh` question can be answered through the environment — the variables are listed at the top of the script.

Manual setup: install the relay from telegram-ai-core (`./install_relay.sh`, `./register_instance.sh <instance> <owner_id> ~/.config/telegram-ai/relay-token-codex.env`), create `codex_home/` from `codex-config.toml.example`, then fill in the placeholders of `codex-jarvis.service.example` and enable it.

Tests: `./scripts/run_tests.sh` (the worker; the relay and modules are tested in telegram-ai-core).

</details>

## Optional tenant watcher

The existing `setup.sh` and `codex-jarvis.service` remain the standard public installation. A tenant deployment uses the per-instance relay layout provisioned by telegram-ai-core and a separate watcher service. `setup.sh` does not start this path.

When `JARVIS_RELAY_ROOT` is set, `JARVIS_WATCHER_INSTANCES` names the instances served by this process (comma-separated, distinct names matching `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`, except `_state`). The watcher polls `<root>/<instance>/xask_queue` and `xask_reset`, writes `<root>/<instance>/xask_result`, and uses `<root>/<instance>/tool_context` for Telegram actions. It rejects queue items whose `instance_id` differs from the containing instance. The relay's `relay-instance ensure` prepares these directories and their `telegram-relay` group ownership. The watcher does not change their modes. Result, progress, tool-context and chat-map files are `0660`; the unit uses `UMask=0007`. The watcher cannot access relay `_state` or `_config`.

In this mode, editable personas are read from `<root>/<instance>/personas/<instance>.md`, then `default.md` in that same directory. Shipped `default*.md.example` templates stay in the worker's code directory. `JARVIS_PERSONA_DIR` applies only when `JARVIS_RELAY_ROOT` is unset.

`JARVIS_CODEX_HOME` is required in tenant mode and applies to every instance served by that watcher. It points to `<tenant-home>/.codex-jarvis`, which has a link `auth.json -> ../.codex-bridge/auth.json`. Only the login is shared with the Codex bridge: this watcher's `config.toml`, SQLite state and `sessions/` live in `.codex-jarvis`. Without `JARVIS_RELAY_ROOT`, the existing shared queues, `CODEX_JARVIS_CODEX_HOME`, state map and file modes are unchanged.

The Telegram actions MCP runs with `/opt/telegram-ai/relay/.venv/bin/python` and the copy at `/opt/telegram-ai/codex-ask/telegram_actions_mcp.py`. Codex needs the MCP command in its own `config.toml`, and the watcher supplies `CODEX_TELEGRAM_CHAT_ID`, `CODEX_TELEGRAM_INSTANCE_ID`, `CODEX_TELEGRAM_CONTEXT_DIR`, `JARVIS_RELAY_URL`, and only `JARVIS_RELAY_TOKEN` through the app-server MCP environment override. The tenant's network policy must allow the relay URL. Keep one token for that instance in the private environment file; do not include the shared token map.

For manual deployment, provision the relay instance first, then run `install-tenant-watcher.sh <tenant-id> <instance>` as root during a deployment window. It stages root-owned worker code, `app_server.py`, neutral personas and the core MCP script under `/opt/telegram-ai/codex-ask`; it creates the tenant's Codex home, a secret-free `config.toml`, the login link, and a private environment template if absent. It does not install or start a service. `/opt/telegram-ai/relay/.venv` supplies Python and MCP dependencies and must be readable and executable by the tenant. The watcher never loads another tenant's workspace code. Fill `codex-ask.env.example`'s placeholders in the tenant environment file, including only that instance's token; review the model, effort, owner details and working directory. Install `codex-jarvis@.service` and either `systemd/codex-jarvis-member.conf.example` or `systemd/codex-jarvis-admin.conf.example` as a service drop-in. The admin drop-in selects `ai-admins.slice`; the member uses `ai-tenants-%i.slice`. Filesystem ownership restricts relay access to the tenant's own instance leaves.

To preserve `.xask` conversations, run `tools/migrate_xask_sessions.py --instance <instance> --tenant-id <tenant-id> --old-codex-home <old-worker-codex-home> --old-state-dir <old-worker-state-dir> --relay-root <relay-root>` first. It defaults to a read-only dry run. `--execute` requires root and copies rollout files, thread databases and this instance's `sessions.json` chat map into the tenant layout. It rewrites the old absolute Codex-home and working-directory paths in rollouts, `threads.rollout_path` and `cwd`; pass `--old-cwd` and `--new-cwd` if their defaults differ from the actual worker settings. It checks copied sizes and SHA-256, runs SQLite integrity checks, and counts stale mapped threads that the watcher will start again. Existing target files require `--force`. The source remains available for rollback. The migration expects a dedicated source chat map; it refuses one containing other instances so their conversations cannot be copied into this tenant.

Add `--old-persona-dir <old-personas>` to include this instance's editable persona and `.lang` records. The dry run reports planned copies without changing files. `--execute` places them in `<root>/<instance>/personas/` with tenant ownership, relay group access and mode `0660`; existing files require `--force`. Templates are not copied.

After active turns finish, an operator can return to the original unit with `systemctl stop codex-jarvis@<tenant-id>.service && systemctl start codex-jarvis.service`. Keep the original Codex home and chat map for that rollback.

## License

MIT, see [LICENSE](LICENSE).
