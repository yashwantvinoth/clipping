"""TikTok via the Content Posting API.

Until TikTok audits your developer app, direct posts can only be private ("Only me").
Set an account's mode to "draft" to send clips to your TikTok inbox instead, then post
them from the app with one tap.
"""
import hashlib
import secrets
import string
import time
from pathlib import Path
from urllib.parse import urlencode

from .. import settings
from .base import PlatformError, client, expect

API = "https://open.tiktokapis.com/v2"
SCOPES = "user.info.basic,user.info.stats,video.publish,video.upload,video.list"


def configured() -> bool:
    return bool(settings.get("tiktok_client_key") and settings.get("tiktok_client_secret"))


PKCE = True  # TikTok requires PKCE for Web/Desktop apps


def pkce_challenge(verifier: str) -> str:
    """TikTok's PKCE challenge: SHA-256 of the verifier, hex-encoded (TikTok differs from base64url here)."""
    return hashlib.sha256(verifier.encode()).hexdigest()


def new_verifier() -> str:
    # 64 chars from the unreserved set [A-Za-z0-9-._~]
    alphabet = string.ascii_letters + string.digits + "-._~"
    return "".join(secrets.choice(alphabet) for _ in range(64))


def auth_url(state: str, redirect_uri: str, code_verifier: str | None = None) -> str:
    params = {"client_key": settings.get("tiktok_client_key"), "scope": SCOPES, "response_type": "code",
              "redirect_uri": redirect_uri, "state": state,
              "disable_auto_auth": 1}  # always show TikTok's permission screen, even if approved before
    if code_verifier:
        params.update(code_challenge=pkce_challenge(code_verifier), code_challenge_method="S256")
    return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode(params)


def _token(data: dict) -> dict:
    with client() as c:
        r = c.post(f"{API}/oauth/token/", data={
            **data, "client_key": settings.get("tiktok_client_key"),
            "client_secret": settings.get("tiktok_client_secret")},
            headers={"Content-Type": "application/x-www-form-urlencoded"})
    d = expect(r, "TikTok sign-in")
    if d.get("error"):
        raise PlatformError(f"TikTok sign-in failed: {d.get('error_description') or d['error']}",
                            auth=True, retry=False)
    return d


def _tok_fields(t: dict) -> dict:
    return {"access_token": t["access_token"], "refresh_token": t.get("refresh_token"),
            "expires_at": time.time() + int(t.get("expires_in", 86400))}


