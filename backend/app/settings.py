"""User-editable settings (stored in the database; env vars override)."""
import json
import os

from . import db

DEFAULTS: dict = {
    "access_token": "",
    "public_url": "",
    "whisper_model": "base",
    "max_video_minutes": 360,
    "min_video_minutes": 3,
    "poll_minutes": 10,
    "automation_enabled": True,
    "clipping_paused": False,    # Pause all clipping (jobs stop at the next checkpoint and continue on resume)
    "ranking_style": "",         # JSON: default look of Top-N ranking videos (Ranking studio → Save as default)
    # Ranking-channel autopilot (see autopilot.py)
    "ap_enabled": False,
    "ap_review": True,           # check each video in Review before it's posted
    "ap_niche": "",
    "ap_per_day": 2,             # videos made per day
    "ap_clips": 5,               # clips per ranking video (4-6 works best)
    "ap_clip_seconds": 7.0,      # longest each clip plays
    "ap_account_ids": [],        # accounts to post to (empty = every linked YouTube channel)
    "ap_hashtags": "#shorts #ranking #viral",
    "ap_setup": "",              # JSON: setup & warm-up checklist
    # (v2.6.1+: the ap_* values above are only read once, to move them onto the first channel; each YouTube
    #  channel now has its own autopilot settings in the ap_channels table)
    "ap_migrated": False,
    "channel_clipping": False,   # the old "watch channels and clip their uploads" mode
    "posting_gap_minutes": 90,
    "posting_start_hour": 9,
    "posting_end_hour": 23,
    "daily_cap_youtube": 5,
    "daily_cap_tiktok": 10,
    "daily_cap_instagram": 15,
    "default_hashtags": "#shorts #viral #fyp",
    "google_client_id": "",
    "google_client_secret": "",
    "tiktok_client_key": "",
    "tiktok_client_secret": "",
    "instagram_app_id": "",
    "instagram_app_secret": "",
    "facebook_app_id": "",       # Meta app's App ID / secret (App settings → Basic): renews EAA… Instagram tokens
    "facebook_app_secret": "",
    "caption_style": "yellow",
    # Monetization estimates: what you expect to earn per 1,000 views once monetized.
    "rpm_youtube": 0.05,
    "rpm_tiktok": 0.5,
    "rpm_instagram": 0.0,
    "currency": "$",
    # Captions
    "title_card": True,
    # Credit the original creator (on the video and in the post description)
    "credit_overlay": True,
    "credit_in_caption": True,
    "credit_link": True,
    "credit_template": "🎥 Credit: {creator}",
    # Smart schedule: post at the best hours (learned from your stats, typical best times until then)
    "smart_schedule": True,
    # Auto-posting: only send clips of 1 minute or more to TikTok (Creator Rewards pays for those)
    "tiktok_min_60": True,
    # Notifications: kinds that are switched OFF (see notify.KINDS)
    "notify_off": [],
    # Storage: delete clip videos this many days after they're no longer needed (0 = never)
    "keep_days": 14,
    # Downloader
    "auto_update_downloader": True,
    # Quick app updates (installed Windows app only)
    "auto_update_app": True,
    # Optional AI clip picking (Anthropic API key)
    "anthropic_api_key": "",
    "ai_enabled": True,
    "ai_model": "claude-opus-5-5",
}
SECRET_KEYS = {"access_token", "google_client_secret", "tiktok_client_secret", "instagram_app_secret", "anthropic_api_key",
               "facebook_app_secret"}
ENV = {"access_token": "ACCESS_TOKEN", "whisper_model": "WHISPER_MODEL", "public_url": "PUBLIC_URL",
       "max_video_minutes": "MAX_VIDEO_MINUTES"}


def get(key: str):
    env = ENV.get(key)
    if env and os.environ.get(env, "").strip():
        val = os.environ[env].strip()
        return type(DEFAULTS[key])(val) if not isinstance(DEFAULTS[key], bool) else val.lower() in ("1", "true", "yes")
    raw = db.scalar("SELECT value FROM settings WHERE key=?", (key,))
    if raw is None:
        return DEFAULTS.get(key)
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def set_many(values: dict) -> None:
    for k, v in values.items():
        if k not in DEFAULTS:
            continue
        d = DEFAULTS[k]
        if isinstance(d, bool):
            v = bool(v)
        elif isinstance(d, list):
            v = [str(x) for x in v] if isinstance(v, list) else []
        elif isinstance(d, int):
            v = int(float(v))
        elif isinstance(d, float):
            v = float(v)
        else:
            v = str(v).strip()
        if k == "public_url":
            v = v.rstrip("/")
        db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (k, json.dumps(v)))


def public() -> dict:
    """Settings for the UI. Secrets are reported as set/unset, never returned."""
    out = {}
    for k in DEFAULTS:
        v = get(k)
        out[k] = bool(v) if k in SECRET_KEYS else v
    out["env_locked"] = [k for k, e in ENV.items() if os.environ.get(e, "").strip()]
    return out


def base_url() -> str:
    return (get("public_url") or "http://localhost:8000").rstrip("/")
