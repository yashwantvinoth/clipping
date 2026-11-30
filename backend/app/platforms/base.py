import httpx


class PlatformError(Exception):
    """An error from a platform API, with a message that makes sense to the user."""

    def __init__(self, message: str, auth: bool = False, retry: bool = True):
        super().__init__(message)
        self.auth = auth      # the account needs to be re-linked
        self.retry = retry    # worth trying again later


def client(timeout: float = 60) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(timeout, connect=20), follow_redirects=True)


def expect(resp: httpx.Response, what: str) -> dict:
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = err.get("message") or err.get("error_user_msg") or err.get("code") or str(err)
        else:
            msg = data.get("error_description") or data.get("message") or err or resp.text[:300]
        auth = resp.status_code in (401, 403) and any(
            w in str(msg).lower() for w in ("token", "auth", "credential", "expired", "permission", "scope"))
        raise PlatformError(f"{what} failed ({resp.status_code}): {msg}", auth=auth,
                            retry=resp.status_code >= 500 or resp.status_code == 429)
    return data


def clean_title(text: str, limit: int) -> str:
    text = " ".join((text or "").replace("<", "").replace(">", "").split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"
