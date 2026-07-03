# telegram-agent

The **agent half** of speaches-in-a-box: a ~150-line bridge that turns a
Telegram bot into a voice-driven agent. Speak a voice note, get an answer back.

## Architecture

```
Telegram voice note
      │  getFile + download .ogg
      ▼
speaches STT  ──  POST /audio/transcriptions  (OpenAI-compatible)
      │  transcript text
      ▼
agent CLI  ──  transcript piped to AGENT_CMD (default: claude -p)
      │  stdout
      ▼
Telegram sendMessage  ──  the agent's reply (chunked to 4096 chars)
```

Because speaches speaks the OpenAI audio API, transcription is a plain
multipart `POST` — no vendor SDK, all local. Repoint `WHISPER_BASE_URL` at
`https://api.openai.com/v1` and the exact same code hits the hosted API.

## Prerequisites

- A running **speaches** container — see the parent repo's `docker-compose.yml`.
- A **Telegram bot token** from [@BotFather](https://t.me/BotFather) (`/newbot`).
- An **agent CLI** on your PATH that reads a prompt and prints a response.
  The default is [Claude Code](https://docs.claude.com/en/docs/claude-code)
  (`claude -p`), but `AGENT_CMD` is swappable for anything —
  `ollama run llama3`, a shell-GPT tool, or your own script.

## Configure & run

```bash
cp .env.example .env          # then edit: bot token, allowlist, endpoint
set -a; . ./.env; set +a      # export the vars
pip install -r requirements.txt
python telegram_agent.py
```

Send the bot a voice note. It transcribes it, echoes what it heard, runs the
agent, and replies.

## Notes

- **`AGENT_CMD` is swappable.** Any command that takes a prompt as its final
  argument and prints a response works — the bridge just captures stdout.
- **`ALLOWED_USER_IDS` is a security gate.** A bot token is a bearer
  credential; never leave the allowlist empty in a way that exposes the agent.
  Message [@userinfobot](https://t.me/userinfobot) to find your numeric ID.
- **`STT_PROMPT`** biases Whisper toward your domain vocabulary — seed it with
  names, acronyms, and jargon you use often for better transcription.
