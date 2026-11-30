"""Notifications / Web Push crypto, caption styles, storage cleanup, AI picker, downloader updater, best hours."""
import base64
import json
import time
import zipfile

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import webpush
from tests.conftest import fake_words
from tests.test_api import app_env, wait_done  # noqa: F401


def _hmac(k, d):
    from cryptography.hazmat.primitives import hmac
    h = hmac.HMAC(k, hashes.SHA256())
    h.update(d)
    return h.finalize()


def test_webpush_encryption_roundtrip():
    """Decrypt exactly as a browser would (RFC 8291) to prove the payload is readable."""
    ua_key = ec.generate_private_key(ec.SECP256R1())
    ua_pub = ua_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = b"0123456789abcdef"
    body = webpush.encrypt(b'{"title":"hi"}', webpush.b64u(ua_pub), webpush.b64u(auth))
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_pub = body[21:21 + idlen]
    ct = body[21 + idlen:]
    assert rs == 4096 and idlen == 65
    shared = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = _hmac(_hmac(auth, shared), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    plain = AESGCM(cek).decrypt(nonce, ct, None)
    assert plain == b'{"title":"hi"}\x02'


def test_vapid_jwt_verifies():
    pem, pub = webpush.generate_vapid()
    hdr = webpush.vapid_header("https://web.push.apple.com/abc", pem, "mailto:x@y.z")
    token = hdr.split("t=")[1].split(",")[0]
    k = hdr.split("k=")[1]
    assert k == pub
    head, claims, sig = token.split(".")
    c = json.loads(base64.urlsafe_b64decode(claims + "=="))
    assert c["aud"] == "https://web.push.apple.com" and c["exp"] > time.time()
    raw = webpush.unb64u(sig)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.unb64u(pub))
    key.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if invalid


def test_notifications_and_push(app_env, monkeypatch):
    c = app_env["client"]
    sent = []
    from app import notify
    monkeypatch.setattr(notify.webpush, "send", lambda sub, data, pem, subj, ttl=86400: sent.append((sub["endpoint"], data)))
    key = c.get("/api/push/key").json()["key"]
    assert len(webpush.unb64u(key)) == 65
    sub = {"endpoint": "https://web.push.apple.com/xyz", "keys": {"p256dh": key, "auth": "YWJj"}}
    assert c.post("/api/push/subscribe", json=sub).status_code == 200
    job = c.post("/api/jobs", json={"url": "https://youtu.be/x", "clips": 1, "min_seconds": 8, "max_seconds": 14}).json()
    wait_done(c, job["id"])
    time.sleep(0.5)
    n = c.get("/api/notifications").json()
    assert n["unread"] >= 1 and n["items"][0]["kind"] == "clips_ready" and n["devices"] == 1
    assert any("to review" in d["title"] for _, d in sent)
    assert c.get("/api/overview").json()["unread_notifications"] >= 1
    c.post("/api/notifications/read")
    assert c.get("/api/notifications").json()["unread"] == 0
    # turning a kind off stops it
    c.put("/api/settings", json={"notify_off": ["clips_ready"]})
    assert notify.enabled("clips_ready") is False and notify.enabled("posted") is True
    assert c.post("/api/push/test").json()["sent"] == 1


def test_gone_subscription_removed(app_env, monkeypatch):
    from app import db, notify
    db.insert("push_subs", endpoint="https://fcm.googleapis.com/x", data=json.dumps({"endpoint": "https://fcm.googleapis.com/x",
              "keys": {"p256dh": "a", "auth": "b"}}), created=time.time())

    def gone(*a, **k):
        raise webpush.Gone()
    monkeypatch.setattr(notify.webpush, "send", gone)
    notify.push_all({"title": "x"})
    assert db.scalar("SELECT COUNT(*) FROM push_subs") == 0


@pytest.mark.parametrize("style", ["boxed", "brand", "clean"])
def test_caption_styles_render(wide_video, tmp_path, style):
    from app.captions import build_ass
    from app.reframe import Layout
    from app.render import render_clip
    ass = build_ass(fake_words(4), 2, 8, "DejaVu Sans", style=style, title="Why most people fail in year one")
    assert "Style: Title" in ass and "Why most people fail" in ass
    out, thumb = render_clip(wide_video, tmp_path, "clip01", 2, 8, Layout("fit"), 1280, 720, ass, True)
    assert out.stat().st_size > 10_000


