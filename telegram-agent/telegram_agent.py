#!/usr/bin/env python3
"""
telegram_agent.py — the "agent half" of the speaches-in-a-box demo.

WHAT THIS IS
------------
A minimal, dependency-light bridge that turns a Telegram bot into a
voice-driven agent. It ties together three pieces:

    Telegram voice note  ->  speaches STT (OpenAI-compatible)  ->  agent CLI  ->  reply

The whole point of the demo is that speaches speaks the OpenAI audio API, so
transcription is a plain multipart POST to /audio/transcriptions — no vendor
SDK, no cloud, nothing but `requests`. Swap `WHISPER_BASE_URL` for OpenAI's and
the same code works against the hosted API.

THE LOOP (see main())
---------------------
  1. Long-poll getUpdates for new messages (tracking an offset so we only see
     each update once).
  2. When a message carries a `voice` (or `audio`) attachment, getFile -> download
     the .ogg from the Telegram file API to a temp file.
  3. Transcribe it by POSTing the audio to speaches' /audio/transcriptions.
  4. Echo the transcript back so the user sees what STT heard.
  5. Pipe the transcript to AGENT_CMD (default `claude -p`) as a subprocess and
     capture stdout — that's the agent's answer.
  6. Send the answer back with sendMessage, chunked to Telegram's 4096-char cap.

An allowlist (ALLOWED_USER_IDS) gates who the bot will talk to — a bot token is
a bearer credential, so never run this open to the world.

HOW TO RUN
----------
    cp .env.example .env        # then edit it
    set -a; . ./.env; set +a    # export the vars
    pip install -r requirements.txt
    python telegram_agent.py

Requires: a running speaches container (see the parent repo), a Telegram bot
token from @BotFather, and an agent CLI on PATH (e.g. Claude Code).
"""

import os
import sys
import subprocess
import tempfile

import requests

# ---------------------------------------------------------------------------
# Config — everything comes from the environment so nothing is baked into code.
# ---------------------------------------------------------------------------

# Telegram bot token from @BotFather. Required — this is the bot's identity.
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

# speaches (or any OpenAI-compatible) transcription endpoint. Point this at
# https://api.openai.com/v1 and drop in an API key to use the hosted service.
WHISPER_BASE_URL = os.environ.get("WHISPER_BASE_URL", "http://localhost:8771/v1").rstrip("/")

# Which Whisper model speaches should load for transcription.
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "Systran/faster-whisper-base")

# Comma-separated numeric Telegram user IDs allowed to use the bot.
# Message @userinfobot on Telegram to find your own ID. Empty = allow nobody.
ALLOWED_USER_IDS = {
    uid.strip()
    for uid in os.environ.get("ALLOWED_USER_IDS", "").split(",")
    if uid.strip()
}

# The command the transcript is piped to. `claude -p <prompt>` runs Claude Code
# headlessly and prints the answer to stdout. Swap this for ANY CLI that takes a
# prompt as its final argument and prints a response (e.g. `ollama run llama3`,
# `sgpt`, or your own script) — the bridge just captures stdout.
AGENT_CMD = os.environ.get("AGENT_CMD", "claude -p")

# Spoken language hint for Whisper (ISO-639-1). "en" for English.
STT_LANGUAGE = os.environ.get("STT_LANGUAGE", "en")

# Optional prompt string passed to Whisper. Whisper uses it as a decoding hint,
# so seeding it with your domain jargon / names / acronyms biases transcription
# toward spelling them correctly (e.g. "Kubernetes, Terraform, speaches, tbot").
STT_PROMPT = os.environ.get("STT_PROMPT", "")

# Max seconds to let the agent run before giving up. Long agent tasks (web
# research, big refactors) may need this raised well above the default.
AGENT_TIMEOUT_SECONDS = int(os.environ.get("AGENT_TIMEOUT_SECONDS", "600"))

API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"
FILE_BASE = f"https://api.telegram.org/file/bot{BOT_TOKEN}"
TELEGRAM_MSG_LIMIT = 4096  # Telegram rejects sendMessage bodies longer than this.


# ---------------------------------------------------------------------------
# Telegram helpers
# ---------------------------------------------------------------------------

def send_message(chat_id, text):
    """Send text to a chat, splitting on Telegram's 4096-char limit."""
    text = text or "(no output)"
    for i in range(0, len(text), TELEGRAM_MSG_LIMIT):
        chunk = text[i:i + TELEGRAM_MSG_LIMIT]
        requests.post(
            f"{API_BASE}/sendMessage",
            json={"chat_id": chat_id, "text": chunk},
            timeout=30,
        )


