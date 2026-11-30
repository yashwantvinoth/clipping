"""Social platform integrations. Each module exposes the same functions:

    configured() -> bool
    auth_url(state, redirect_uri) -> str
    exchange(code, redirect_uri) -> dict          # account fields to save
    refresh(account) -> dict                      # updated token fields
    profile(account) -> dict                      # name/avatar/followers
    upload(account, video_path, title, caption) -> dict
    poll(account, post) -> dict                   # for posts still processing
    stats(account, posts) -> {post_id: {views, likes, comments, shares}}
"""
from . import instagram, tiktok, youtube

PLATFORMS = {"youtube": youtube, "tiktok": tiktok, "instagram": instagram}


def get(name: str):
    if name not in PLATFORMS:
        raise KeyError(name)
    return PLATFORMS[name]
