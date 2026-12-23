"""YouTube (Shorts) via the YouTube Data API v3."""
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

from .. import settings
from .base import PlatformError, clean_title, client, expect

# "youtube" (manage your videos) is needed to delete videos ZofaxClipping posted; it also covers uploading.
MANAGE_SCOPE = "https://www.googleapis.com/auth/youtube"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly "
          f"https://www.googleapis.com/auth/yt-analytics.readonly {MANAGE_SCOPE}")
API = "https://www.googleapis.com/youtube/v3"


def configured() -> bool:
    return bool(settings.get("google_client_id") and settings.get("google_client_secret"))


def auth_url(state: str, redirect_uri: str) -> str:
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.get("google_client_id"), "redirect_uri": redirect_uri, "response_type": "code",
        "scope": SCOPES, "access_type": "offline",
        # Always show the account / channel chooser, so several channels (also on one Google account) can be linked.
        "prompt": "select_account consent", "include_granted_scopes": "true",
        "state": state,
    })


def _token(data: dict) -> dict:
    with client() as c:
        r = c.post("https://oauth2.googleapis.com/token", data={
            **data, "client_id": settings.get("google_client_id"),
            "client_secret": settings.get("google_client_secret")})
    return expect(r, "Google sign-in")


def exchange(code: str, redirect_uri: str) -> dict:
    t = _token({"code": code, "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    if not t.get("refresh_token"):
        raise PlatformError("Google didn't return a refresh token. Remove ZofaxClipping's access at "
                            "myaccount.google.com/permissions and link again.", retry=False)
    acct = {"access_token": t["access_token"], "refresh_token": t["refresh_token"],
            "expires_at": time.time() + t.get("expires_in", 3600),
            "data": {"can_delete": MANAGE_SCOPE in (t.get("scope") or "").split()}}
    acct.update(profile(acct))
    return acct


def refresh(account: dict) -> dict:
    t = _token({"refresh_token": account["refresh_token"], "grant_type": "refresh_token"})
    return {"access_token": t["access_token"], "expires_at": time.time() + t.get("expires_in", 3600)}


def _h(account):
    return {"Authorization": f"Bearer {account['access_token']}"}


def profile(account: dict) -> dict:
    with client() as c:
        d = expect(c.get(f"{API}/channels", params={"part": "snippet,statistics", "mine": "true"},
                        headers=_h(account)), "Reading your YouTube channel")
    items = d.get("items") or []
    if not items:
        raise PlatformError("This Google account has no YouTube channel. Create one first.", retry=False)
    ch = items[0]
    sn, st = ch["snippet"], ch.get("statistics", {})
    return {"remote_id": ch["id"], "name": sn.get("title"), "handle": sn.get("customUrl"),
            "avatar": (sn.get("thumbnails", {}).get("default") or {}).get("url"),
            "followers": int(st.get("subscriberCount", 0) or 0)}


def delete_video(account: dict, video_id: str) -> bool:
    """Delete one of the channel's videos. False if it was already gone."""
    with client() as c:
        r = c.delete(f"{API}/videos", params={"id": video_id}, headers=_h(account))
    if r.status_code == 404:
        return False
    if r.status_code in (200, 204):
        return True
    expect(r, "Deleting the YouTube video")
    return True


def upload(account: dict, video: Path, title: str, caption: str, publish_at: float | None = None) -> dict:
    """Upload a Short. With publish_at it goes up private now and YouTube makes it public at that time by itself."""
    title = clean_title(title, 95)
    if "#shorts" not in (title + caption).lower():
        caption = (caption + "\n\n#Shorts").strip()
    meta = {
        "snippet": {"title": title or "Clip", "description": caption[:4900], "categoryId": "22"},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    if publish_at:
        meta["status"].update(privacyStatus="private", publishAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(publish_at)))
    size = video.stat().st_size
    with client(timeout=600) as c:
        r = c.post("https://www.googleapis.com/upload/youtube/v3/videos",
                   params={"uploadType": "resumable", "part": "snippet,status"},
                   headers={**_h(account), "X-Upload-Content-Type": "video/mp4",
                            "X-Upload-Content-Length": str(size)}, json=meta)
        expect(r, "Starting YouTube upload")
        loc = r.headers.get("Location")
        if not loc:
            raise PlatformError("YouTube didn't return an upload address")
        with open(video, "rb") as f:
            r = c.put(loc, content=f.read(), headers={"Content-Type": "video/mp4"})
        d = expect(r, "Uploading to YouTube")
    vid = d["id"]
    st = d.get("status", {})
    privacy = st.get("privacyStatus", "public")
    if publish_at and privacy == "private" and st.get("publishAt"):
        privacy = "scheduled"  # YouTube will make it public at publishAt
    return {"status": "posted", "remote_id": vid, "url": f"https://youtube.com/shorts/{vid}", "privacy": privacy}


def poll(account: dict, post: dict) -> dict:  # YouTube posts are finished as soon as the upload is
    return {"status": "posted"}


def _privacy(st: dict) -> str | None:
    p = st.get("privacyStatus")
    return "scheduled" if p == "private" and st.get("publishAt") else p


def stats(account: dict, posts: list[dict]) -> dict:
    out = {}
    ids = [p["remote_id"] for p in posts if p.get("remote_id")]
    by_id = {p["remote_id"]: p["id"] for p in posts if p.get("remote_id")}
    with client() as c:
        for i in range(0, len(ids), 50):
            d = expect(c.get(f"{API}/videos", params={"part": "statistics,status", "id": ",".join(ids[i:i + 50])},
                             headers=_h(account)), "Reading YouTube stats")
            found = set()
            for it in d.get("items", []):
                s = it.get("statistics", {})
                found.add(it["id"])
                out[by_id[it["id"]]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                                        "comments": int(s.get("commentCount", 0)), "shares": 0}
                if _privacy(it.get("status", {})):
                    out[by_id[it["id"]]]["privacy"] = _privacy(it["status"])
            for vid in ids[i:i + 50]:
                if vid not in found:
                    out[by_id[vid]] = {"deleted": True}
    return out



def retention(account: dict, posts: list[dict]) -> dict:
    """Average view duration (seconds and % of the video) per Short, from YouTube Analytics."""
    by_id = {p["remote_id"]: p["id"] for p in posts if p.get("remote_id")}
    ids = list(by_id)
    out = {}
    with client() as c:
        for i in range(0, len(ids), 200):
            d = expect(c.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
                "ids": "channel==MINE", "startDate": "2015-01-01", "endDate": date.today().isoformat(),
                "metrics": "averageViewDuration,averageViewPercentage", "dimensions": "video",
                "filters": "video==" + ",".join(ids[i:i + 200])}, headers=_h(account)), "Reading YouTube Analytics")
            for row in d.get("rows") or []:
                if row[0] in by_id:
                    out[by_id[row[0]]] = {"avd": float(row[1] or 0), "avd_pct": round(float(row[2] or 0), 1)}
    return out


def monetization(account: dict) -> dict:
    """Exact YouTube Partner Program numbers from YouTube Analytics (needs the analytics scope)."""
    end = date.today()

    def report(days: int, metric: str) -> dict:
        with client() as c:
            d = expect(c.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
                "ids": "channel==MINE", "startDate": (end - timedelta(days=days)).isoformat(),
                "endDate": end.isoformat(), "metrics": metric, "dimensions": "creatorContentType"},
                headers=_h(account)), "Reading YouTube Analytics")
        return {row[0]: float(row[1] or 0) for row in d.get("rows") or []}

    views = report(90, "views")
    minutes = report(365, "estimatedMinutesWatched")
    return {
        "shorts_views_90d": int(views.get("SHORTS", 0)),
        "views_90d": int(sum(views.values())),
        "watch_hours_365d": round(sum(v for k, v in minutes.items() if k != "SHORTS") / 60, 1),
        "source": "youtube_analytics",
        "at": time.time(),
    }
