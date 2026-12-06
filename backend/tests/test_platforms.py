"""Platform integrations against recorded-style fake HTTP responses (no network)."""
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.platforms import instagram, tiktok, youtube
from app.platforms.base import PlatformError
from tests.test_api import app_env  # noqa: F401


@pytest.fixture(autouse=True)
def creds(monkeypatch):
    vals = {"google_client_id": "gid", "google_client_secret": "gsec", "tiktok_client_key": "tk",
            "tiktok_client_secret": "tsec", "instagram_app_id": "iid", "instagram_app_secret": "isec"}
    from app import settings
    monkeypatch.setattr(settings, "get", lambda k: vals.get(k, ""))


def mock(monkeypatch, module, handler):
    calls = []

    def h(req: httpx.Request):
        calls.append(req)
        return handler(req)

    monkeypatch.setattr(module, "client", lambda timeout=60: httpx.Client(transport=httpx.MockTransport(h)))
    return calls


@pytest.fixture()
def video(tmp_path):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"\x00" * 1000)
    return p


def test_auth_urls():
    u = urlparse(youtube.auth_url("st", "https://x/cb"))
    q = parse_qs(u.query)
    assert u.netloc == "accounts.google.com" and q["client_id"] == ["gid"] and q["access_type"] == ["offline"]
    assert "youtube.upload" in q["scope"][0]
    q = parse_qs(urlparse(tiktok.auth_url("st", "https://x/cb")).query)
    assert q["disable_auto_auth"] == ["1"]
    assert q["client_key"] == ["tk"] and "video.publish" in q["scope"][0]
    q = parse_qs(urlparse(instagram.auth_url("st", "https://x/cb")).query)
    assert q["client_id"] == ["iid"] and "content_publish" in q["scope"][0]


def test_youtube_exchange_upload_stats(monkeypatch, video):
    def handler(req):
        url = str(req.url)
        if "oauth2.googleapis.com/token" in url:
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600})
        if "/channels" in url:
            assert req.headers["Authorization"] == "Bearer at"
            return httpx.Response(200, json={"items": [{"id": "UCme", "snippet": {"title": "Me", "customUrl": "@me",
                                  "thumbnails": {"default": {"url": "a.jpg"}}}, "statistics": {"subscriberCount": "42"}}]})
        if "upload/youtube" in url and req.method == "POST":
            meta = json.loads(req.content)
            assert len(meta["snippet"]["title"]) <= 95 and "#Shorts" in meta["snippet"]["description"]
            return httpx.Response(200, headers={"Location": "https://upload.example/session1"})
        if url == "https://upload.example/session1":
            assert len(req.content) == 1000
            return httpx.Response(200, json={"id": "vid9", "status": {"privacyStatus": "private"}})
        if "/videos" in url:
            return httpx.Response(200, json={"items": [{"id": "vid9", "statistics": {"viewCount": "10", "likeCount": "2", "commentCount": "1"}}]})
        raise AssertionError(url)

    mock(monkeypatch, youtube, handler)
    acct = youtube.exchange("code", "https://x/cb")
    assert acct["remote_id"] == "UCme" and acct["followers"] == 42 and acct["refresh_token"] == "rt"
    res = youtube.upload(acct, video, "A" * 200, "caption")
    assert res == {"status": "posted", "remote_id": "vid9", "url": "https://youtube.com/shorts/vid9", "privacy": "private"}
    assert youtube.stats(acct, [{"id": 1, "remote_id": "vid9"}]) == {1: {"views": 10, "likes": 2, "comments": 1, "shares": 0}}


def test_youtube_errors(monkeypatch, video):
    mock(monkeypatch, youtube, lambda req: httpx.Response(403, json={"error": {"message": "quotaExceeded"}}))
    with pytest.raises(PlatformError, match="quotaExceeded"):
        youtube.upload({"access_token": "x"}, video, "t", "c")


