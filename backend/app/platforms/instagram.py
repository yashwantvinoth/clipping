"""Instagram Reels via the Instagram API with Instagram Login.

Needs a Professional (Business or Creator) Instagram account. Works for your own
account without Meta's App Review while your Meta app is in development mode.
"""
import time
from pathlib import Path
from urllib.parse import urlencode

from .. import settings
from .base import PlatformError, client, expect

VERSION = "v23.0"
GRAPH = f"https://graph.instagram.com/{VERSION}"
SCOPES = "instagram_business_basic,instagram_business_content_publish,instagram_business_manage_insights"


def configured() -> bool:
    return bool(settings.get("instagram_app_id") and settings.get("instagram_app_secret"))


def auth_url(state: str, redirect_uri: str) -> str:
    return "https://www.instagram.com/oauth/authorize?" + urlencode({
        "client_id": settings.get("instagram_app_id"), "redirect_uri": redirect_uri, "response_type": "code",
        "scope": SCOPES, "state": state, "enable_fb_login": "0", "force_authentication": "1",
    })


def exchange(code: str, redirect_uri: str) -> dict:
    code = code.split("#")[0]
    with client() as c:
        short = expect(c.post("https://api.instagram.com/oauth/access_token", data={
            "client_id": settings.get("instagram_app_id"), "client_secret": settings.get("instagram_app_secret"),
            "grant_type": "authorization_code", "redirect_uri": redirect_uri, "code": code}), "Instagram sign-in")
        long = expect(c.get("https://graph.instagram.com/access_token", params={
            "grant_type": "ig_exchange_token", "client_secret": settings.get("instagram_app_secret"),
            "access_token": short["access_token"]}), "Instagram sign-in")
    acct = {"access_token": long["access_token"], "refresh_token": None,
            "expires_at": time.time() + int(long.get("expires_in", 5184000))}
    acct.update(profile(acct))
    return acct


def refresh(account: dict) -> dict:
    with client() as c:
        d = expect(c.get("https://graph.instagram.com/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": account["access_token"]}), "Renewing Instagram access")
    return {"access_token": d["access_token"], "expires_at": time.time() + int(d.get("expires_in", 5184000))}


def profile(account: dict) -> dict:
    with client() as c:
        d = expect(c.get(f"{GRAPH}/me", params={
            "fields": "user_id,username,name,profile_picture_url,followers_count",
            "access_token": account["access_token"]}), "Reading your Instagram profile")
    return {"remote_id": str(d.get("user_id") or d.get("id")), "name": d.get("name") or d.get("username"),
            "handle": d.get("username"), "avatar": d.get("profile_picture_url"),
            "followers": d.get("followers_count")}


def upload(account: dict, video: Path, title: str, caption: str) -> dict:
    uid, tok = account["remote_id"], account["access_token"]
    text = caption if title.lower() in caption.lower() else f"{title}\n\n{caption}"
    size = video.stat().st_size
    with client(timeout=600) as c:
        d = expect(c.post(f"{GRAPH}/{uid}/media", data={
            "media_type": "REELS", "upload_type": "resumable", "caption": text.strip()[:2200],
            "share_to_feed": "true", "access_token": tok}), "Starting Instagram upload")
        container = d["id"]
        with open(video, "rb") as f:
            expect(c.post(f"https://rupload.facebook.com/ig-api-upload/{VERSION}/{container}", content=f.read(),
                          headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(size)}),
                   "Uploading to Instagram")
    return {"status": "processing", "publish_id": container, "privacy": "public"}


def poll(account: dict, post: dict) -> dict:
    tok = account["access_token"]
    with client() as c:
        d = expect(c.get(f"{GRAPH}/{post['publish_id']}", params={"fields": "status_code,status",
                                                                   "access_token": tok}), "Checking Instagram upload")
        code = d.get("status_code")
        if code in ("ERROR", "EXPIRED"):
            raise PlatformError(f"Instagram couldn't process the video: {d.get('status') or code}", retry=False)
        if code != "FINISHED":
            return {"status": "processing"}
        pub = expect(c.post(f"{GRAPH}/{account['remote_id']}/media_publish", data={
            "creation_id": post["publish_id"], "access_token": tok}), "Publishing on Instagram")
        media = pub["id"]
        link = expect(c.get(f"{GRAPH}/{media}", params={"fields": "permalink", "access_token": tok}),
                      "Reading Instagram link")
    return {"status": "posted", "remote_id": media, "url": link.get("permalink")}


def stats(account: dict, posts: list[dict]) -> dict:
    out = {}
    tok = account["access_token"]
    with client() as c:
        for p in posts:
            if not p.get("remote_id"):
                continue
            vals = {"views": 0, "likes": 0, "comments": 0, "shares": 0}
            r = c.get(f"{GRAPH}/{p['remote_id']}/insights", params={
                "metric": "views,likes,comments,shares", "access_token": tok})
            if r.status_code < 400:
                for m in r.json().get("data", []):
                    v = (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value", 0))
                    if m.get("name") in vals:
                        vals[m["name"]] = int(v or 0)
            else:
                r2 = c.get(f"{GRAPH}/{p['remote_id']}", params={"fields": "like_count,comments_count", "access_token": tok})
                if r2.status_code in (400, 404) and "does not exist" in r2.text:
                    out[p["id"]] = {"deleted": True}
                    continue
                d = expect(r2, "Reading Instagram stats")
                vals.update(likes=d.get("like_count", 0), comments=d.get("comments_count", 0))
            out[p["id"]] = vals
    return out