def download_voice(file_id, dest_path):
    """Resolve a Telegram file_id to a path and download it to dest_path."""
    # getFile turns the opaque file_id into a temporary file_path on Telegram.
    resp = requests.get(f"{API_BASE}/getFile", params={"file_id": file_id}, timeout=30)
    resp.raise_for_status()
    file_path = resp.json()["result"]["file_path"]

    # The actual bytes live under the file API, not the bot API.
    audio = requests.get(f"{FILE_BASE}/{file_path}", timeout=120)
    audio.raise_for_status()
    with open(dest_path, "wb") as fh:
        fh.write(audio.content)


# ---------------------------------------------------------------------------
# Speech-to-text (OpenAI-compatible /audio/transcriptions)
# ---------------------------------------------------------------------------

def transcribe(audio_path):
    """POST the audio to speaches and return the recognized text."""
    with open(audio_path, "rb") as fh:
        # Multipart form: the file plus the same fields the OpenAI audio API
        # takes. Any OpenAI SDK produces an identical request — this is just it
        # spelled out with `requests`.
        resp = requests.post(
            f"{WHISPER_BASE_URL}/audio/transcriptions",
            files={"file": ("voice.ogg", fh, "audio/ogg")},
            data={
                "model": WHISPER_MODEL,
                "language": STT_LANGUAGE,
                "prompt": STT_PROMPT,
            },
            timeout=300,
        )
    resp.raise_for_status()
    return resp.json().get("text", "").strip()


# ---------------------------------------------------------------------------
# Agent invocation
# ---------------------------------------------------------------------------

def run_agent(prompt):
    """Pipe the transcript to AGENT_CMD and return its stdout."""
    # AGENT_CMD is split on whitespace and the prompt appended as the final arg,
    # so `claude -p` becomes ["claude", "-p", "<transcript>"].
    argv = AGENT_CMD.split() + [prompt]
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=AGENT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return f"(agent timed out after {AGENT_TIMEOUT_SECONDS}s)"
    except FileNotFoundError:
        return f"(agent command not found: {argv[0]!r} — is it on PATH?)"

    out = (result.stdout or "").strip()
    if not out:
        # Surface stderr so misconfiguration doesn't fail silently.
        err = (result.stderr or "").strip()
        return f"(agent produced no output){chr(10) + err if err else ''}"
    return out


# ---------------------------------------------------------------------------
# Message handling
# ---------------------------------------------------------------------------

def handle_message(message):
    """Process one Telegram message: voice -> STT -> agent -> reply."""
    chat_id = message["chat"]["id"]
    user_id = str(message.get("from", {}).get("id", ""))

    # Allowlist gate. A bot token is a bearer credential; only talk to known IDs.
    if user_id not in ALLOWED_USER_IDS:
        print(f"ignoring message from non-allowlisted user {user_id}", file=sys.stderr)
        return

    # Accept either a voice note or a plain audio file.
    audio = message.get("voice") or message.get("audio")
    if not audio:
        send_message(chat_id, "Send me a voice note and I'll transcribe it and answer.")
        return

    # Download -> transcribe -> echo -> agent -> reply.
    with tempfile.NamedTemporaryFile(suffix=".ogg", delete=True) as tmp:
        download_voice(audio["file_id"], tmp.name)
        transcript = transcribe(tmp.name)

    if not transcript:
        send_message(chat_id, "(couldn't transcribe that — try again?)")
        return

    # Echo what STT heard so the user can see any mis-hearings.
    send_message(chat_id, f"heard: {transcript}")

    reply = run_agent(transcript)
    send_message(chat_id, reply)


# ---------------------------------------------------------------------------
# Main long-poll loop
# ---------------------------------------------------------------------------

def main():
    if not BOT_TOKEN:
        sys.exit("TELEGRAM_BOT_TOKEN is required (get one from @BotFather).")
    if not ALLOWED_USER_IDS:
        print(
            "WARNING: ALLOWED_USER_IDS is empty — the bot will ignore everyone. "
            "Set it to your numeric Telegram user ID.",
            file=sys.stderr,
        )

    print(f"telegram_agent up. STT={WHISPER_BASE_URL} model={WHISPER_MODEL} agent={AGENT_CMD!r}")

    offset = None  # getUpdates offset: acknowledges everything up to this id.
    while True:
        try:
            # Long-poll: the request blocks up to `timeout` seconds until an
            # update arrives, so we're not hammering the API in a tight loop.
            resp = requests.get(
                f"{API_BASE}/getUpdates",
                params={"timeout": 30, "offset": offset},
                timeout=40,
            )
            resp.raise_for_status()
            updates = resp.json().get("result", [])
        except requests.RequestException as exc:
            print(f"getUpdates error: {exc}", file=sys.stderr)
            continue

        for update in updates:
            # Advance the offset past this update so we never re-process it.
            offset = update["update_id"] + 1
            message = update.get("message")
            if not message:
                continue
            try:
                handle_message(message)
            except Exception as exc:  # keep the loop alive on per-message errors
                print(f"error handling message: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
