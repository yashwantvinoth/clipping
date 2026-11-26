# Clipper

A free phone app: paste a YouTube link and get vertical, captioned short clips ready for
TikTok, YouTube Shorts and Instagram Reels.

No subscriptions, no watermarks, no paid APIs. It uses the same free, open-source tools the
paid clippers are built on:

| Step | Tool |
|---|---|
| Download the video | [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| Transcribe speech (word-level timing) | [faster-whisper](https://github.com/SYSTRAN/faster-whisper), runs on your machine |
| Pick the best moments | Built-in scorer: hooks, questions, pace, audio energy, clean endings |
| Crop to 9:16 and follow the speaker | OpenCV face tracking (blurred-background layout when there's no face) |
| Animated word-by-word captions and encoding | ffmpeg + libass |

## How it works

The **app** is an installable web app (PWA) you add to your phone's home screen. The
**engine** runs on your computer, because cutting video is too heavy for a phone. Your phone
talks to your computer over Wi‑Fi, or over the internet if you set up a tunnel (see below).

## 1. Start the engine on your computer

Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), then in this folder:

```bash
docker compose up -d --build
```

The first run downloads the Whisper model (about 150 MB for `base`). Open
<http://localhost:8000> on the computer to check it's working.

<details>
<summary>Without Docker</summary>

Needs Python 3.10+ and ffmpeg installed.

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
</details>

## 2. Open it on your phone

**Same Wi‑Fi:** find your computer's local IP (e.g. `192.168.1.20`) and open
`http://192.168.1.20:8000` on your phone.

**Anywhere, and the best install experience:** phones only fully install web apps over
HTTPS. A free Cloudflare quick tunnel gives you an HTTPS link:

```bash
cloudflared tunnel --url http://localhost:8000
```

It prints a `https://….trycloudflare.com` address. Open that on your phone. Because anyone
with the link could use it, set a password first: run `ACCESS_TOKEN=yourpassword docker compose up -d`.

Then add it to your home screen:
- **iPhone (Safari):** Share button → *Add to Home Screen*
- **Android (Chrome):** ⋮ menu → *Install app*

On Android, once it's installed over HTTPS, **Clipper appears in the Share menu**. In the
YouTube app, tap *Share → Clipper* and the link is filled in for you.

## Using it

1. Paste a link (or share it from YouTube).
2. Choose clip length, how many clips, and captions on or off.
3. Tap **Make clips**. A 30-minute video takes a few minutes on a normal laptop.
4. Watch each clip, then **Share** it straight to TikTok, Instagram and so on, or **Save** it.

## Settings

Set these as environment variables (e.g. `WHISPER_MODEL=small docker compose up -d`):

| Variable | Default | What it does |
|---|---|---|
| `WHISPER_MODEL` | `base` | `tiny`, `base`, `small`, `medium`, `large-v3`. Bigger means more accurate captions but slower. |
| `ACCESS_TOKEN` | *(empty)* | Password for the app. Set this if you expose it to the internet. |
| `MAX_VIDEO_MINUTES` | `180` | Rejects longer videos. |
| `DOWNLOAD_MAX_HEIGHT` | `1080` | Max source quality. |
| `YTDLP_COOKIES` | *(empty)* | Path to a `cookies.txt` if YouTube starts blocking downloads ("Sign in to confirm you're not a bot"). |
| `WHISPER_DEVICE` | `auto` | Set `cuda` to use an NVIDIA GPU. |

## Troubleshooting

- **"Download failed" / bot check:** update yt-dlp (`docker compose build --no-cache`), or
  export your YouTube cookies to `cookies.txt` and set `YTDLP_COOKIES`.
- **Slow:** use `WHISPER_MODEL=tiny`, shorter videos, or a computer with an NVIDIA GPU.
- **Captions misspell words:** try `WHISPER_MODEL=small`.

Only clip content you have the rights to use, or that a clipping campaign allows.

## Development

```bash
cd backend && pip install -r requirements.txt pytest httpx
python -m pytest -q
```

Tests fake the download and transcription steps, so they run offline.
