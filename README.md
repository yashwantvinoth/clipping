# ZofaxClipping

Pick YouTube channels and Twitch streamers. Whenever they upload a video or finish a stream,
ZofaxClipping cuts it into vertical, captioned short clips. You approve them from your phone, and
ZofaxClipping posts them to **YouTube Shorts, TikTok and Instagram Reels** on a schedule and tracks
how they do.

- **Windows app:** the engine plus the full dashboard. Runs in the tray so it keeps working.
- **iPhone app:** the same dashboard as a home-screen app, from anywhere.
- **Free:** open-source tools, the official platform APIs, no subscriptions or watermarks.

## What it does

| | |
|---|---|
| **Channels** | Watch YouTube channels and Twitch streamers. New uploads (and finished streams) are clipped automatically. The back catalogue is skipped, and so are Shorts and live streams until they end. |
| **Clipping** | Downloads the video, transcribes it on your PC, picks the best moments (hooks, questions, pace, energy), crops to 9:16 following the speaker's face, and adds animated word-by-word captions. |
| **Review** | Every clip waits for your OK. Watch it, edit the title and caption, pick accounts, then approve, post now, or reject. Turn on auto-post for channels you trust. |
| **Schedule** | Approved clips are spread out: a gap between posts, posting hours and a daily cap per platform. Failed posts retry automatically. |
| **Accounts** | Link several YouTube, TikTok and Instagram accounts. Tokens renew automatically. You're told when an account needs re-linking. |
| **Stats** | Views per day by platform, top clips, best channels to clip, follower growth. Refreshed every 3 hours. |
| **History** | Every action, yours and automatic, with filters (category, who, type, platform, date, search) and CSV export. |
| **Monetization** | Progress toward YouTube Partner Program, TikTok Creator Rewards and Instagram programs, ETAs, tips, campaign earnings, a payouts log and how-to guides. |
| **Notifications** | Push notifications on your iPhone, pop-ups on Windows and an in-app bell for new clips, posts, problems and milestones. |
| **Caption styles** | Five looks (bold yellow, neon orange, green pop, clean white, boxed) plus an optional hook title at the start of each clip. |
| **Smart clips (optional)** | Add an Anthropic API key and Claude picks the moments and writes titles, captions and hashtags. Falls back to the free picker. |
| **Self-maintaining** | Old clip videos are cleaned up automatically and the video downloader updates itself daily, so YouTube changes don't break it. |

## Get started

1. **Install the Windows app:** download `ZofaxClipping-Setup.exe` (see [Building](#building-the-windows-app))
   and run it. Windows may show "Windows protected your PC" because the app isn't code-signed:
   click **More info → Run anyway**.
2. **Follow the checklist on the Home screen:**
   1. Set a password (Settings).
   2. Set up phone access with free Tailscale Funnel: [docs/SETUP-PHONE.md](docs/SETUP-PHONE.md).
   3. Create your free developer apps:
      [YouTube](docs/SETUP-YOUTUBE.md) · [TikTok](docs/SETUP-TIKTOK.md) · [Instagram](docs/SETUP-INSTAGRAM.md).
   4. Link your accounts (Accounts).
   5. Add channels or streamers (Channels).
3. **On your iPhone**, open your Tailscale address in Safari → Share → **Add to Home Screen**.

### Know before you go

- **YouTube and TikTok posts are private until each platform approves your developer app.**
  Google and TikTok both offer a free review. Until then, YouTube uploads are private (switch
  them to public in YouTube Studio) and TikTok posts are "Only me" (or use Drafts mode and
  tap Post in TikTok). Instagram works publicly right away for your own account.
- **The PC must stay on.** ZofaxClipping stops it from sleeping while automation is on.
- **Only clip content you have the rights to use**, or that a clipping campaign allows.
  Reposting other people's videos without permission gets accounts struck or banned.
- Keep **review on** at first. Platforms can throttle accounts that post lots of
  near-identical content automatically.

## Building the Windows app

**Automatically:** every push to GitHub runs `.github/workflows/windows-app.yml`, which tests,
builds and smoke-tests the app on Windows, then uploads **ZofaxClipping-Setup** as a download on the
Actions run. Pushing a tag like `v2.0.0` also attaches it to a GitHub Release.

**On your own PC:** install Python 3.12 and Inno Setup 6, then in PowerShell from this folder:

```powershell
powershell -ExecutionPolicy Bypass -File desktop\build_windows.ps1
```

The result is `dist\ZofaxClipping-Setup.exe`.

## Run without the Windows app (Docker / Linux / Mac)

```bash
docker compose up -d --build          # then open http://localhost:8000
```

Or with Python 3.10+ and ffmpeg installed:

```bash
cd backend && pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Settings

Most settings are in the app (Settings). These environment variables override them:

| Variable | Default | What it does |
|---|---|---|
| `ACCESS_TOKEN` | *(empty)* | Password for the app |
| `PUBLIC_URL` | *(empty)* | Your https address (used for sign-in return addresses) |
| `WHISPER_MODEL` | `base` | `tiny` / `base` / `small` / `medium` / `large-v3` |
| `MAX_VIDEO_MINUTES` | `360` | Skip longer videos |
| `YTDLP_COOKIES` | *(empty)* | Path to a `cookies.txt` if YouTube blocks downloads |
| `WHISPER_DEVICE` | `auto` | `cuda` to use an NVIDIA GPU |
| `CLIPPER_PORT` | `8000` | Port (Windows app) |

Your data (clips, database, models) is stored in `%LOCALAPPDATA%\ZofaxClipping` on Windows, or in `./data` otherwise.

## Project layout

```
backend/app/        engine: API (main.py), clipping pipeline, watchers (sources.py),
                    review queue & scheduling (queue.py), automation (scheduler.py),
                    stats, platform integrations (platforms/)
frontend/           the dashboard (installable web app used by Windows and iPhone)
desktop/            Windows wrapper (window + tray), PyInstaller spec, installer script
docs/               setup guides
```

## Development

```bash
cd backend && pip install -r requirements.txt pytest
python -m pytest -q
```

Tests fake YouTube, Whisper and the social platforms, so they run offline.
