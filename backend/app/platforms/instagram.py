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
FB_GRAPH = f"https://graph.facebook.com/{VERSION}"


def is_facebook_token(token: str) -> bool:
    """Meta's 'Unified login' / Facebook login issue EAA… tokens, which only work on graph.facebook.com."""
    return token.strip().startswith("EAA")


def _base(account: dict) -> str:
    return FB_GRAPH if (account.get("data") or {}).get("graph") == "facebook" else GRAPH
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
    if (account.get("data") or {}).get("graph") == "facebook":
        return fb_long_lived(account["access_token"])
    with client() as c:
        d = expect(c.get("https://graph.instagram.com/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": account["access_token"]}), "Renewing Instagram access")
    return {"access_token": d["access_token"], "expires_at": time.time() + int(d.get("expires_in", 5184000))}


def profile(account: dict) -> dict:
    if (account.get("data") or {}).get("graph") == "facebook":
        return fb_profile(account["access_token"], account["remote_id"])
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
        d = expect(c.post(f"{_base(account)}/{uid}/media", data={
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
        d = expect(c.get(f"{_base(account)}/{post['publish_id']}", params={"fields": "status_code,status",
                                                                   "access_token": tok}), "Checking Instagram upload")
        code = d.get("status_code")
        if code in ("ERROR", "EXPIRED"):
            raise PlatformError(f"Instagram couldn't process the video: {d.get('status') or code}", retry=False)
        if code != "FINISHED":
            return {"status": "processing"}
        pub = expect(c.post(f"{_base(account)}/{account['remote_id']}/media_publish", data={
            "creation_id": post["publish_id"], "access_token": tok}), "Publishing on Instagram")
        media = pub["id"]
        link = expect(c.get(f"{_base(account)}/{media}", params={"fields": "permalink", "access_token": tok}),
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
            r = c.get(f"{_base(account)}/{p['remote_id']}/insights", params={
                "metric": "views,likes,comments,shares", "access_token": tok})
            if r.status_code < 400:
                for m in r.json().get("data", []):
                    v = (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value", 0))
                    if m.get("name") in vals:
                        vals[m["name"]] = int(v or 0)
            else:
                r2 = c.get(f"{_base(account)}/{p['remote_id']}", params={"fields": "like_count,comments_count", "access_token": tok})
                if r2.status_code in (400, 404) and "does not exist" in r2.text:
                    out[p["id"]] = {"deleted": True}
                    continue
                d = expect(r2, "Reading Instagram stats")
                vals.update(likes=d.get("like_count", 0), comments=d.get("comments_count", 0))
            out[p["id"]] = vals
    return out




# ---------------------------------------------------------------- EAA (Facebook-graph) tokens

def fb_long_lived(token: str) -> dict:
    """Swap a token for a 60-day one (needs the Meta app's Facebook App ID + secret in Settings)."""
    app_id, secret = settings.get("facebook_app_id"), settings.get("facebook_app_secret")
    if not app_id or not secret:
        raise PlatformError("Add your Meta app's App ID and App secret to renew this token automatically.", retry=False)
    with client() as c:
        d = expect(c.get(f"{FB_GRAPH}/oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret,
            "fb_exchange_token": token}), "Renewing Instagram access")
    return {"access_token": d["access_token"], "expires_at": time.time() + int(d.get("expires_in", 5184000))}


def fb_token_expiry(token: str) -> float | None:
    """When the token expires (unix time), or None if unknown / never."""
    with client() as c:
        r = c.get(f"{FB_GRAPH}/debug_token", params={"input_token": token, "access_token": token})
    if r.status_code >= 400:
        return None
    data = (r.json() or {}).get("data") or {}
    exp = data.get("expires_at") or data.get("data_access_expires_at")
    return float(exp) if exp else None


def fb_find_accounts(token: str) -> list[dict]:
    """Instagram professional accounts reachable with this token (via the Facebook Pages they're linked to)."""
    with client() as c:
        r = c.get(f"{FB_GRAPH}/me/accounts", params={
            "fields": "instagram_business_account{id,username,name,profile_picture_url,followers_count}",
            "access_token": token})
    if r.status_code >= 400:
        return []
    return [p["instagram_business_account"] for p in (r.json() or {}).get("data", []) if p.get("instagram_business_account")]


def fb_profile(token: str, ig_user_id: str) -> dict:
    with client() as c:
        d = expect(c.get(f"{FB_GRAPH}/{ig_user_id}", params={
            "fields": "id,username,name,profile_picture_url,followers_count", "access_token": token}),
            "Reading your Instagram profile")
    return {"remote_id": str(d.get("id") or ig_user_id), "name": d.get("name") or d.get("username"),
            "handle": d.get("username"), "avatar": d.get("profile_picture_url"), "followers": d.get("followers_count")}


def link_with_token(token: str, ig_user_id: str | None = None) -> dict:
    """Account fields for a pasted token: IGAA… (Instagram graph) or EAA… (Facebook graph)."""
    token = token.strip()
    if not is_facebook_token(token):
        acct = {"access_token": token, "refresh_token": None, "expires_at": time.time() + 60 * 86400, "data": {}}
        acct.update(profile(acct))
        try:
            acct.update(refresh(acct))
        except PlatformError:
            pass
        return acct
    acct = {"access_token": token, "refresh_token": None, "data": {"graph": "facebook"}}
    try:  # make it a 60-day token if the app's Facebook ID + secret are set
        acct.update(fb_long_lived(token))
    except PlatformError:
        acct["expires_at"] = fb_token_expiry(token) or (time.time() + 3600)
    target = (ig_user_id or "").strip()
    if not target:
        found = fb_find_accounts(acct["access_token"])
        if not found:
            raise PlatformError("Couldn't find your Instagram account with this token. Enter the Instagram account ID "
                                "shown under your account in Meta's dashboard (a number starting with 1784).", retry=False)
        target = str(found[0]["id"])
    acct.update(fb_profile(acct["access_token"], target))
    return acct
