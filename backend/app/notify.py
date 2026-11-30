"""Notifications: in-app bell, phone push (Web Push) and Windows desktop pop-ups."""
import json
import threading
import time
import traceback

from . import db, settings, webpush

# kind -> label shown in Settings
KINDS = {
    "clips_ready": "New clips ready to review",
    "posted": "A clip was posted",
    "problems": "Something failed or needs attention",
    "milestone": "Milestones (followers, monetization)",
    "new_video": "A channel uploaded a new video",
}

desktop_hooks: list = []  # the Windows app registers a function(title, body) here


def enabled(kind: str) -> bool:
    off = settings.get("notify_off") or []
    return kind not in off


def vapid_keys() -> tuple[str, str]:
    pem = db.scalar("SELECT value FROM settings WHERE key='vapid_private'")
    pub = db.scalar("SELECT value FROM settings WHERE key='vapid_public'")
    if not pem or not pub:
        pem, pub = webpush.generate_vapid()
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('vapid_private',?)", (json.dumps(pem),))
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('vapid_public',?)", (json.dumps(pub),))
        return pem, pub
    return json.loads(pem), json.loads(pub)


def _subject() -> str:
    url = settings.get("public_url") or ""
    return url if url.startswith("https://") else "mailto:notifications@zofaxclipping.app"


def push_all(payload: dict) -> int:
    pem, _ = vapid_keys()
    sent = 0
    for sub in db.all("SELECT * FROM push_subs"):
        try:
            data = sub["data"] if isinstance(sub["data"], dict) else json.loads(sub["data"])
            webpush.send(data, payload, pem, _subject())
            sent += 1
        except webpush.Gone:
            db.execute("DELETE FROM push_subs WHERE id=?", (sub["id"],))
        except Exception as e:  # noqa: BLE001
            print(f"push failed: {e}", flush=True)
    return sent


def notify(kind: str, title: str, body: str, url: str = "#home") -> None:
    if not enabled(kind):
        return
    nid = db.insert("notifications", at=time.time(), kind=kind, title=title, body=body, url=url, read=0)

    def deliver():
        try:
            push_all({"title": title, "body": body, "url": "/" + url if url.startswith("#") else url, "tag": f"{kind}-{nid}"})
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        for hook in list(desktop_hooks):
            try:
                hook(title, body)
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=deliver, daemon=True).start()


FOLLOWER_MILESTONES = [100, 500, 1_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000]


def check_milestones(account: dict) -> dict:
    """Notify about new follower milestones and newly unlocked monetization programs. Returns updated data."""
    from . import monetization

    data = dict(account.get("data") or {})
    followers = account.get("followers") or 0
    reached = max([m for m in FOLLOWER_MILESTONES if followers >= m], default=0)
    last = data.get("milestone", 0)
    if reached > last:
        if last:  # don't celebrate the starting point when an account is first linked
            msg = f"{account['name']} reached {reached:,} followers on {db.pname(account['platform'])}!"
            db.log(msg, kind="money", platform=account["platform"], ref=f"account:{account['id']}")
            notify("milestone", "Follower milestone", msg, "#money")
        data["milestone"] = reached
    metrics = monetization.account_metrics({**account, "data": data})
    eligible = [p["id"] for p in (monetization.evaluate(p, metrics) for p in monetization.PROGRAMS.get(account["platform"], []))
                if p["eligible"]]
    before = set(data.get("eligible", []))
    for prog in monetization.PROGRAMS.get(account["platform"], []):
        if prog["id"] in eligible and prog["id"] not in before and "eligible" in data:
            msg = f"{account['name']} now meets the requirements for {prog['name']}. Apply in the platform's app to start earning."
            db.log(msg, kind="money", platform=account["platform"], ref=f"account:{account['id']}")
            notify("milestone", "You can apply for monetization", msg, "#money")
    data["eligible"] = eligible
    return data