def test_tiktok_flow(monkeypatch, video):
    def handler(req):
        url = str(req.url)
        if "/oauth/token/" in url:
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 86400, "open_id": "o1"})
        if "/user/info/" in url:
            return httpx.Response(200, json={"data": {"user": {"open_id": "o1", "display_name": "me", "follower_count": 5}}, "error": {"code": "ok"}})
        if "creator_info" in url:
            return httpx.Response(200, json={"data": {"privacy_level_options": ["SELF_ONLY"]}, "error": {"code": "ok"}})
        if "/video/init/" in url:
            body = json.loads(req.content)
            assert body["post_info"]["privacy_level"] == "SELF_ONLY"
            assert body["source_info"] == {"source": "FILE_UPLOAD", "video_size": 1000, "chunk_size": 1000, "total_chunk_count": 1}
            return httpx.Response(200, json={"data": {"publish_id": "p1", "upload_url": "https://up.tiktok/x"}, "error": {"code": "ok"}})
        if url == "https://up.tiktok/x":
            assert req.headers["Content-Range"] == "bytes 0-999/1000"
            return httpx.Response(201)
        if "status/fetch" in url:
            return httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [7]}, "error": {"code": "ok"}})
        if "/video/query/" in url:
            return httpx.Response(200, json={"data": {"videos": [{"id": "7", "view_count": 99, "like_count": 9, "comment_count": 1, "share_count": 0}]}, "error": {"code": "ok"}})
        raise AssertionError(url)

    mock(monkeypatch, tiktok, handler)
    acct = tiktok.exchange("c", "https://x/cb")
    assert acct["remote_id"] == "o1" and acct["data"] == {"mode": "direct"}
    up = tiktok.upload(acct, video, "Title", "Title #fyp")
    assert up == {"status": "processing", "publish_id": "p1", "privacy": "SELF_ONLY"}
    done = tiktok.poll(acct, {"publish_id": "p1"})
    assert done["status"] == "posted" and done["remote_id"] == "7"
    assert tiktok.stats(acct, [{"id": 3, "remote_id": "7"}])[3]["views"] == 99


def test_tiktok_api_error(monkeypatch, video):
    mock(monkeypatch, tiktok, lambda req: httpx.Response(200, json={"error": {"code": "access_token_invalid", "message": "bad"}}))
    with pytest.raises(PlatformError) as e:
        tiktok.upload({"access_token": "x", "data": {}}, video, "t", "c")
    assert e.value.auth


def test_tiktok_chunks(monkeypatch, tmp_path):
    big = tmp_path / "big.mp4"
    size = 70 * 1024 * 1024 + 123
    with open(big, "wb") as f:
        f.truncate(size)
    ranges = []

    def handler(req):
        url = str(req.url)
        if "creator_info" in url:
            return httpx.Response(200, json={"data": {"privacy_level_options": ["PUBLIC_TO_EVERYONE"]}, "error": {"code": "ok"}})
        if "/video/init/" in url:
            si = json.loads(req.content)["source_info"]
            assert si["chunk_size"] * si["total_chunk_count"] <= size
            return httpx.Response(200, json={"data": {"publish_id": "p", "upload_url": "https://up/x"}, "error": {"code": "ok"}})
        ranges.append(req.headers["Content-Range"])
        return httpx.Response(206)

    mock(monkeypatch, tiktok, handler)
    tiktok.upload({"access_token": "x", "data": {}}, big, "t", "c")
    assert ranges[0].startswith("bytes 0-") and ranges[-1].endswith(f"-{size - 1}/{size}") and len(ranges) == 7