def exchange(code: str, redirect_uri: str, code_verifier: str | None = None) -> dict:
    data = {"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri}
    if code_verifier:
        data["code_verifier"] = code_verifier
    t = _token(data)
    acct = _tok_fields(t)
    acct.update(profile(acct))
    acct["data"] = {"mode": "direct"}
    return acct


def refresh(account: dict) -> dict:
    return _tok_fields(_token({"refresh_token": account["refresh_token"], "grant_type": "refresh_token"}))


def _h(account):
    return {"Authorization": f"Bearer {account['access_token']}", "Content-Type": "application/json; charset=UTF-8"}


def _api(d: dict, what: str) -> dict:
    err = d.get("error") or {}
    if err.get("code") not in (None, "ok"):
        auth = err.get("code") in ("access_token_invalid", "scope_not_authorized", "token_not_authorized")
        raise PlatformError(f"{what}: {err.get('message') or err.get('code')}", auth=auth,
                            retry=err.get("code") in ("rate_limit_exceeded", "internal_error"))
    return d.get("data") or {}


def profile(account: dict) -> dict:
    with client() as c:
        r = c.get(f"{API}/user/info/", params={"fields": "open_id,display_name,avatar_url,follower_count"},
                  headers=_h(account))
    u = _api(expect(r, "Reading your TikTok profile"), "Reading your TikTok profile").get("user", {})
    return {"remote_id": u.get("open_id"), "name": u.get("display_name"), "handle": None,
            "avatar": u.get("avatar_url"), "followers": u.get("follower_count")}


UNAUDITED_MSG = ("TikTok only lets apps it hasn't approved yet post to PRIVATE accounts. In the TikTok app, turn on "
                 "Settings and privacy → Privacy → Private account (you can turn it off once TikTok approves your app), "
                 "or switch this account to Drafts in ZofaxClipping. Then press Retry.")


def _unaudited(r) -> bool:
    """TikTok's 403 for apps that haven't passed review posting to a public account."""
    if r.status_code != 403:
        return False
    try:
        err = (r.json().get("error") or {})
    except ValueError:
        err = {}
    return "unaudited" in str(err.get("code", "")) or "integration guidelines" in str(err.get("message", "")).lower()


def upload(account: dict, video: Path, title: str, caption: str) -> dict:
    size = video.stat().st_size
    if size <= 64 * 1024 * 1024:
        chunk, count = size, 1
    else:
        chunk = 10 * 1024 * 1024
        count = size // chunk
    source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
    mode = (account.get("data") or {}).get("mode", "direct")
    with client(timeout=600) as c:
        if mode == "draft":
            r = c.post(f"{API}/post/publish/inbox/video/init/", headers=_h(account), json={"source_info": source})
            privacy = "draft"
        else:
            info = _api(expect(c.post(f"{API}/post/publish/creator_info/query/", headers=_h(account)),
                               "Checking TikTok posting options"), "Checking TikTok posting options")
            options = info.get("privacy_level_options") or ["SELF_ONLY"]
            privacy = "PUBLIC_TO_EVERYONE" if "PUBLIC_TO_EVERYONE" in options else options[0]
            text = caption if title.lower() in caption.lower() else f"{title}\n\n{caption}"

            def init(level: str):
                return c.post(f"{API}/post/publish/video/init/", headers=_h(account), json={
                    "post_info": {"title": text.strip()[:2200], "privacy_level": level, "disable_comment": False,
                                  "disable_duet": False, "disable_stitch": False},
                    "source_info": source})

            r = init(privacy)
            if _unaudited(r) and privacy != "SELF_ONLY":
                # Apps TikTok hasn't approved yet may only post as "Only me": try that.
                privacy = "SELF_ONLY"
                r = init(privacy)
            if _unaudited(r):
                raise PlatformError(UNAUDITED_MSG, retry=False)
        if mode == "draft" and _unaudited(r):
            raise PlatformError(UNAUDITED_MSG, retry=False)
        d = _api(expect(r, "Starting TikTok upload"), "Starting TikTok upload")
        url, publish_id = d["upload_url"], d["publish_id"]
        with open(video, "rb") as f:
            for i in range(count):
                start = i * chunk
                end = size - 1 if i == count - 1 else start + chunk - 1
                f.seek(start)
                body = f.read(end - start + 1)
                expect(c.put(url, content=body, headers={
                    "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                    "Content-Range": f"bytes {start}-{end}/{size}"}), "Uploading to TikTok")
    return {"status": "processing", "publish_id": publish_id, "privacy": privacy}


def poll(account: dict, post: dict) -> dict:
    with client() as c:
        r = c.post(f"{API}/post/publish/status/fetch/", headers=_h(account), json={"publish_id": post["publish_id"]})
    d = _api(expect(r, "Checking TikTok upload"), "Checking TikTok upload")
    st = d.get("status")
    if st == "FAILED":
        raise PlatformError(f"TikTok rejected the video: {d.get('fail_reason') or 'unknown reason'}", retry=False)
    if st == "SEND_TO_USER_INBOX":
        return {"status": "posted", "privacy": "draft"}
    if st == "PUBLISH_COMPLETE":
        ids = d.get("publicaly_available_post_id") or d.get("publicly_available_post_id") or []
        out = {"status": "posted"}
        if ids:
            out["remote_id"] = str(ids[0])
            out["url"] = f"https://www.tiktok.com/video/{ids[0]}"
        return out
    return {"status": "processing"}


def stats(account: dict, posts: list[dict]) -> dict:
    ids = [p["remote_id"] for p in posts if p.get("remote_id")]
    by_id = {p["remote_id"]: p["id"] for p in posts if p.get("remote_id")}
    out = {}
    with client() as c:
        for i in range(0, len(ids), 20):
            r = c.post(f"{API}/video/query/",
                       params={"fields": "id,view_count,like_count,comment_count,share_count,share_url"},
                       headers=_h(account), json={"filters": {"video_ids": ids[i:i + 20]}})
            d = _api(expect(r, "Reading TikTok stats"), "Reading TikTok stats")
            for v in d.get("videos", []):
                pid = by_id.get(str(v.get("id")))
                if pid:
                    out[pid] = {"views": v.get("view_count", 0), "likes": v.get("like_count", 0),
                                "comments": v.get("comment_count", 0), "shares": v.get("share_count", 0)}
    public = {p["id"] for p in posts if p.get("privacy") == "PUBLIC_TO_EVERYONE"}
    for p in posts:
        if p.get("remote_id") and p["id"] not in out and p["id"] in public:
            out[p["id"]] = {"deleted": True}
    return out


