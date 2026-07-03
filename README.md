# speaches-in-a-box

A portable, self-contained **speech-to-text + text-to-speech** service in one
Docker container. It runs [**speaches**](https://github.com/speaches-ai/speaches)
(an OpenAI-API-compatible server) so any OpenAI client can transcribe audio *and*
synthesize speech against a single endpoint — no cloud, no API keys, your data
stays on your box.

- **Speech-to-text** — `POST /v1/audio/transcriptions` (faster-whisper)
- **Text-to-speech** — `POST /v1/audio/speech` (Kokoro)

Everything is parametrized through `.env`. CPU works out of the box; a GPU is
optional.

## Prerequisites

- **Docker** with the **Compose** plugin (`docker compose version`).
- A CPU is enough (the default image is a CPU/`int8` build). An NVIDIA GPU is
  optional and only needed for heavier workloads (see [GPU](#gpu-optional)).
- ~2 GB disk for the two default models (cached in a Docker volume) and a few
  hundred MB RAM while a model is loaded.

## Quickstart

```bash
cp .env.example .env      # edit if you want to change the port/models
docker compose up -d
```

First boot downloads the two models into a persistent Docker volume (this can
take a couple of minutes). Watch progress with `docker compose logs -f speaches`.

## Endpoints

With the default `HOST_PORT=8771`, on the host running the container:

| Endpoint | Purpose |
|---|---|
| `GET  /health` | Liveness check (use this, not `/v1/models`) |
| `GET  /v1/models` | List available/loaded models |
| `POST /v1/audio/transcriptions` | Speech-to-text (multipart: `file`, `model`) |
| `POST /v1/audio/speech` | Text-to-speech (JSON: `model`, `voice`, `input`) |

## Models

| | id |
|---|---|
| **STT** | `Systran/faster-whisper-base` |
| **TTS** | `speaches-ai/Kokoro-82M-v1.0-ONNX-fp16` (default voice `af_heart`) |

Both are configurable in `.env` (`STT_MODEL` / `TTS_MODEL`) and are the ids
clients send as `model=<id>`. You can pull other faster-whisper or Kokoro model
ids from Hugging Face; larger STT models are more accurate but slower.

## How clients connect

Point any OpenAI-compatible client's **base URL** at:

```
http://<host>:8771/v1
```

The API key can be **any non-empty string** (e.g. `speaches`) — speaches does not
check it, but most OpenAI SDKs require the field to be set.

```python
from openai import OpenAI
client = OpenAI(base_url="http://<host>:8771/v1", api_key="speaches")
```

## Verify

Copy-paste these after `docker compose up -d` (replace `<host>` with the host, or
`localhost` if you're on the box). Adjust the port if you changed `HOST_PORT`.

```bash
# 1) Liveness
curl -fsS http://<host>:8771/health && echo "  <- healthy"

# 2) List models (should include the whisper + kokoro ids)
curl -fsS http://<host>:8771/v1/models

# 3) TTS: synthesize speech to an MP3, then transcribe it back
curl -fsS http://<host>:8771/v1/audio/speech \
  -H "Content-Type: application/json" \
  -d '{"model":"speaches-ai/Kokoro-82M-v1.0-ONNX-fp16","voice":"af_heart","input":"the quick brown fox","response_format":"mp3"}' \
  -o sample.mp3
ls -l sample.mp3

# 4) STT: transcribe the MP3 we just made (expect "the quick brown fox")
curl -fsS http://<host>:8771/v1/audio/transcriptions \
  -F "file=@sample.mp3" \
  -F "model=Systran/faster-whisper-base" \
  -F "response_format=json"
```

Models lazy-download on first use, so the very first request after a fresh start
may take longer while the model is fetched/loaded.

## Gotchas

- **HF cache ownership (bind mounts).** The speaches container runs as uid **1000**.
  This compose uses a **named volume** for the model cache, which Docker seeds with
  the correct ownership automatically — so it just works. **If you switch to a bind
  mount** (e.g. `./hf-hub-cache:/home/ubuntu/.cache/huggingface/hub`), you **must**
  `chown -R 1000:1000` the host directory first, or model downloads fail silently
  with a `PermissionError`, the cache stays empty, and `/v1/audio/speech` returns
  `404`.
- **Models lazy-download on first request.** Unless preloaded (the default), the
  first call for a given model pays a one-time download+load cost.
- **`WHISPER__TTL=-1` keeps the model loaded** so repeated requests are fast. Set a
  positive number of seconds if you'd rather evict idle models to reclaim RAM.
- **Use `/health` for liveness, not `/v1/models`.** `/v1/models` can return `200`
  before a model is actually ready to serve.
- **TTS on CPU is not instant.** Kokoro synthesizes at roughly a few dozen
  characters/second on a typical CPU; long inputs take a while. Use a GPU build for
  heavy TTS use.

## GPU (optional)

For an NVIDIA GPU, install the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html),
then in `.env` set:

```
IMAGE_TAG=ghcr.io/speaches-ai/speaches:latest-cuda
WHISPER__INFERENCE_DEVICE=cuda
WHISPER__COMPUTE_TYPE=float16
```

and add a GPU reservation to the `speaches` service in `docker-compose.yml`:

```yaml
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu]
```

### Wire it to a Telegram agent

Because the container is OpenAI-compatible, connecting a **voice-driven agent**
is only about 150 lines. See [`telegram-agent/`](telegram-agent/) for a minimal,
dependency-light bridge: a Telegram voice note is downloaded, transcribed by
speaches, piped to an agent CLI (Claude Code by default, but swappable), and the
answer is sent back — voice note → STT → agent → reply.

## License

MIT — see [LICENSE](LICENSE). speaches, faster-whisper, and Kokoro are separate
projects under their own licenses.