def test_instagram_flow(monkeypatch, video):
    state = {"polls": 0}

    def handler(req):
        url = str(req.url)
        if "api.instagram.com/oauth/access_token" in url:
            assert parse_qs(req.content.decode())["code"] == ["abc"]
            return httpx.Response(200, json={"access_token": "short", "user_id": 1})
        if "graph.instagram.com/access_token" in url:
            return httpx.Response(200, json={"access_token": "long", "expires_in": 5184000})
        if url.split("?")[0].endswith("/me"):
            return httpx.Response(200, json={"user_id": "1789", "username": "me", "followers_count": 77})
        if url.split("?")[0].endswith("/1789/media"):
            assert parse_qs(req.content.decode())["media_type"] == ["REELS"]
            return httpx.Response(200, json={"id": "cont1", "uri": "https://rupload..."})
        if "rupload.facebook.com" in url:
            assert req.headers["Authorization"] == "OAuth long" and req.headers["file_size"] == "1000"
            return httpx.Response(200, json={"success": True})
        if url.split("?")[0].endswith("/cont1"):
            state["polls"] += 1
            return httpx.Response(200, json={"status_code": "IN_PROGRESS" if state["polls"] == 1 else "FINISHED"})
        if url.split("?")[0].endswith("/media_publish"):
            return httpx.Response(200, json={"id": "media5"})
        if url.split("?")[0].endswith("/media5"):
            return httpx.Response(200, json={"permalink": "https://instagram.com/reel/xyz"})
        if "/media5/insights" in url:
            return httpx.Response(200, json={"data": [{"name": "views", "values": [{"value": 500}]}, {"name": "likes", "values": [{"value": 20}]}]})
        raise AssertionError(url)

    mock(monkeypatch, instagram, handler)
    acct = instagram.exchange("abc#_", "https://x/cb")
    assert acct["remote_id"] == "1789" and acct["access_token"] == "long" and acct["expires_at"] > time.time() + 86400
    up = instagram.upload(acct, video, "Title", "Caption")
    assert up["status"] == "processing" and up["publish_id"] == "cont1"
    assert instagram.poll(acct, up)["status"] == "processing"
    done = instagram.poll(acct, up)
    assert done == {"status": "posted", "remote_id": "media5", "url": "https://instagram.com/reel/xyz"}
    st = instagram.stats(acct, [{"id": 2, "remote_id": "media5"}])
    assert st[2]["views"] == 500 and st[2]["likes"] == 20


def test_tiktok_pkce(monkeypatch):
    import hashlib
    v = tiktok.new_verifier()
    assert 43 <= len(v) <= 128 and all(c.isalnum() or c in "-._~" for c in v)
    q = parse_qs(urlparse(tiktok.auth_url("st", "https://x/cb", code_verifier=v)).query)
    assert q["code_challenge"] == [hashlib.sha256(v.encode()).hexdigest()] and q["code_challenge_method"] == ["S256"]
    sent = {}

    def handler(req):
        url = str(req.url)
        if "/oauth/token/" in url:
            sent.update(parse_qs(req.content.decode()))
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 86400})
        return httpx.Response(200, json={"data": {"user": {"open_id": "o1", "display_name": "me"}}, "error": {"code": "ok"}})

    mock(monkeypatch, tiktok, handler)
    tiktok.exchange("c", "https://x/cb", code_verifier=v)
    assert sent["code_verifier"] == [v]


def test_oauth_flow_passes_pkce_verifier(app_env, monkeypatch):
    """main.py keeps the verifier with the sign-in state and sends it back on callback (TikTok only)."""
    from app import main
    c = app_env["client"]
    app_env["settings"].set_many({"tiktok_client_key": "k", "tiktok_client_secret": "s"})
    got = {}
    monkeypatch.setattr(main.platform("tiktok"), "exchange", lambda code, ru, code_verifier=None: got.update(v=code_verifier) or {
        "access_token": "a", "refresh_token": "r", "expires_at": 0, "remote_id": "o1", "name": "me", "data": {}})
    url = c.post("/api/oauth/tiktok/start").json()["url"]
    q = parse_qs(urlparse(url).query)
    assert "code_challenge" in q
    r = c.get("/api/oauth/tiktok/callback", params={"state": q["state"][0], "code": "x"})
    assert r.status_code == 200 and got["v"] and len(got["v"]) == 64