def test_storage_cleanup_keeps_pending(app_env):
    c, db = app_env["client"], app_env["db"]
    job = c.post("/api/jobs", json={"url": "https://youtu.be/x", "clips": 1, "min_seconds": 8, "max_seconds": 14}).json()
    wait_done(c, job["id"])
    from app import jobs, storage
    jobs.update(job["id"], created=time.time() - 30 * 86400)
    d = jobs.job_dir(job["id"])
    assert storage.cleanup(14)["cleaned"] == 0          # clip still pending review: keep it
    assert list(d.glob("*.mp4"))
    db.execute("UPDATE clips SET status='rejected'")
    r = storage.cleanup(14)
    assert r["cleaned"] == 1 and r["freed_bytes"] > 0
    assert not list(d.glob("*.mp4")) and list(d.glob("*.jpg"))  # thumbnails kept
    assert jobs.get(job["id"])["cleaned"] is True
    u = c.get("/api/storage").json()
    assert u["disk_free"] > 0 and u["jobs"] == 1


def test_ai_picker(app_env, monkeypatch):
    from app import ai, settings
    settings.set_many({"anthropic_api_key": "sk-test"})
    assert ai.enabled()
    calls = {}

    class FakeBlock:
        type = "text"
        text = json.dumps({"clips": [
            {"start_line": 3, "end_line": 6, "title": "Why most people fail", "caption": "Watch till the end.",
             "hashtags": ["business", "#money"], "virality": 88},
            {"start_line": 99, "end_line": 120, "title": "bad", "caption": "", "hashtags": [], "virality": 1},
        ]})

    class FakeResp:
        stop_reason = "end_turn"
        content = [FakeBlock()]

    class FakeClient:
        def __init__(self, **kw):
            calls["key"] = kw.get("api_key")
            self.beta = self
            self.messages = self

        def create(self, **kw):
            calls.update(kw)
            return FakeResp()

    monkeypatch.setattr(ai.anthropic, "Anthropic", FakeClient)
    ms = ai.pick_moments(fake_words(30), 2, 8, 20, "Vid")
    assert calls["key"] == "sk-test" and calls["model"] == "claude-opus-5-5"
    assert calls["output_config"]["format"]["type"] == "json_schema" and calls["fallbacks"] == "default"
    assert len(ms) == 1 and ms[0].title == "Why most people fail"
    assert "#business #money" in ms[0].caption and 8 * 0.6 <= ms[0].duration <= 22
    # A refusal falls back cleanly
    FakeResp.stop_reason = "refusal"
    with pytest.raises(ai.AIError):
        ai.pick_moments(fake_words(30), 2, 8, 20)


def test_updater_helpers(tmp_path, monkeypatch):
    from app import updater
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("yt_dlp/__init__.py", "")
        z.writestr("yt_dlp/version.py", "__version__ = '2099.01.01'")
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    assert updater._valid(good) and not updater._valid(bad)
    assert updater._ver("2026.11.20") > updater._ver("2026.9.1")
    monkeypatch.setattr(updater, "ZIP", good)
    import sys
    updater.activate()
    assert str(good) in sys.path
    sys.path.remove(str(good))


def test_best_hours(app_env):
    c, db = app_env["client"], app_env["db"]
    now = time.time()
    aid = db.insert("accounts", platform="tiktok", remote_id="t", name="T", created=now, data={})
    cid = db.insert("clips", job_id="0" * 12, title="c", file="clip01.mp4", duration=30, created=now)
    from datetime import datetime
    base = datetime.now().replace(minute=0, second=0, microsecond=0)
    for hour, views in ((18, 9000), (18, 11000), (9, 1000), (9, 1500)):
        ts = base.replace(hour=hour).timestamp()
        db.insert("posts", clip_id=cid, account_id=aid, platform="tiktok", status="posted", posted_at=ts, views=views)
    s = c.get("/api/stats?days=7").json()
    assert s["best_hours"][0]["hour"] == 18 and s["best_hours"][0]["avg_views"] == 10000
    assert len(s["hours"]) == 24
