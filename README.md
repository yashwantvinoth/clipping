# ZofaxClipping

An autopilot for **YouTube Shorts channels**. Connect as many channels as you like (on different Google accounts, or
several brand channels on one) and choose a **niche** for each. Each channel then runs on its own, with its own topics,
schedule and setup checklist.

The niche list has one entry for now, **Ranking videos**. Ranking videos (“Ranking funniest instant regret moments”)
take 4 to 6 viral short clips about one topic and count them down. You set up and warm up the channel once, and
ZofaxClipping does the rest on your PC: it picks topics, finds the most-viewed clips, renders the countdown video
and posts it to the channel on a smart schedule. More niches will be added later (`NICHES` in `backend/app/autopilot.py`).

- **Windows app:** the engine plus the full dashboard. Runs in the tray so it keeps working.
- **iPhone app:** the same dashboard as a home-screen app, from anywhere.

## What it does

| | |
|---|---|
| **Channels** | Connect a channel (Google asks which channel each time, so brand channels on one Google account work), then choose its niche, how many times a day it posts and at exactly what times. Its subject is optional: leave it empty and each Short gets a different subject, with more videos for the subjects that do best on that channel. Every channel has its own on/off switch, review toggle, plan, topic queue and checklist. |
| **Setup guide** | Per channel, step by step: pick a niche, aged or new channel, a 2-day warm-up, check feature eligibility, brand the channel (name ideas, a profile-picture prompt, a ready-made description with copyright note). |
| **Autopilot** | On/off switch, videos per day, clips per video. Keeps a topic queue (written by Claude if you add a key, built-in ideas otherwise, or your own), searches TikTok (its hashtag pages, as recommended for ranking channels) and tops up with YouTube Shorts for the most-viewed clips (or uses links you give it), picks the best few seconds of each, and renders the video. |
| **The format** | Two-line title with its key words in colour, the clip under the title, #N badge (gold for #1), a countdown list that fills in, a name for each clip and the creator credited. Opens with a strong clip and ends on the most-viewed one as #1. |
| **Check before posting** | A toggle. On: each finished video waits in Review to be approved or edited. Off: videos go straight onto the posting schedule. |
| **Video editor** | Open any video in the editor (from Review or the Autopilot): reorder, trim, rename clips, change the title, colours, font and layout, then save a new version. |
| **Performance** | Average view duration (aim for 100%+) from YouTube Analytics, and swipe-away rate (aim for 20% or less), with advice for each video. |
| **Accounts, schedule, notifications** | YouTube channels only (TikTok and Instagram were removed in v2.9.0), push notifications and pause/resume of everything. |
| **Delete everything** | Settings → Delete everything: deletes every video the app posted on YouTube (after re-linking each channel with the “manage videos” permission) and every clip, video, topic and stat in the app. TikTok/Instagram posts can't be deleted by apps, so it lists their links to delete by hand. |

The previous “clip whole channels” version is v2.5.0 (commit 9614040) in this repository's history.

## Get started

1. **Install the Windows app:** download `ZofaxClipping-Setup.exe` (see [Building](#building-the-windows-app))
   and run it. Windows may show "Windows protected your PC" because the app isn't code-signed:
   click **More info → Run anyway**.
2. **Follow the checklist on the Home screen:**
   1. Set a password (Settings).
   2. Set up phone access with free Tailscale Funnel: [docs/SETUP-PHONE.md](docs/SETUP-PHONE.md).
   3. Create your free YouTube developer app: [docs/SETUP-YOUTUBE.md](docs/SETUP-YOUTUBE.md).
   4. Connect your YouTube channels (Autopilot → Connect a channel) and choose each one's niche.
   5. Follow each channel's setup guide, then switch its autopilot on.
3. **On your iPhone**, open your Tailscale address in Safari → Share → **Add to Home Screen**.

### Know before you go

- **YouTube posts are private until Google approves your developer app** (a free review).
  Until then, switch them to public yourself in YouTube Studio.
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