def test_tiktok_unaudited_falls_back_and_explains(monkeypatch, video):
    levels = []
    always_fail = {"on": False}

    def handler(req):
        url = str(req.url)
        if "creator_info" in url:
            return httpx.Response(200, json={"data": {"privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"]}, "error": {"code": "ok"}})
        if "/video/init/" in url:
            lvl = json.loads(req.content)["post_info"]["privacy_level"]
            levels.append(lvl)
            if lvl == "PUBLIC_TO_EVERYONE" or always_fail["on"]:
                return httpx.Response(403, json={"error": {"code": "unaudited_client_can_only_post_to_private_accounts",
                                                           "message": "Please review our integration guidelines at https://developers.tiktok.com/doc/content-sharing-guidelines/"}})
            return httpx.Response(200, json={"data": {"publish_id": "p", "upload_url": "https://up/x"}, "error": {"code": "ok"}})
        return httpx.Response(201)

    mock(monkeypatch, tiktok, handler)
    res = tiktok.upload({"access_token": "x", "data": {}}, video, "t", "c")
    assert levels == ["PUBLIC_TO_EVERYONE", "SELF_ONLY"] and res["privacy"] == "SELF_ONLY"
    always_fail["on"] = True
    with pytest.raises(PlatformError) as e:
        tiktok.upload({"access_token": "x", "data": {}}, video, "t", "c")
    assert "PRIVATE accounts" in str(e.value) and e.value.retry is False


def test_youtube_detects_deleted(monkeypatch):
    mock(monkeypatch, youtube, lambda req: httpx.Response(200, json={"items": [{"id": "a", "statistics": {"viewCount": "3"}}]}))
    out = youtube.stats({"access_token": "x"}, [{"id": 1, "remote_id": "a"}, {"id": 2, "remote_id": "b"}])
    assert out[1]["views"] == 3 and out[2] == {"deleted": True}


def test_tiktok_only_flags_missing_public_posts(monkeypatch):
    mock(monkeypatch, tiktok, lambda req: httpx.Response(200, json={"data": {"videos": []}, "error": {"code": "ok"}}))
    out = tiktok.stats({"access_token": "x"}, [{"id": 1, "remote_id": "a", "privacy": "PUBLIC_TO_EVERYONE"},
                                                 {"id": 2, "remote_id": "b", "privacy": "SELF_ONLY"}])
    assert out == {1: {"deleted": True}}


def test_link_instagram_with_token(app_env, monkeypatch):
    from app.platforms import instagram as ig
    monkeypatch.setattr(ig, "profile", lambda a: {"remote_id": "1784", "name": "Zofax", "handle": "zofax2op2btru",
                                                   "avatar": None, "followers": 12})
    monkeypatch.setattr(ig, "refresh", lambda a: {"access_token": "IGAAnew" + "x" * 20, "expires_at": time.time() + 5184000})
    c = app_env["client"]
    r = c.post("/api/accounts/instagram/token", json={"token": "IGAA" + "x" * 40})
    assert r.status_code == 200 and r.json()["name"] == "zofax2op2btru"
    accts = [a for a in c.get("/api/accounts").json() if a["platform"] == "instagram"]
    assert len(accts) == 1 and accts[0]["followers"] == 12
    # linking again updates the same account
    assert c.post("/api/accounts/instagram/token", json={"token": "IGAA" + "y" * 40}).status_code == 200
    assert len([a for a in c.get("/api/accounts").json() if a["platform"] == "instagram"]) == 1

    def bad(a):
        raise PlatformError("Invalid OAuth access token")
    monkeypatch.setattr(ig, "profile", bad)
    assert c.post("/api/accounts/instagram/token", json={"token": "IGAA" + "z" * 40}).status_code == 400
